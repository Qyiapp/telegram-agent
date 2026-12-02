"""Чтение веб-страниц по ссылке: скачивает и вытаскивает чистый текст.

Зачем: агент может «зайти на сайт» — по ссылке от пользователя или по URL
из результатов поиска — и процитировать содержимое (статья, инструкция,
карточка товара). HTML превращается в текст силами стандартной библиотеки,
без новых зависимостей.
"""

import asyncio
import logging
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx

log = logging.getLogger(__name__)

TIMEOUT = 20
MAX_PARSE_CHARS = 500_000  # не парсим гигантские простыни
MAX_CHARS = 4500           # столько текста максимум уходит модели

SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "template"}
BLOCK_TAGS = {
    "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "blockquote", "pre", "table", "ul", "ol", "td", "th",
    "header", "footer",
}

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


class _TextExtractor(HTMLParser):
    """Собирает видимый текст и <title>, пропуская скрипты и стили."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self.title = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag in BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data
            return
        text = data.strip()
        if text:
            self.chunks.append(text + " ")

    def text(self) -> str:
        raw = "".join(self.chunks)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        # убираем пустые строки и повторы подряд идущих одинаковых строк
        result: list[str] = []
        for line in lines:
            if line and (not result or result[-1] != line):
                result.append(line)
        return "\n".join(result)


def _is_private_host(host: str) -> bool:
    """Защита от чтения внутренних адресов (localhost, приватные сети)."""
    host = (host or "").lower().rstrip(".")
    if not host:
        return True
    if host in {"localhost", "0.0.0.0", "::1"} or host.endswith((".local", ".internal", ".lan")):
        return True
    m = re.match(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$", host)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a in {0, 10, 127} or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168) or a == 169:
            return True
    return False


async def read_page(url: str) -> str:
    """Скачивает страницу и возвращает заголовок + текст (готово для модели)."""
    url = (url or "").strip()
    if not url:
        return "Пустая ссылка."
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return "Ссылка должна начинаться с http:// или https://."
    if _is_private_host(parsed.hostname or ""):
        return "Эта ссылка указывает на внутренний адрес — читать её нельзя."

    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Language": "ru,ru-RU;q=0.9,en;q=0.7",
    }
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT, follow_redirects=True, headers=headers
        ) as client:
            resp = await client.get(url)
    except Exception as exc:  # noqa: BLE001
        log.warning("read_page %s: %s", url[:120], exc)
        return (
            "Не удалось открыть страницу (нет ответа от сайта). "
            "Попросите пользователя проверить ссылку или попробуйте другую."
        )
    if resp.status_code != 200:
        return (
            f"Сайт вернул код {resp.status_code}. Страница недоступна или закрыта "
            "от автоматического чтения."
        )
    ctype = resp.headers.get("content-type", "").lower()
    if not any(kind in ctype for kind in ("html", "xml", "text")):
        return "По ссылке лежит файл (не веб-страница) — текст из него не извлечь."

    extractor = _TextExtractor()
    try:
        extractor.feed(resp.text[:MAX_PARSE_CHARS])
    except Exception:  # noqa: BLE001
        pass  # битая разметка: отдаём то, что успели извлечь

    text = extractor.text()
    if not text:
        return (
            "Страница открылась, но текста в ней нет (обычно так выглядит сайт, "
            "который целиком собирается скриптами)."
        )
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rstrip() + "\n…(текст обрезан — главная часть уже здесь)"
    title = re.sub(r"\s+", " ", extractor.title).strip()
    return f"Страница: {url}\nЗаголовок: {title or '-'}\n\n{text}"
