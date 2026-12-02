"""Инструменты агента (function calling): поиск, заметки, напоминания.

Модель Z.ai GLM сама решает, когда вызвать инструмент, получая описания
TOOL_SPECS. Результат инструмента возвращается модели как сообщение
с ролью "tool".
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from . import search, shops, webpage
from .reminders import parse_when

log = logging.getLogger(__name__)

TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Поиск свежей информации в интернете. Используй, когда не хватает "
                "твоих знаний или нужны актуальные данные: новости, цены, погода, "
                "расписание, курсы валют, события после твоей даты обучения."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковый запрос"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_page",
            "description": (
                "Открыть веб-страницу по ссылке и прочитать её текст. Используй, "
                "когда пользователь даёт ссылку, или когда нужно изучить результат "
                "поиска подробнее (бери URL из результатов web_search)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Полная ссылка на страницу"}
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shop_search",
            "description": (
                "Поиск товаров на маркетплейсах (Wildberries с ценами и рейтингами, "
                "Ozon — названия и ссылки). Используй, когда пользователь ищет или "
                "сравнивает покупки, а также когда просит найти похожее на фото."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Название товара, лучше с ключевыми признаками"
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": (
                "Сохранить заметку в долгую память: важные факты о пользователе, "
                "его предпочтения, доступы (кроме паролей и банковских данных), "
                "договорённости. Когда пользователь просит «запомни» — вызывай это."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Текст заметки"}
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_notes",
            "description": "Показать все сохранённые заметки пользователя.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_note",
            "description": "Удалить заметку по её номеру (id).",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer", "description": "Номер заметки"}
                },
                "required": ["id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": (
                "Поставить напоминание: бот пришлёт сообщение в Telegram в указанное "
                "время. Время передавай в формате YYYY-MM-DDTHH:MM:SS по локальному "
                "времени пользователя (текущее время видно в системном промпте)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "when": {
                        "type": "string",
                        "description": "Дата и время, например 2026-12-02T18:00:00",
                    },
                    "text": {"type": "string", "description": "Текст напоминания"},
                },
                "required": ["when", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reminders",
            "description": "Показать активные напоминания пользователя.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_reminder",
            "description": "Удалить напоминание по его номеру (id).",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer", "description": "Номер напоминания"}
                },
                "required": ["id"],
            },
        },
    },
]


def next_id(items: list[dict]) -> int:
    """Следующий свободный номер для заметки/напоминания."""
    return max((int(i["id"]) for i in items), default=0) + 1


async def run_web_search(query: str) -> str:
    return await search.web_search(query)


async def execute_tool(name: str, args: dict, user: dict, tz: ZoneInfo) -> str:
    """Выполняет инструмент и возвращает результат строкой (безопасно для модели)."""
    try:
        return await _execute(name, args, user, tz)
    except KeyError as exc:
        return f"Не хватает аргумента: {exc}"
    except Exception as exc:  # noqa: BLE001
        log.exception("Ошибка инструмента %s", name)
        return f"Ошибка инструмента {name}: {exc}"


async def _execute(name: str, args: dict, user: dict, tz: ZoneInfo) -> str:
    if name == "web_search":
        return await run_web_search(str(args.get("query", "")).strip())

    if name == "read_page":
        return await webpage.read_page(str(args.get("url", "")).strip())

    if name == "shop_search":
        return await shops.shop_search(str(args.get("query", "")))

    if name == "save_note":
        text = str(args.get("text", "")).strip()
        if not text:
            return "Пустая заметка — не сохранено."
        notes = user.setdefault("notes", [])
        if len(notes) >= 200:
            return "Слишком много заметок (максимум 200). Попросите пользователя удалить старые."
        note = {
            "id": next_id(notes),
            "text": text,
            "created": datetime.now(tz).isoformat(timespec="seconds"),
        }
        notes.append(note)
        return f"Заметка №{note['id']} сохранена: {text}"

    if name == "list_notes":
        notes = user.get("notes", [])
        if not notes:
            return "Заметок нет."
        return "\n".join(f"№{n['id']} — {n['text']}" for n in notes)

    if name == "delete_note":
        nid = int(args.get("id", 0))
        for note in user.get("notes", []):
            if note["id"] == nid:
                user["notes"].remove(note)
                return f"Заметка №{nid} удалена."
        return f"Заметка №{nid} не найдена."

    if name == "set_reminder":
        when_raw = str(args.get("when", "")).strip()
        text = str(args.get("text", "")).strip()
        when = parse_when(when_raw, tz)
        if when is None:
            return (
                f"Не смог разобрать время '{when_raw}'. Попросите пользователя "
                "назвать дату и время точнее (например: завтра 18:00)."
            )
        if when <= datetime.now(tz):
            return (
                f"Время {when.strftime('%d.%m.%Y %H:%M')} уже прошло. "
                "Попросите пользователя указать время в будущем."
            )
        if not text:
            return "Пустой текст напоминания."
        rems = user.setdefault("reminders", [])
        if len(rems) >= 100:
            return "Слишком много напоминаний (максимум 100). Попросите пользователя удалить старые."
        rem = {
            "id": next_id(rems),
            "text": text,
            "when": when.isoformat(),
            "attempts": 0,
        }
        rems.append(rem)
        return (
            f"Напоминание №{rem['id']} поставлено на "
            f"{when.strftime('%d.%m.%Y %H:%M')} (локальное время пользователя)."
        )

    if name == "list_reminders":
        rems = user.get("reminders", [])
        if not rems:
            return "Активных напоминаний нет."
        lines = []
        for rem in rems:
            when = datetime.fromisoformat(rem["when"])
            lines.append(
                f"№{rem['id']} — {when.strftime('%d.%m.%Y %H:%M')} — {rem['text']}"
            )
        return "\n".join(lines)

    if name == "delete_reminder":
        rid = int(args.get("id", 0))
        for rem in user.get("reminders", []):
            if rem["id"] == rid:
                user["reminders"].remove(rem)
                return f"Напоминание №{rid} удалено."
        return f"Напоминание №{rid} не найдено."

    return f"Неизвестный инструмент: {name}"
