"""Read-only PostgreSQL analytics views, their readers and Superset's database connections."""

import json
import os
from contextlib import closing

import psycopg2
import psycopg2.extensions
from psycopg2 import sql
from sqlalchemy.engine import URL, make_url
from superset.app import create_app

ROLE = "superset_ro"
TRINO_ROLE = "trino_ro"
LABELS = {"litellm": "LiteLLM", "mlflow": "MLflow", "mem0": "Mem0"}
# Trino reads LiteLLM spend alone.
READERS = {"litellm": (ROLE, TRINO_ROLE), "mlflow": (ROLE,), "mem0": (ROLE,)}
VIEWS = {
    "litellm": {
        "spend": (
            "LiteLLM_SpendLogs",
            (
                '"startTime" AS started_at, "endTime" AS ended_at, model_group AS alias, '
                "model, spend, prompt_tokens, completion_tokens, total_tokens, "
                "request_duration_ms, status"
            ),
        ),
    },
    "mlflow": {
        "experiments": (
            "experiments",
            "experiment_id, name, lifecycle_stage, creation_time, last_update_time",
        ),
        "runs": ("runs", "run_uuid, name, status, start_time, end_time, experiment_id"),
        "metrics": ("latest_metrics", "run_uuid, key, value, timestamp, step"),
    },
    "mem0": {
        # Paths name accounts and memories; the view keeps their shape alone.
        "requests": (
            "request_logs",
            (
                "method, regexp_replace(regexp_replace(path, '/users/[^/]+', '/users/{user_id}'), "
                "'/memories/[0-9a-fA-F-]{36}', '/memories/{memory_id}') AS path, "
                "status_code, latency_ms, created_at"
            ),
        ),
    },
}


def connect(database: str) -> psycopg2.extensions.connection:
    admin = make_url(os.environ["POSTGRES_ADMIN_URL"])
    return psycopg2.connect(
        host=admin.host,
        port=admin.port,
        user=admin.username,
        password=admin.password,
        dbname=database,
    )


def prepare_reader(password: str) -> None:
    with closing(connect("postgres")) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,))
        if cursor.fetchone() is None:
            cursor.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(ROLE)))
        cursor.execute(
            sql.SQL(
                "ALTER ROLE {} NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD %s"
            ).format(sql.Identifier(ROLE)),
            (password,),
        )
        cursor.execute(
            sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(
                sql.Identifier(ROLE)
            )
        )
        connection.commit()


def prepare_views(database: str) -> None:
    with closing(connect(database)) as connection, connection.cursor() as cursor:
        cursor.execute("CREATE SCHEMA IF NOT EXISTS analytics")
        for name, (table, columns) in VIEWS[database].items():
            cursor.execute("SELECT to_regclass(%s)", (f'public."{table}"',))
            if cursor.fetchone()[0] is not None:
                # Replaced inside this transaction, so readers never see the view missing and
                # its columns can change type.
                cursor.execute(
                    sql.SQL("DROP VIEW IF EXISTS analytics.{}").format(
                        sql.Identifier(name)
                    )
                )
                cursor.execute(
                    sql.SQL(
                        "CREATE VIEW analytics.{} AS SELECT {} FROM public.{}"
                    ).format(
                        sql.Identifier(name),
                        sql.SQL(columns),
                        sql.Identifier(table),
                    )
                )
        for role in READERS[database]:
            reader = sql.Identifier(role)
            cursor.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(database), reader
                )
            )
            cursor.execute(
                sql.SQL("GRANT USAGE ON SCHEMA analytics TO {}").format(reader)
            )
            cursor.execute(
                sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO {}").format(
                    reader
                )
            )
        connection.commit()


def main() -> None:
    password = os.environ["POSTGRES_SUPERSET_READER_PASSWORD"]
    if not password:
        raise RuntimeError("POSTGRES_SUPERSET_READER_PASSWORD must be set")
    admin = make_url(os.environ["POSTGRES_ADMIN_URL"])
    prepare_reader(password)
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
        headers["X-CSRFToken"] = client.get(
            "/api/v1/security/csrf_token/", headers=headers
        ).json["result"]
        existing = client.get(
            "/api/v1/database/?q=(page_size:100)", headers=headers
        ).json["result"]
        for database in VIEWS:
            prepare_views(database)
            name = f"{LABELS[database]} (PostgreSQL)"
            uri = URL.create(
                "postgresql+psycopg2",
                username=ROLE,
                password=password,
                host=admin.host,
                port=admin.port,
                database=database,
            ).render_as_string(hide_password=False)
            payload = {
                "database_name": name,
                "sqlalchemy_uri": uri,
                "expose_in_sqllab": True,
                "allow_dml": False,
                "allow_ctas": False,
                "allow_cvas": False,
                "allow_file_upload": False,
                "extra": json.dumps(
                    {
                        "engine_params": {
                            "connect_args": {"options": "-csearch_path=analytics"}
                        }
                    }
                ),
            }
            saved = next(
                (item for item in existing if item["database_name"] == name), None
            )
            response = (
                client.put(
                    f"/api/v1/database/{saved['id']}", json=payload, headers=headers
                )
                if saved
                else client.post("/api/v1/database/", json=payload, headers=headers)
            )
            if response.status_code not in {200, 201}:
                raise RuntimeError(
                    f"Superset connection configuration failed for {database}: "
                    f"{response.status_code}"
                )
    print("Read-only PostgreSQL analytics connections are configured.")


if __name__ == "__main__":
    main()
