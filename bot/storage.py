"""Хранение состояния агента.

Состояние (история диалогов, заметки, напоминания, настройки, offset
полученных апдейтов) сериализуется в один JSON и хранится в секретном
GitHub Gist — это «база данных», которая живёт прямо в GitHub и доступна
и боту (GitHub Actions), и веб-странице настроек (GitHub Pages).

Если GIST_ID/GH_TOKEN не заданы, используется хранилище в памяти —
удобно для локальных экспериментов, но данные живут до конца запуска.
"""

import json
import logging

import httpx

log = logging.getLogger(__name__)

DEFAULT_SETTINGS = {
    "bot_name": "Ассистент",
    "persona": "",
    "memory_limit": 60,
    "timezone": "",
}

DEFAULT_STATE = {
    "offset": None,
    "settings": dict(DEFAULT_SETTINGS),
    "users": {},
}


def merge_defaults(state: dict | None) -> dict:
    """Дописывает недостающие ключи, чтобы старый/повреждённый JSON не ломал бота."""
    try:
        source = json.loads(json.dumps(state or {}))
    except (TypeError, ValueError):
        source = {}
    merged = json.loads(json.dumps(DEFAULT_STATE))
    for key, value in source.items():
        if value is not None:
            merged[key] = value
    settings = dict(DEFAULT_SETTINGS)
    settings.update(source.get("settings") or {})
    merged["settings"] = settings
    merged["users"] = source.get("users") or {}
    merged.setdefault("offset", None)
    return merged


class GistStorage:
    """Состояние в файле JSON внутри секретного GitHub Gist."""

    def __init__(self, gist_id: str, token: str, filename: str) -> None:
        self.gist_id = gist_id
        self.token = token
        self.filename = filename
        self.api = "https://api.github.com"

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def load(self) -> dict:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                f"{self.api}/gists/{self.gist_id}", headers=self._headers()
            )
        if response.status_code == 401:
            raise RuntimeError(
                "GitHub вернул 401: GH_TOKEN не подходит. Нужен classic-токен "
                "с правом gist (Fine-grained токены гисты не поддерживают)."
            )
        if response.status_code == 404:
            raise RuntimeError(
                "Gist не найден (404): проверьте GIST_ID — это идентификатор "
                "из URL гиста, и убедитесь, что токен имеет доступ к нему."
            )
        response.raise_for_status()
        files = response.json().get("files", {})
        raw = (files.get(self.filename) or {}).get("content") or "{}"
        try:
            return merge_defaults(json.loads(raw))
        except json.JSONDecodeError:
            log.warning("Файл состояния повреждён, начинаю с пустого состояния")
            return merge_defaults({})

    async def save(self, state: dict) -> None:
        payload = {
            "files": {self.filename: {"content": json.dumps(state, ensure_ascii=False)}}
        }
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.patch(
                f"{self.api}/gists/{self.gist_id}",
                headers=self._headers(),
                json=payload,
            )
        if response.status_code != 200:
            raise RuntimeError(
                f"Не удалось сохранить состояние в Gist (HTTP {response.status_code})."
            )


class MemoryStorage:
    """Состояние в оперативной памяти (локальные тесты без Gist)."""

    def __init__(self) -> None:
        self._state = merge_defaults({})

    async def load(self) -> dict:
        return json.loads(json.dumps(self._state))

    async def save(self, state: dict) -> None:
        self._state = state
