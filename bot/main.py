"""Точка входа: одна «смена» бота — или постоянный сервер с webhook.

Есть два режима:

1. GitHub Actions (по умолчанию): смена стартует по расписанию каждые 5 минут
   и почти всё это время слушает Telegram (POLL_SECONDS задан в bot.yml).
   Во время дежурства бот отвечает на сообщения (обычно за 5–60 секунд) и
   проверяет напоминания каждые ~30 секунд. Состояние сохраняется в Gist.

2. Постоянный сервер (Render / любой хостинг с RENDER_EXTERNAL_URL или
   WEBHOOK_URL): бот ставит webhook и держит маленький HTTP-сервер. Telegram
   сам доставляет сообщения — ответы за секунды. Напоминания проверяются
   фоновым циклом каждые REMINDER_TICK секунд.

Переменная ACTIONS_SLEEP=yes (секрет репозитория) означает: сообщения
принимает постоянный сервер, а эта «смена» в Actions только разсылает
напоминания (страховка на случай недоступности сервера).

Локальный запуск: заполните файл .env (см. .env.example) и выполните
    python -m bot.main
"""

import asyncio
import logging
import time
from zoneinfo import ZoneInfo

from aiogram import Bot

from . import agent, config
from .storage import GistStorage, MemoryStorage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("bot")


def make_storage():
    """Gist как база данных, либо память запуска, если Gist не настроен."""
    if config.GIST_ID and config.GH_TOKEN:
        log.info(
            "Хранилище: GitHub Gist %s (файл %s)", config.GIST_ID, config.GIST_FILENAME
        )
        return GistStorage(config.GIST_ID, config.GH_TOKEN, config.GIST_FILENAME)
    log.info(
        "GIST_ID/GH_TOKEN не заданы — состояние будет только в памяти этого запуска"
    )
    return MemoryStorage()


def _reminders_left(state: dict) -> int:
    """Сколько активных напоминаний у всех пользователей (для экономных сохранений)."""
    return sum(
        len(user.get("reminders", []))
        for user in state.get("users", {}).values()
    )


async def poll_cycle(bot: Bot, state: dict, storage, tz: ZoneInfo) -> None:
    """Слушает Telegram POLL_SECONDS секунд и обрабатывает сообщения.

    Между long-polling запросами проверяет напоминания (раз в ~30 секунд):
    так напоминания приходят вовремя даже внутри одной смены.
    """
    deadline = time.monotonic() + config.POLL_SECONDS
    offset = state.get("offset")
    reminder_tick = max(15, config.REMINDER_TICK)
    last_reminder_check = 0.0

    if offset is None:
        # Первый запуск: забираем накопившиеся апдейты, обрабатываем до 20 самых
        # свежих, остальную старую очередь пропускаем.
        try:
            updates = await bot.get_updates(timeout=0, allowed_updates=["message"])
        except Exception as exc:  # noqa: BLE001
            log.warning("get_updates: %s", exc)
            return
        if not updates:
            return
        for upd in updates[-20:]:
            state["offset"] = upd.update_id + 1
            await agent.handle_update(bot, state, upd, tz)
        await storage.save(state)
        return

    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        poll_timeout = max(1, min(10, int(remaining)))
        try:
            updates = await bot.get_updates(
                offset=offset, timeout=poll_timeout, allowed_updates=["message"]
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("get_updates: %s", exc)
            await asyncio.sleep(2)
            continue
        for upd in updates:
            offset = upd.update_id + 1
            state["offset"] = offset
            await agent.handle_update(bot, state, upd, tz)
        if updates:
            await storage.save(state)
        # Проверка напоминаний между опросами Telegram.
        if time.monotonic() - last_reminder_check >= reminder_tick:
            last_reminder_check = time.monotonic()
            try:
                before = _reminders_left(state)
                await agent.check_reminders(bot, state, tz)
                if _reminders_left(state) != before:
                    await storage.save(state)
            except Exception as exc:  # noqa: BLE001
                log.warning("Проверка напоминаний: %s", exc)


# ---------------------------------------------------------------------------
# Постоянный сервер (webhook-режим): Render или любой хостинг с HTTPS
# ---------------------------------------------------------------------------

async def serve_forever(bot: Bot, state: dict, storage, tz: ZoneInfo) -> None:
    """Ставит webhook и держит HTTP-сервер: сообщения мгновенно, напоминания — фоном."""
    from aiohttp import web

    from aiogram import Dispatcher
    from aiogram.types import Update
    from aiogram.webhook.aiohttp_server import SimpleRequestHandler

    path = "/webhook/" + config.BOT_TOKEN
    url = config.WEBHOOK_BASE + path
    await bot.set_webhook(
        url,
        secret_token=config.WEBHOOK_SECRET,
        allowed_updates=["message"],
        drop_pending_updates=False,
    )
    log.info("Webhook установлен (адрес скрыт), сообщения теперь мгновенные")

    dp = Dispatcher()

    @dp.message()
    async def on_message(message, bot_: Bot):  # noqa: ANN001
        # handle_update ждёт Update — оборачиваем Message; update_id в webhook-режиме не нужен
        update = Update(update_id=0, message=message)
        await agent.handle_update(bot_, state, update, tz)
        try:
            await storage.save(state)
        except Exception:  # noqa: BLE001
            log.exception("Не удалось сохранить состояние в Gist")

    async def reminder_loop(_app) -> None:
        while True:
            await asyncio.sleep(max(10, config.REMINDER_TICK))
            try:
                await agent.check_reminders(bot, state, tz)
                await storage.save(state)
            except Exception:  # noqa: BLE001
                log.exception("Ошибка фонового цикла напоминаний")

    async def start_background(_app) -> None:
        # on_startup ждёт завершения корутины, поэтому цикл — отдельной задачей
        _app["reminder_task"] = asyncio.create_task(reminder_loop())

    app = web.Application()
    app.router.add_post(
        path,
        SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=config.WEBHOOK_SECRET),
    )

    async def health(_request):
        return web.Response(text="bot is alive")

    app.router.add_get("/", health)
    app.on_startup.append(start_background)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", config.PORT)
    await site.start()
    log.info("HTTP-сервер слушает порт %d", config.PORT)
    while True:
        await asyncio.sleep(3600)


async def run() -> None:
    problems = config.validate()
    if problems:
        for problem in problems:
            log.error(problem)
        raise SystemExit(1)

    log.info(
        "Модель: %s | таймзона: %s | дежурство: %s с",
        config.ZAI_MODEL, config.TIMEZONE, config.POLL_SECONDS,
    )
    if config.WHITELIST_IDS or config.WHITELIST_USERNAMES:
        log.info(
            "Белый список: включён (%d значений)",
            len(config.WHITELIST_IDS) + len(config.WHITELIST_USERNAMES),
        )
    else:
        log.warning(
            "WHITELIST пуст — бот отвечает любому, кто его найдёт "
            "(тратится лимит вашего ключа Z.ai). Рекомендую задать WHITELIST."
        )

    tz = ZoneInfo(config.TIMEZONE)
    storage = make_storage()

    async with Bot(token=config.BOT_TOKEN) as bot:
        state = await storage.load()

        if config.WEBHOOK_BASE:
            # Постоянный сервер: webhook + HTTP-сервер; сюда попадаем навсегда.
            await serve_forever(bot, state, storage, tz)
            return

        await agent.check_reminders(bot, state, tz)

        if config.ACTIONS_SLEEP:
            # Сообщения принимает постоянный сервер (Render); в Actions только
            # разошли напоминания и вышли — не мешаем webhook’у.
            log.info("ACTIONS_SLEEP включён: дежурство отключено, разосланы напоминания")
            await storage.save(state)
            return

        # Страховка: если раньше стоял webhook, long polling вернёт конфликт 409.
        try:
            await bot.delete_webhook(drop_pending_updates=False)
        except Exception:  # noqa: BLE001
            pass
        await poll_cycle(bot, state, storage, tz)
        await agent.check_reminders(bot, state, tz)
        await storage.save(state)
    log.info("Смена окончена, состояние сохранено")


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except SystemExit:
        raise
    except Exception:
        log.exception("Критическая ошибка запуска")
        raise SystemExit(1)
