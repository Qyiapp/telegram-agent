"""Клиент Z.ai GLM — «мозг» агента.

API платформы Z.ai совместим с OpenAI Chat Completions, поэтому здесь
обычный HTTP-запрос: POST {ZAI_BASE_URL}/chat/completions.

При временных сбоях (перегрузка 429, ошибки 5xx, проблемы сети) запрос
повторяется сам: 3 попытки с паузами 5 / 15 / 30 секунд. Пользователь в
это время видит в чате «печатает…» и «Думаю над ответом…» — значит, бот
работает, просто Z.ai отвечает не сразу.
"""

import asyncio
import json
import logging

import httpx

from . import config

log = logging.getLogger(__name__)

# Статусы, при которых имеет смысл повторить запрос позже.
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_DELAYS = (5, 15, 30)  # секунд между попытками


def _friendly_error(status: int, snippet: str) -> str:
    """Человекочитаемая причина по коду ответа Z.ai."""
    if status in (401, 403):
        return (
            f"Z.ai API вернул код {status}: ключ ZAI_API_KEY неверный или у него "
            f"нет доступа к этой модели ({snippet}). Проверьте ключ на z.ai и "
            "секрет ZAI_API_KEY в настройках репозитория."
        )
    if status == 429:
        return (
            "Z.ai сейчас перегружен (код 429, сервис просит подождать). "
            "Ключ и модель в порядке — напишите боту ещё раз через минуту-две, "
            "он ответит. Если это повторяется каждый час, смените модель на "
            "бесплатную: секрет ZAI_MODEL = glm-4.7-flash."
        )
    if status == 404:
        return (
            f"Z.ai API вернул 404: не найден такой адрес или модель ({snippet}). "
            "Проверьте имя модели (секрет ZAI_MODEL) и адрес ZAI_BASE_URL."
        )
    return (
        f"Z.ai API вернул код {status}: {snippet}. Проверьте ZAI_API_KEY, "
        "имя модели ZAI_MODEL и соединение с интернетом."
    )


async def _post_with_retry(url: str, headers: dict, payload: dict) -> httpx.Response:
    """POST с повторами при 429/5xx/сетевых сбоях. Возврат — только 200 или исключение."""
    attempt = 0
    while True:
        try:
            async with httpx.AsyncClient(timeout=180) as client:
                return await client.post(url, headers=headers, json=payload)
        except httpx.TransportError as exc:
            if attempt >= len(RETRY_DELAYS):
                raise RuntimeError(
                    "Нет связи с api.z.ai "
                    f"({exc.__class__.__name__}). Проверьте интернет и напишите "
                    "боту ещё раз — он попробует снова."
                ) from exc
            delay = RETRY_DELAYS[attempt]
            attempt += 1
            log.warning("Сбой сети (%s) — повтор через %d с", exc, delay)
            await asyncio.sleep(delay)


async def chat(
    messages: list[dict],
    tools: list[dict] | None = None,
    model: str | None = None,
    send_thinking: bool = True,
) -> dict:
    """Один запрос к модели (с авто-повторами при перегрузке).

    Возвращает сообщение ассистента: dict с полями role/content и,
    если модель решила использовать инструмент, tool_calls.
    model — имя модели (по умолчанию ZAI_MODEL); send_thinking=False
    отключает параметр thinking (для визуальных Flash-моделей он не нужен).
    """
    payload: dict = {
        "model": model or config.ZAI_MODEL,
        "messages": messages,
        "temperature": 0.7,
        "stream": False,
    }
    if send_thinking and config.ZAI_THINKING:
        payload["thinking"] = {"type": config.ZAI_THINKING}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {config.ZAI_API_KEY}",
        "Content-Type": "application/json",
    }
    url = f"{config.ZAI_BASE_URL}/chat/completions"

    attempt = 0
    while True:
        response = await _post_with_retry(url, headers, payload)

        if response.status_code == 200:
            data = response.json()
            try:
                return data["choices"][0]["message"]
            except (KeyError, IndexError, TypeError) as exc:
                raise RuntimeError(
                    f"Неожиданный ответ Z.ai: {json.dumps(data, ensure_ascii=False)[:300]}"
                ) from exc

        snippet = response.text[:300].replace("\n", " ")
        log.error("Z.ai вернул HTTP %s: %s", response.status_code, snippet)

        if response.status_code in RETRY_STATUS and attempt < len(RETRY_DELAYS):
            delay = RETRY_DELAYS[attempt]
            retry_after = response.headers.get("retry-after", "")
            if retry_after.isdigit() and 0 < int(retry_after) <= 90:
                delay = max(delay, int(retry_after))
            attempt += 1
            log.warning("HTTP %s — повтор %d/3 через %d с", response.status_code, attempt, delay)
            await asyncio.sleep(delay)
            continue

        raise RuntimeError(_friendly_error(response.status_code, snippet))


async def describe_image(data_url: str, prompt: str) -> str:
    """Просит визуальную модель описать изображение.

    data_url — картинка в формате data:image/jpeg;base64,...
    Формат запроса — OpenAI-совместимый: блок image_url в content.
    """
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": data_url}},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    message = await chat(
        messages, model=config.ZAI_VISION_MODEL, send_thinking=False
    )
    return (message.get("content") or "").strip()
