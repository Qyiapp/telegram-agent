"""Фото от пользователя: визуальная модель описывает картинку.

Пайплайн поиска по фото:
1) скачиваем самое большое фото сообщения из Telegram;
2) отправляем визуальной модели Z.ai (по умолчанию glm-5.3-flash) с просьбой
   описать картинку / дать название товара для поиска;
3) описание попадает в диалог как текст, дальше работает обычный цикл
   инструментов: модель сама вызовет shop_search, web_search или ответит сама.
"""

import base64
import logging

from aiogram import Bot
from aiogram.types import Message

from . import config, llm

log = logging.getLogger(__name__)

DESCRIBE_PROMPT = (
    "Опиши изображение по-русски в 2-4 предложениях. Если на фото товар — "
    "начни с короткого названия для поиска на маркетплейсах: категория, бренд "
    "(если виден), цвет, ключевые признаки, надписи на упаковке. Если это "
    "скриншот, документ или что-то другое — перечисли главное содержимое. "
    "Без приветствий и вступлений, только описание."
)


async def download_photo(bot: Bot, msg: Message) -> bytes | None:
    """Скачивает самый большой вариант фото сообщения."""
    photos = msg.photo or []
    if not photos:
        return None
    file_id = photos[-1].file_id  # последний элемент списка — наибольший размер
    try:
        file = await bot.get_file(file_id)
        buf = await bot.download(file)
        data = buf.getvalue() if buf else b""
        return data or None
    except Exception as exc:  # noqa: BLE001
        log.warning("Не удалось скачать фото: %s", exc)
        return None


async def describe_image_bytes(image: bytes) -> str | None:
    """Просит визуальную модель описать фото. None — если не получилось."""
    if not image or len(image) > config.PHOTO_MAX_BYTES:
        return None
    b64 = base64.b64encode(image).decode("ascii")
    data_url = f"data:image/jpeg;base64,{b64}"
    try:
        description = await llm.describe_image(data_url, DESCRIBE_PROMPT)
    except Exception as exc:  # noqa: BLE001
        log.warning("Визуальная модель не ответила: %s", exc)
        return None
    return description or None
