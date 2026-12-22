"""Thin client for the LiteLLM Proxy admin API (calls made with the master key)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx


class LiteLLMError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"LiteLLM HTTP {status}: {body[:500]}")
        self.status = status
        self.body = body


class LiteLLMAdmin:
    def __init__(self, base_url: str, master_key: str, client: httpx.Client | None = None, timeout: float = 30):
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)
        self._headers = {"Authorization": f"Bearer {master_key}"}

    def _call(self, method: str, path: str, headers: dict | None = None, **kw) -> Any:
        try:
            resp = self._client.request(method, path, headers=headers or self._headers, **kw)
        except httpx.HTTPError as exc:   # the gateway is not responding – this is not a key error
            raise LiteLLMError(503, f"LiteLLM gateway unavailable: {exc}") from exc
        if resp.status_code >= 400:
            raise LiteLLMError(resp.status_code, resp.text)
        return resp.json() if resp.content else None

    # --- keys ----------------------------------------------------------------
    def generate_key(self, payload: dict) -> dict:
        return self._call("POST", "/key/generate", json=payload)

    def own_key_info(self, key: str) -> dict | None:
        """Key info fetched WITH that key (proof of possession; the key never ends up in a URL
        or in access logs). None if the key is invalid; a gateway failure → LiteLLMError."""
        try:
            data = self._call("GET", "/key/info", headers={"Authorization": f"Bearer {key}"})
        except LiteLLMError as exc:
            if 400 <= exc.status < 500:
                return None
            raise
        return (data or {}).get("info")

    def delete_keys_by_alias(self, aliases: list[str]) -> dict:
        return self._call("POST", "/key/delete", json={"key_aliases": aliases})

    def iter_keys(self, team_id: str | None = None, key_alias: str | None = None) -> Iterator[dict]:
        page = 1
        while True:
            params: dict[str, Any] = {"return_full_object": "true", "page": page, "size": 100}
            if team_id:
                params["team_id"] = team_id
            if key_alias:
                params["key_alias"] = key_alias
            data = self._call("GET", "/key/list", params=params)
            for key in data.get("keys", []):
                if isinstance(key, dict):
                    yield key
            if page >= int(data.get("total_pages") or 1):
                return
            page += 1

    # --- teams (= courses) --------------------------------------------------
    def new_team(self, payload: dict) -> dict:
        return self._call("POST", "/team/new", json=payload)

    def team_info(self, team_id: str) -> dict | None:
        try:
            data = self._call("GET", "/team/info", params={"team_id": team_id})
        except LiteLLMError as exc:
            if exc.status in (400, 404):
                return None
            raise
        return (data or {}).get("team_info")

    def update_team(self, payload: dict) -> dict:
        return self._call("POST", "/team/update", json=payload)

    def list_teams(self) -> list[dict]:
        data = self._call("GET", "/team/list")
        return data if isinstance(data, list) else data.get("teams", [])
