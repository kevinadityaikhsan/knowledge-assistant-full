"""Synchronizes provisioned charts through Superset's authenticated import API."""

import os
from pathlib import Path

from superset.app import create_app


def main() -> None:
    app = create_app()
    with app.test_client() as client:
        response = client.post(
            "/api/v1/security/login",
            json={
                "username": "admin",
                "password": os.environ["SUPERSET_ADMIN_PASSWORD"],
                "provider": "db",
                "refresh": False,
            },
        )
        if response.status_code != 200:
            raise RuntimeError("Superset admin authentication failed")
        headers = {"Authorization": f"Bearer {response.json['access_token']}"}
        headers["X-CSRFToken"] = client.get("/api/v1/security/csrf_token/", headers=headers).json[
            "result"
        ]
        with Path("/tmp/charts.zip").open("rb") as bundle:
            response = client.post(
                "/api/v1/chart/import/",
                data={"formData": (bundle, "charts.zip"), "overwrite": "true"},
                headers=headers,
            )
        if response.status_code != 200:
            raise RuntimeError(f"Superset chart import failed: {response.status_code}")


if __name__ == "__main__":
    main()
