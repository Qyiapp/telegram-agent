"""Логика агента: команды Telegram, диалог с GLM и цикл вызова инструментов."""

import asyncio
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import Message, Update

from . import config, llm, photos, tools
from .reminders import split_when_and_text

log = logging.getLogger(__name__)

HELP_TEXT = """Команды:
/start — регистрация и краткая справка
/help — список команд
/reset — очистить память диалога (заметки и напоминания останутся)
/note текст — сохранить заметку на долгую память
/notes — показать заметки
/note_del 3 — удалить заметку номер 3
/remind завтра 18:00 позвонить маме — поставить напоминание
/reminders — активные напоминания
/rem_del 2 — удалить напоминание номер 2
/search запрос — поиск в интернете
/status — состояние агента

Без команд:
* присылайте фото — опишу картинку и найду похожие товары на маркетплейсах
  (подпись к фото уточняет запрос: «найди такое же, но дешевле»);
* присылайте ссылку — прочитаю страницу и перескажу содержимое;
* «найди на Wildberries кофту до 3000» — товары с ценами и ссылками.

Просто пишите текст — я отвечаю как собеседник. Поиск, заметки и напоминания
можно просить обычными словами, без команд.

Пока я думаю — в чате видно «печатает…»; на долгие вопросы сначала пришлю
«Думаю над ответом…» и заменю его готовым ответом (он появится на том же месте)."""


# ---------------------------------------------------------------------------
# «Живой» диалог: видно, что бот работает
# ---------------------------------------------------------------------------

TYPING_REFRESH = 4.0          # «печатает…» в Telegram живёт ~5 с — обновляем раньше
ACK_TEXT = "Думаю над ответом…"
PHOTO_ACK_TEXT = "Смотрю фото…"


async def _typing_loop(bot: Bot, chat_id: int) -> None:
    """Продлевает индикатор «печатает…» каждые TYPING_REFRESH секунд (первую отправку делает start)."""
    while True:
        await asyncio.sleep(TYPING_REFRESH)
        try:
            await bot.send_chat_action(chat_id=chat_id, action="typing")
        except Exception:  # noqa: BLE001 — индикатор не критичен
            pass


class ThinkingStatus:
    """Показывает, что бот работает, пока модель думает.

    Всё время обработки в чате активен индикатор «печатает…». Сразу после
    получения сообщения бот присылает короткое «Думаю над ответом…», а когда
    ответ готов — заменяет им это сообщение: в чате остаётся только ответ.
    ack_text=None — только индикатор «печатает…», без сообщения.
    """

    def __init__(self, bot: Bot, chat_id: int, ack_text: str | None = ACK_TEXT):
        self.bot = bot
        self.chat_id = chat_id
        self.ack_text = ack_text
        self.ack_message_id: int | None = None
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        """Сразу показывает «печатает…» и признак «Думаю…»; дальше их продлевает фоновый цикл."""
        try:
            await self.bot.send_chat_action(chat_id=self.chat_id, action="typing")
        except Exception:  # noqa: BLE001
            pass
        if self.ack_text:
            try:
                sent = await self.bot.send_message(self.chat_id, self.ack_text)
                self.ack_message_id = getattr(sent, "message_id", None)
            except Exception:  # noqa: BLE001 — нет признака, но ответ всё равно дойдёт
                self.ack_message_id = None
        self._tasks.append(asyncio.create_task(_typing_loop(self.bot, self.chat_id)))

    async def stop(self) -> None:
        """Гасит индикаторы и ждёт их завершения (без выбросов исключений)."""
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except BaseException:  # noqa: BLE001 — отмена и сеть здесь не важны
                pass
        self._tasks = []

    async def replace_with(self, first_chunk: str) -> bool:
        """Заменяет «Думаю…» первой частью ответа. False — если заменить нельзя."""
        if self.ack_message_id is None:
            return False
        try:
            await self.bot.edit_message_text(
                chat_id=self.chat_id, message_id=self.ack_message_id, text=first_chunk
            )
            return True
        except Exception:  # noqa: BLE001
            # Не вышло — убираем признак, ответ уйдёт обычным сообщением
            try:
                await self.bot.delete_message(self.chat_id, self.ack_message_id)
            except Exception:  # noqa: BLE001
                pass
            return False


async def send_reply(msg: Message, status: ThinkingStatus, text: str) -> None:
    """Заменяет «Думаю…» ответом; длинный текст — первая часть на его месте, остальное новыми сообщениями."""
    await status.stop()
    text = (text or "").strip() or "(пустой ответ)"
    chunks = [text[i : i + 3900] for i in range(0, len(text), 3900)]
    if chunks and await status.replace_with(chunks[0]):
        chunks = chunks[1:]
    for chunk in chunks:
        await msg.answer(chunk)


# ---------------------------------------------------------------------------
# Пользователи и память
# ---------------------------------------------------------------------------

def get_user(state: dict, tg_user) -> dict:
    """Возвращает (или создаёт) запись пользователя в состоянии."""
    uid = str(tg_user.id)
    users = state.setdefault("users", {})
    if uid not in users:
        users[uid] = {
            "name": tg_user.first_name or tg_user.username or "друг",
            "history": [],
            "notes": [],
            "reminders": [],
        }
    return users[uid]


def build_system_prompt(state: dict, user: dict, tz: ZoneInfo) -> str:
    """Собирает системный промпт: личность, время, возможности, заметки."""
    settings = state.get("settings", {})
    persona = settings.get("persona") or config.PERSONA
    bot_name = settings.get("bot_name") or "Ассистент"
    now = datetime.now(tz)

    lines = [
        f"Ты — {bot_name}, личный ИИ-ассистент пользователя {user.get('name', 'друг')} в Telegram.",
        f"Твой характер и стиль общения: {persona}",
        f"Сейчас {now.strftime('%d.%m.%Y %H:%M')} по местному времени пользователя (таймзона {config.TIMEZONE}).",
        "",
        "Твои инструменты (используй, когда это уместно):",
        "- web_search(query) — поиск свежей информации в интернете; вызывай, если нужны актуальные данные или ты не уверен в фактах.",
        "- read_page(url) — открыть страницу по ссылке и прочитать текст; бери URL из результатов web_search или от пользователя.",
        "- shop_search(query) — товары на маркетплейсах: Wildberries с ценами и рейтингами, Ozon — названия и ссылки без цен. Используй при поиске покупок и когда просят найти похожее на фото.",
        "- save_note(text), list_notes(), delete_note(id) — долгая память пользователя.",
        "- set_reminder(when, text), list_reminders(), delete_reminder(id) — напоминания; when в формате YYYY-MM-DDTHH:MM:SS по местному времени пользователя.",
        "",
        "Правила:",
        "- Пиши обычным текстом без Markdown-разметки (звёздочки и решётки в тексте не используй), Telegram её не отрисовывает.",
        "- Отвечай на языке пользователя и кратко: 1-5 предложений, если не просят подробностей.",
        "- Напоминания ставь только по явной просьбе пользователя.",
        "- Если пользователь просит запомнить что-то важное надолго — сохраняй это в заметку.",
        "- Если в сообщении есть пометка [Фото от пользователя...] — ты видишь описание изображения: используй его для ответа или поиска товаров.",
    ]

    notes = user.get("notes", [])[-10:]
    if notes:
        lines.append("")
        lines.append("Заметки пользователя (его долгая память):")
        lines.extend(f"- №{n['id']}: {n['text']}" for n in notes)
    return "\n".join(lines)


async def process_text(state: dict, user: dict, text: str, tz: ZoneInfo) -> str:
    """Основной цикл: вопрос -> модель -> инструменты -> ответ. Обновляет память."""
    messages: list[dict] = [
        {"role": "system", "content": build_system_prompt(state, user, tz)}
    ]
    messages.extend(user.get("history", []))
    messages.append({"role": "user", "content": text})

    reply: str | None = None
    for _ in range(max(1, config.MAX_TOOL_ROUNDS)):
        assistant_msg = await llm.chat(messages, tools=tools.TOOL_SPECS)
        calls = assistant_msg.get("tool_calls")
        if not calls:
            reply = (assistant_msg.get("content") or "").strip()
            break
        # Модель запросила инструменты: выполняем и отдаём результаты.
        messages.append(
            {
                "role": "assistant",
                "content": assistant_msg.get("content") or "",
                "tool_calls": calls,
            }
        )
        for call in calls:
            function = call.get("function") or {}
            name = function.get("name", "")
            try:
                args = json.loads(function.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            log.info("Инструмент: %s", name)
            result = await tools.execute_tool(name, args, user, tz)
            messages.append(
                {"role": "tool", "tool_call_id": call.get("id", ""), "content": result}
            )
    if reply is None:
        # Лимит раундов исчерпан — финальный ответ без инструментов.
        assistant_msg = await llm.chat(messages)
        reply = (assistant_msg.get("content") or "").strip() or "Готово."

    # Запоминаем в историю только вопрос и финальный ответ.
    limit = int(state.get("settings", {}).get("memory_limit") or config.MEMORY_LIMIT)
    history = user.setdefault("history", [])
    history.append({"role": "user", "content": text})
    history.append({"role": "assistant", "content": reply})
    while len(history) > max(2, limit):
        history.pop(0)
    return reply


# ---------------------------------------------------------------------------
# Отправка
# ---------------------------------------------------------------------------

async def send_long(msg: Message, text: str) -> None:
    """Шлёт сообщение, при необходимости разбивая на части по ~3900 символов."""
    text = (text or "").strip() or "(пустой ответ)"
    for start in range(0, len(text), 3900):
        await msg.answer(text[start : start + 3900])


# ---------------------------------------------------------------------------
# Команды
# ---------------------------------------------------------------------------

async def cmd_start(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    uid = msg.from_user.id if msg.from_user else "?"
    username = (msg.from_user.username if msg.from_user else None) or ""
    who = f"Твой Telegram ID: {uid}"
    if username:
        who += f", твой username: @{username}"
    text = (
        f"Привет, {user.get('name')}! Я твой личный ИИ-ассистент.\n\n"
        "Просто пишите мне текстом: найду свежую информацию, сохраню заметку, поставлю"
        " напоминание, подберу товары. Можно присылать фото и ссылки.\n\n"
        "Примеры: «найди свежие новости про SpaceX», «запомни: мой размер обуви 42»,"
        " «напомни через 15 минут проверить чайник».\n\n"
        f"{who}.\nВсе команды — /help. Как я работаю и что помню — /status."
    )
    await send_long(msg, text)


async def cmd_help(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    await send_long(msg, HELP_TEXT)


async def cmd_reset(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    user["history"] = []
    await send_long(msg, "Память диалога очищена. Заметки и напоминания не тронуты.")


async def cmd_note(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    if not arg:
        await send_long(msg, "Формат: /note <текст заметки>")
        return
    notes = user.setdefault("notes", [])
    note = {
        "id": tools.next_id(notes),
        "text": arg,
        "created": datetime.now(tz).isoformat(timespec="seconds"),
    }
    notes.append(note)
    await send_long(msg, f"Заметка №{note['id']} сохранена: {arg}")


async def cmd_notes(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    notes = user.get("notes", [])
    if not notes:
        await send_long(msg, "Заметок пока нет. Сохранить первую: /note текст")
        return
    await send_long(msg, "Ваши заметки:\n" + "\n".join(f"№{n['id']} — {n['text']}" for n in notes))


async def cmd_note_del(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    try:
        nid = int(arg.split()[0])
    except (ValueError, IndexError):
        await send_long(msg, "Формат: /note_del <номер>. Номера смотреть: /notes")
        return
    for note in user.get("notes", []):
        if note["id"] == nid:
            user["notes"].remove(note)
            await send_long(msg, f"Заметка №{nid} удалена.")
            return
    await send_long(msg, f"Заметка №{nid} не найдена. Номера смотреть: /notes")


async def cmd_remind(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    if not arg:
        await send_long(
            msg,
            "Формат: /remind <когда> <что>\n"
            "Примеры: /remind завтра 18:00 позвонить маме\n"
            "         /remind через 30 минут выключить чайник",
        )
        return
    when, text = split_when_and_text(arg, tz)
    if when is None:
        await send_long(
            msg,
            "Не понял время. Напишите сначала когда, потом что. "
            "Пример: /remind завтра 09:00 зарядить телефон",
        )
        return
    if not text:
        await send_long(msg, "Добавьте текст задачи: /remind <когда> <что напомнить>")
        return
    if when <= datetime.now(tz):
        await send_long(msg, "Это время уже прошло. Укажите время в будущем.")
        return
    rems = user.setdefault("reminders", [])
    rem = {"id": tools.next_id(rems), "text": text, "when": when.isoformat(), "attempts": 0}
    rems.append(rem)
    await send_long(
        msg, f"Хорошо. Напоминание №{rem['id']} на {when.strftime('%d.%m.%Y %H:%M')}: {text}"
    )


async def cmd_reminders(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    rems = user.get("reminders", [])
    if not rems:
        await send_long(msg, "Активных напоминаний нет. Поставить: /remind завтра 18:00 текст")
        return
    lines = []
    for rem in rems:
        when = datetime.fromisoformat(rem["when"])
        lines.append(f"№{rem['id']} — {when.strftime('%d.%m.%Y %H:%M')} — {rem['text']}")
    await send_long(msg, "Активные напоминания:\n" + "\n".join(lines))


async def cmd_rem_del(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    try:
        rid = int(arg.split()[0])
    except (ValueError, IndexError):
        await send_long(msg, "Формат: /rem_del <номер>. Номера смотреть: /reminders")
        return
    for rem in user.get("reminders", []):
        if rem["id"] == rid:
            user["reminders"].remove(rem)
            await send_long(msg, f"Напоминание №{rid} удалено.")
            return
    await send_long(msg, f"Напоминание №{rid} не найдено. Номера смотреть: /reminders")


async def cmd_search(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    if not arg:
        await send_long(msg, "Формат: /search <запрос>")
        return
    bot = getattr(msg, "bot", None)
    status = None
    if bot is not None:
        status = ThinkingStatus(bot, msg.chat.id, ack_text=None)
        await status.start()
    try:
        result = await tools.run_web_search(arg)
    finally:
        if status is not None:
            await status.stop()
    await send_long(msg, result)


async def cmd_status(msg: Message, arg: str, state: dict, user: dict, tz: ZoneInfo) -> None:
    settings = state.get("settings", {})
    storage = f"Gist ({config.GIST_FILENAME})" if config.GIST_ID else "память запуска (GIST_ID не задан)"
    lines = [
        f"Модель: {config.ZAI_MODEL}",
        f"Визуальная модель (фото): {config.ZAI_VISION_MODEL}",
        f"Таймзона: {config.TIMEZONE}",
        f"Память диалога: {len(user.get('history', []))} сообщений (лимит {settings.get('memory_limit') or config.MEMORY_LIMIT})",
        f"Заметок: {len(user.get('notes', []))}",
        f"Активных напоминаний: {len(user.get('reminders', []))}",
        f"Хранилище: {storage}",
        f"Белый список: {('включён (ID: %d, @username: %d)' % (len(config.WHITELIST_IDS), len(config.WHITELIST_USERNAMES))) if (config.WHITELIST_IDS or config.WHITELIST_USERNAMES) else 'выключен'}",
    ]
    await send_long(msg, "\n".join(lines))


COMMANDS = {
    "/start": cmd_start,
    "/help": cmd_help,
    "/reset": cmd_reset,
    "/note": cmd_note,
    "/notes": cmd_notes,
    "/note_del": cmd_note_del,
    "/remind": cmd_remind,
    "/reminders": cmd_reminders,
    "/rem_del": cmd_rem_del,
    "/search": cmd_search,
    "/status": cmd_status,
}


# ---------------------------------------------------------------------------
# Маршрутизация входящих сообщений
# ---------------------------------------------------------------------------

async def ask_llm(bot: Bot, msg: Message, state: dict, user: dict, tz: ZoneInfo) -> None:
    """Свободный текст: цикл с моделью и инструментами. Всё время видно, что бот думает."""
    status = ThinkingStatus(bot, msg.chat.id)
    await status.start()
    try:
        reply = await process_text(state, user, msg.text.strip(), tz)
    except Exception as exc:  # noqa: BLE001
        log.exception("Ошибка при обращении к модели")
        await send_reply(msg, status, f"Не получилось ответить: {exc}")
        return
    await send_reply(msg, status, reply)


async def handle_photo(bot: Bot, msg: Message, state: dict, user: dict, tz: ZoneInfo) -> None:
    """Фото: визуальная модель описывает картинку, дальше обычный цикл инструментов."""
    status = ThinkingStatus(bot, msg.chat.id, ack_text=PHOTO_ACK_TEXT)
    await status.start()
    image = await photos.download_photo(bot, msg)
    if not image:
        await send_reply(msg, status, "Не смог скачать фото. Пришлите его как «фото», а не как файл.")
        return
    description = await photos.describe_image_bytes(image)
    if not description:
        await send_reply(
            msg,
            status,
            "Не получилось разобрать фото: файл слишком большой или визуальная модель "
            "(ZAI_VISION_MODEL) недоступна на вашем ключе Z.ai.\n"
            "Попробуйте позже или опишите товар словами — например: "
            "«найди беспроводные наушники до 5000 рублей».",
        )
        return
    caption = (msg.caption or "").strip()
    if caption:
        composed = f"{caption}\n[К сообщению приложено фото. Описание изображения: {description}]"
    else:
        composed = (
            f"[Пользователь прислал фото без подписи. Описание изображения: {description}. "
            "Если на фото товар — предложи найти его на маркетплейсах (shop_search) "
            "или ответь по сути.]"
        )
    try:
        reply = await process_text(state, user, composed, tz)
    except Exception as exc:  # noqa: BLE001
        log.exception("Ошибка при обработке фото")
        await send_reply(msg, status, f"Не получилось ответить: {exc}")
        return
    await send_reply(msg, status, reply)


async def route(bot: Bot, msg: Message, state: dict, user: dict, tz: ZoneInfo) -> None:
    """Команда -> соответствующий обработчик; обычный текст -> модель."""
    text = msg.text.strip()
    if text.startswith("/"):
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()  # убираем @ИмяБота для команд в группах
        arg = parts[1].strip() if len(parts) > 1 else ""
        handler = COMMANDS.get(cmd)
        if handler is None:
            await send_long(msg, "Не знаю такую команду. /help — что я умею.")
            return
        await handler(msg, arg, state, user, tz)
        return
    await ask_llm(bot, msg, state, user, tz)


async def handle_update(bot: Bot, state: dict, upd: Update, tz: ZoneInfo) -> None:
    """Обрабатывает один апдейт Telegram."""
    msg = upd.message
    if msg is None or not msg.from_user:
        return
    if not config.whitelist_allows(msg.from_user):
        log.info("Сообщение вне белого списка — игнорирую")
        return
    user = get_user(state, msg.from_user)
    if msg.photo:
        await handle_photo(bot, msg, state, user, tz)
        return
    if not msg.text:
        await msg.answer("Пока я понимаю текст и фото — голосовые и видео не расшифровываю.")
        return
    await route(bot, msg, state, user, tz)


# ---------------------------------------------------------------------------
# Напоминания
# ---------------------------------------------------------------------------

async def check_reminders(bot: Bot, state: dict, tz: ZoneInfo) -> None:
    """Рассылает наступившие напоминания всем пользователям."""
    now = datetime.now(tz)
    for uid, user in list(state.get("users", {}).items()):
        for rem in list(user.get("reminders", [])):
            try:
                when = datetime.fromisoformat(rem["when"])
                if when.tzinfo is None:
                    when = when.replace(tzinfo=tz)
            except (KeyError, ValueError):
                user["reminders"].remove(rem)
                continue
            if when > now:
                continue
            try:
                await bot.send_message(int(uid), f"Напоминание: {rem['text']}")
                user["reminders"].remove(rem)
            except Exception as exc:  # noqa: BLE001
                rem["attempts"] = int(rem.get("attempts", 0)) + 1
                log.warning(
                    "Напоминание №%s не доставлено (попытка %s): %s",
                    rem["id"], rem["attempts"], exc,
                )
                if rem["attempts"] >= 5:
                    user["reminders"].remove(rem)
                    log.warning("Напоминание №%s удалено после 5 неудачных попыток", rem["id"])
