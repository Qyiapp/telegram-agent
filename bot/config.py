"""Все настройки бота читаются из переменных окружения.

Локально можно положить файл .env рядом с проектом — он подхватится
автоматически. В GitHub те же значения задаются как секреты репозитория.
"""

import hashlib
import os
import re
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv необязателен: в Actions его роль играют секреты
    pass


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


# --- Telegram ---------------------------------------------------------------
BOT_TOKEN = _env("BOT_TOKEN")

# --- Z.ai GLM: «мозг» агента --------------------------------------------------
ZAI_API_KEY = _env("ZAI_API_KEY")
ZAI_BASE_URL = _env("ZAI_BASE_URL", "https://api.z.ai/api/paas/v4").rstrip("/")
ZAI_MODEL = _env("ZAI_MODEL", "glm-4.6")
# Визуальная модель: описывает фото пользователя (поиск товаров по картинке).
# glm-5.3-flash — официально задокументирована с вводом изображений и очень
# дешёвая; если на вашем аккаунте доступна glm-4.6v-flash — она бесплатна.
ZAI_VISION_MODEL = _env("ZAI_VISION_MODEL", "glm-5.3-flash")
# "disabled" — быстрые и дешёвые ответы; "enabled" — включить размышления;
# пустая строка — не отправлять параметр вообще.
ZAI_THINKING = _env("ZAI_THINKING", "disabled")

# --- Хранилище состояния (секретный Gist в GitHub) -----------------------------
GIST_ID = _env("GIST_ID")
GIST_FILENAME = _env("GIST_FILENAME", "agent-state.json")
GH_TOKEN = _env("GH_TOKEN")  # classic-токен с правом gist

# --- Поведение -----------------------------------------------------------------
TIMEZONE = _env("TIMEZONE", "Europe/Minsk")
MEMORY_LIMIT = int(_env("MEMORY_LIMIT", "60"))  # сколько сообщений диалога помнить
POLL_SECONDS = int(_env("POLL_SECONDS", "45"))  # сколько секунд бот «дежурит» за запуск (в bot.yml задано 260 — почти непрерывное дежурство)
MAX_TOOL_ROUNDS = int(_env("MAX_TOOL_ROUNDS", "3"))  # максимум цепочек вызова инструментов
PHOTO_MAX_BYTES = int(_env("PHOTO_MAX_BYTES", "4000000"))  # максимальный размер фото
REMINDER_TICK = int(_env("REMINDER_TICK", "30"))  # раз в сколько секунд проверять напоминания
PORT = int(_env("PORT", "8080"))  # порт HTTP-сервера в webhook-режиме (Render задаёт сам)

# --- Режим работы: GitHub Actions (по умолчанию) или постоянный сервер Render ---
# Render автоматически задаёт RENDER_EXTERNAL_URL — если он есть, бот принимает
# сообщения через webhook и отвечает мгновенно. WEBHOOK_URL — то же самое для
# своего хостинга/локальных тестов.
WEBHOOK_BASE = (_env("RENDER_EXTERNAL_URL") or _env("WEBHOOK_URL")).rstrip("/")

# Секрет Telegram, которым бот проверяет, что запрос пришёл именно от Telegram
# (заголовок X-Telegram-Bot-Api-Secret-Token). Выводим детерминированно из токена.
WEBHOOK_SECRET = _env("WEBHOOK_SECRET") or hashlib.sha256(
    ("tg-webhook:" + BOT_TOKEN).encode("utf-8")
).hexdigest()[:32]

# ACTIONS_SLEEP=yes означает: сообщения принимает постоянный сервер (Render),
# а эта «смена» только разсылает напоминания и завершается (страховка, если
# Render недоступен). Ставится секретом ACTIONS_SLEEP в GitHub.
ACTIONS_SLEEP = _env("ACTIONS_SLEEP").lower() in ("1", "yes", "true", "on")

# Белый список: Telegram ID (числа) и/или @username через запятую.
# Пример: 555000111, @ivan, petr_ivanov
# Пусто — бот отвечает любому, кто его найдёт.

# Telegram username: латинские буквы, цифры, подчёркивания; 3-64 символа
# (у настоящих username минимум 5, но проверяем мягко).
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,64}$")


def _parse_whitelist(raw: str) -> tuple[set[int], set[str]]:
    """Разбирает значения WHITELIST: числа -> ID, остальное -> @username."""
    ids: set[int] = set()
    names: set[str] = set()
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if part.isdigit():
            ids.add(int(part))
        elif _USERNAME_RE.match(part.lstrip("@")):
            names.add(part.lstrip("@").lower())
    return ids, names


WHITELIST_IDS, WHITELIST_USERNAMES = _parse_whitelist(_env("WHITELIST"))


def whitelist_allows(user) -> bool:
    """True, если пользователь проходит белый список (ID или @username)."""
    if not WHITELIST_IDS and not WHITELIST_USERNAMES:
        return True  # список пуст — отвечаем всем
    if getattr(user, "id", None) in WHITELIST_IDS:
        return True
    username = getattr(user, "username", None)
    return bool(username) and username.lower() in WHITELIST_USERNAMES

# Характер бота по умолчанию; меняется и через веб-страницу настроек (Gist).
PERSONA = _env(
    "PERSONA",
    "Ты — дружелюбный личный ассистент. Отвечай кратко и по делу, "
    "на том языке, на котором пишет пользователь.",
)


def validate() -> list[str]:
    """Список проблем с настройками. Пустой список — всё хорошо."""
    problems: list[str] = []
    if not BOT_TOKEN:
        problems.append(
            "Не задан BOT_TOKEN — это токен бота от @BotFather "
            "(секрет репозитория или переменная в .env)."
        )
    if not ZAI_API_KEY:
        problems.append(
            "Не задан ZAI_API_KEY — ключ платформы Z.ai "
            "(секрет репозитория или переменная в .env)."
        )
    if bool(GIST_ID) != bool(GH_TOKEN):
        problems.append(
            "Задан только один из GIST_ID / GH_TOKEN. Нужны оба (Gist станет базой "
            "данных) либо оба пустые — тогда состояние живёт только в памяти запуска."
        )
    return problems
