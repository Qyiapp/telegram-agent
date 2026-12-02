"""Поиск товаров на маркетплейсах: Wildberries (с ценами) и Ozon (подсказки).

Важная честность перед пользователем:
- У Wildberries нет официального «покупательского» API, поэтому используется
  публичный поисковый ответ самого сайта. Он работает без ключей, но это
  служебный интерфейс — иногда меняется, поэтому предусмотрено несколько
  версий endpoint и запасной вариант.
- Ozon активно закрывается от ботов (антибот, Cloudflare), цены и карточки
  напрямую не отдаются. Оттуда берём только названия и ссылки через обычный
  поиск DuckDuckGo — и честно помечаем, что без цен.
"""

import asyncio
import logging

import httpx

from . import search

log = logging.getLogger(__name__)

TIMEOUT = 15
MAX_ITEMS = 6

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

# Несколько версий служебного поискового ответа Wildberries:
# сайт периодически переезжает между ними, поэтому пробуем по очереди.
_WB_ENDPOINTS = (
    "https://search.wb.ru/exactmatch/ru/common/v5/search",
    "https://search.wb.ru/exactmatch/ru/common/v9/search",
    "https://search.wb.ru/exactmatch/ru/common/v13/search",
)


def _wb_fetch_products(query: str) -> list | None:
    """Синхронный запрос к Wildberries (выполняется в отдельном потоке)."""
    params = {
        "appType": "1",
        "curr": "rub",
        "dest": "-1257786",  # Москва по умолчанию; на цены не влияет сильно
        "spp": "30",
        "sort": "popular",
        "page": "1",
        "resultset": "catalog",
        "query": query,
    }
    headers = {"User-Agent": UA, "Accept": "application/json"}
    with httpx.Client(timeout=TIMEOUT, headers=headers) as client:
        for endpoint in _WB_ENDPOINTS:
            try:
                resp = client.get(endpoint, params=params)
            except Exception as exc:  # noqa: BLE001
                log.warning("WB %s: %s", endpoint.rsplit("/", 2)[-2], exc)
                continue
            if resp.status_code != 200:
                continue
            try:
                data = resp.json()
            except Exception:  # noqa: BLE001
                continue
            # структура ответа варьируется: продукты под data.products или наверху
            products = (data.get("data") or {}).get("products") or data.get("products")
            if products:
                return products
    return None


def _fmt_price(value) -> str:
    """Цена приходит в копейках (salePriceU): 123456 -> 1 234 ₽."""
    if isinstance(value, (int, float)) and value > 0:
        rubles = value / 100
        return f"{rubles:,.0f} ₽".replace(",", " ")
    return ""


def _format_wb(products: list, max_items: int) -> str:
    lines = []
    for i, p in enumerate(products[:max_items], 1):
        name = (p.get("name") or "").strip() or "(без названия)"
        brand = (p.get("brand") or "").strip()
        price = _fmt_price(p.get("salePriceU") or p.get("priceU"))
        rating = p.get("rating")
        feedback = p.get("feedbackCount") or p.get("feedbacks")
        pid = p.get("id")

        head = f"{i}. {name}"
        if brand:
            head += f" [{brand}]"
        if price:
            head += f" — {price}"
        extra = []
        if rating:
            extra.append(f"рейтинг {rating}")
        if feedback:
            extra.append(f"отзывов {feedback}")
        if extra:
            head += f"  ({', '.join(extra)})"
        lines.append(head)
        if pid:
            lines.append(f"   https://www.wildberries.ru/catalog/{pid}/detail.aspx")
    return "\n".join(lines)


async def _ozon_suggest(query: str) -> list[tuple[str, str]]:
    """Названия и ссылки с Ozon через DuckDuckGo (site:ozon.ru). Без цен."""
    raw = await search.web_search(f"site:ozon.ru {query}", max_results=5)
    items: list[tuple[str, str]] = []
    for block in raw.split("\n\n"):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        url = ""
        for line in lines[1:]:
            if line.startswith("URL:"):
                url = line[4:].strip()
                break
        if "ozon.ru" in url:
            items.append((lines[0], url))
    return items


async def shop_search(query: str) -> str:
    """Ищет товары и возвращает готовый текст для модели и пользователя."""
    query = (query or "").strip()
    if not query:
        return "Пустой запрос для поиска товаров."

    parts: list[str] = []

    try:
        products = await asyncio.to_thread(_wb_fetch_products, query)
    except Exception as exc:  # noqa: BLE001
        log.warning("shop_search WB: %s", exc)
        products = None

    if products:
        parts.append(
            "Wildberries (цены на момент поиска):\n" + _format_wb(products, MAX_ITEMS)
        )
    else:
        parts.append(
            "Wildberries: служебный поиск сейчас не отвечает "
            "(сайт мог изменить служебный интерфейс)."
        )

    try:
        ozon = await _ozon_suggest(query)
    except Exception as exc:  # noqa: BLE001
        log.warning("shop_search Ozon: %s", exc)
        ozon = []
    if ozon:
        lines = []
        for i, (title, url) in enumerate(ozon, 1):
            lines.append(f"{i}. {title}")
            if url:
                lines.append(f"   {url}")
        parts.append("Ozon (подсказки поиска, без цен):\n" + "\n".join(lines))

    if len(parts) == 1:
        parts.append(
            "Скажите пользователю, что маркетплейсы сейчас не отвечают, "
            "и предложите повторить поиск позже или уточнить запрос."
        )
    return "\n\n".join(parts)
