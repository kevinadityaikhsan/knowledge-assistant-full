"""Authenticated evaluation requests, token renewal, server-sent events and local settings."""

import json
from pathlib import Path
from threading import Lock
from typing import Any

import httpx

API = "http://localhost:8000/api/v1"


def read_env() -> dict[str, str]:
    lines = (Path(__file__).resolve().parents[1] / ".env").read_text("utf-8-sig").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def read_events(stream: str) -> list[tuple[str, dict]]:
    events = []
    for block in stream.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if line and not line.startswith(":")
        )
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


class ApiClient(httpx.Client):
    def __init__(self, base_url: str = API, **options: Any) -> None:
        super().__init__(base_url=base_url, timeout=300, **options)
        self._refresh_lock = Lock()

    def send(self, request: httpx.Request, **options: Any) -> httpx.Response:
        request.read()
        token = request.headers.get("Authorization")
        response = super().send(request, **options)
        if response.status_code != 401:
            return response
        try:
            expired = response.json()["error"]["code"] == "TOKEN_EXPIRED"
        except (ValueError, KeyError, TypeError):
            return response
        if not expired:
            return response
        response.close()
        with self._refresh_lock:
            if self.headers.get("Authorization") == token:
                renewed = super().send(self.build_request("POST", "/auth/refresh"))
                renewed.raise_for_status()
                self.headers["Authorization"] = f"Bearer {renewed.json()['access_token']}"
            request.headers["Authorization"] = self.headers["Authorization"]
        return super().send(request, **options)
