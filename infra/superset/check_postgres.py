"""Check analytics reads and database permission boundaries against the running tools."""

import json
import os
from contextlib import closing
from pathlib import Path

import psycopg2
import yaml
from configure_postgres import ROLE, VIEWS
from psycopg2 import sql
from sqlalchemy.engine import URL, make_url


def check_definitions(admin: URL) -> None:
    with closing(
        psycopg2.connect(
            host=admin.host,
            port=admin.port,
            dbname=admin.database,
            user=admin.username,
            password=admin.password,
        )
    ) as connection:
        connection.set_session(readonly=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT uuid, sql FROM tables")
            saved = {
                str(key).replace("-", ""): query for key, query in cursor.fetchall()
            }
            cursor.execute("SELECT uuid, params FROM slices")
            charts = {
                str(key).replace("-", ""): json.loads(params)
                for key, params in cursor.fetchall()
            }
    datasets = list(Path(__file__).with_name("dashboards").glob("datasets/**/*.yaml"))
    assert datasets, "No provisioned dataset definitions found"
    for path in datasets:
        config = yaml.safe_load(path.read_text())
        assert saved.get(config["uuid"].replace("-", "")) == config["sql"], path.name
    for path in Path(__file__).with_name("dashboards").glob("charts/*.yaml"):
        config = yaml.safe_load(path.read_text())
        params = charts[config["uuid"].replace("-", "")]
        for field in ("groupby", "query_mode"):
            if field in config["params"]:
                assert params.get(field) == config["params"][field], path.name
    print("Provisioned Superset dataset SQL and chart fields match their definitions.")


def main() -> None:
    admin = make_url(os.environ["DATABASE_URL"])
    check_definitions(admin)
    for database, views in VIEWS.items():
        roles = [ROLE, "trino_ro"] if database == "litellm" else [ROLE]
        for role in roles:
            with closing(
                psycopg2.connect(
                    host=admin.host,
                    port=admin.port,
                    dbname=database,
                    user=role,
                    password=os.environ[
                        "POSTGRES_SUPERSET_PASSWORD"
                        if role == ROLE
                        else "POSTGRES_TRINO_PASSWORD"
                    ],
                )
            ) as connection:
                connection.set_session(readonly=False)
                with connection.cursor() as cursor:
                    for name in views:
                        cursor.execute(
                            sql.SQL("SELECT * FROM analytics.{} LIMIT 1").format(
                                sql.Identifier(name)
                            )
                        )
                        cursor.fetchall()
                    table = (
                        "users" if database == "mem0" else next(iter(views.values()))[0]
                    )
                    for query in [
                        sql.SQL("SELECT * FROM public.{} LIMIT 0").format(
                            sql.Identifier(table)
                        ),
                        sql.SQL(
                            "CREATE TABLE analytics.check_write_denied (id integer)"
                        ),
                    ]:
                        try:
                            cursor.execute(query)
                        except psycopg2.errors.InsufficientPrivilege:
                            connection.rollback()
                        else:
                            connection.rollback()
                            raise AssertionError(
                                f"Unexpected analytics privilege on {database}"
                            )
    print(
        "All PostgreSQL analytics views are readable; source tables and writes are denied."
    )


if __name__ == "__main__":
    main()
