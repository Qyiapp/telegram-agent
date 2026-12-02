"""Поиск в интернете через DuckDuckGo — без API-ключей и оплаты."""

import asyncio
import logging

log = logging.getLogger(__name__)


def _ddg_search(query: str, max_results: int) -> list[dict]:
    # Импорт внутри функции: если библиотека встанет криво, бот не упадёт на старте.
    from ddgs import DDGS

    with DDGS() as ddgs:
        return list(ddgs.text(query, max_results=max_results))


async def web_search(query: str, max_results: int = 5) -> str:
    """Ищет и возвращает готовый текст: нумерованный список находок для модели."""
    if not query:
        return "Пустой поисковый запрос."
    try:
        results = await asyncio.to_thread(_ddg_search, query, max_results)
    except Exception as exc:  # noqa: BLE001
        log.warning("Поиск не удался: %s", exc)
        return f"Поиск сейчас не работает ({exc}). Ответь без поиска или попроси повторить позже."
    if not results:
        return "Поиск не дал результатов."
    lines = []
    for i, item in enumerate(results, 1):
        title = (item.get("title") or "")[:120]
        url = item.get("href") or item.get("url") or ""
        body = (item.get("body") or "")[:300]
        lines.append(f"{i}. {title}\n   URL: {url}\n   {body}")
    return "\n\n".join(lines)
