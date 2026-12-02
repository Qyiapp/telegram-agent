"""Клиент Z.ai GLM — «мозг» агента.

API платформы Z.ai совместим с OpenAI Chat Completions, поэтому здесь
обычный HTTP-запрос: POST {ZAI_BASE_URL}/chat/completions.
"""

import json
import logging

import httpx

from . import config

log = logging.getLogger(__name__)


async def chat(
    messages: list[dict],
    tools: list[dict] | None = None,
    model: str | None = None,
    send_thinking: bool = True,
) -> dict:
    """Один запрос к модели.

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

    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(url, headers=headers, json=payload)

    if response.status_code != 200:
        snippet = response.text[:300].replace("\n", " ")
        log.error("Z.ai вернул HTTP %s: %s", response.status_code, snippet)
        raise RuntimeError(
            f"Z.ai API вернул код {response.status_code}: {snippet}. "
            "Проверьте ZAI_API_KEY и имя модели ZAI_MODEL."
        )

    data = response.json()
    try:
        return data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(
            f"Неожиданный ответ Z.ai: {json.dumps(data, ensure_ascii=False)[:300]}"
        ) from exc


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
