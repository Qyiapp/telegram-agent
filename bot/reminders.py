"""Понимание времени на русском: «завтра 18:00», «через 30 минут», «1 марта 12:00»."""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import dateparser

log = logging.getLogger(__name__)


def parse_when(text: str, tz: ZoneInfo, now: datetime | None = None) -> datetime | None:
    """Разбирает описание времени. Возвращает datetime в таймзоне пользователя или None."""
    if not text or not text.strip():
        return None
    now = now or datetime.now(tz)
    parsed = dateparser.parse(
        text,
        languages=["ru"],
        settings={
            "PREFER_DATES_FROM": "future",
            "RELATIVE_BASE": now.replace(tzinfo=None),
            "RETURN_AS_TIMEZONE_AWARE": False,
        },
    )
    if parsed is None:
        return None
    return parsed.replace(tzinfo=tz)


def split_when_and_text(arg: str, tz: ZoneInfo, now: datetime | None = None):
    """Отделяет «когда» от текста задачи.

    Пробует самые длинные префиксы фразы:
    «завтра 18:00 купить хлеб» -> (datetime «завтра 18:00», «купить хлеб»).
    Если время распознать не удалось, возвращает (None, весь аргумент).
    """
    words = arg.split()
    best: tuple[datetime, int] | None = None
    for i in range(1, len(words) + 1):
        head = " ".join(words[:i])
        dt = parse_when(head, tz, now)
        if dt is not None:
            best = (dt, i)
    if best is None:
        return None, arg.strip()
    dt, cut = best
    rest = " ".join(words[cut:]).strip()
    return dt, rest
