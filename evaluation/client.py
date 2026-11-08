"""HTTP client for authenticated evaluation requests and serialized token renewal."""

from threading import Lock
from typing import Any

import httpx

API = "http://localhost:8000/api/v1"


class ApiClient(httpx.Client):
    def __init__(self, **options: Any) -> None:
        super().__init__(base_url=API, timeout=300, **options)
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
