"""Check analytics reads and database permission boundaries against the running tools."""

import json
import os
from contextlib import closing
from pathlib import Path

import psycopg2
import psycopg2.extensions
import yaml
from psycopg2 import sql
from sqlalchemy.engine import URL, make_url

from configure_postgres import READERS, ROLE, TRINO_ROLE, VIEWS

# Each tool database belongs to the role of the same name.
DATABASES = ("litellm", "mlflow", "mem0", "superset")
PASSWORDS = {
    ROLE: "POSTGRES_SUPERSET_READER_PASSWORD",
    TRINO_ROLE: "POSTGRES_TRINO_PASSWORD",
}


def connect(url: URL, database: str, role: str | None = None) -> psycopg2.extensions.connection:
    return psycopg2.connect(
        host=url.host,
        port=url.port,
        dbname=database,
        user=role or url.username,
        password=os.environ[PASSWORDS[role]] if role else url.password,
    )


def check_definitions(metadata: URL) -> None:
    with closing(connect(metadata, metadata.database)) as connection:
        connection.set_session(readonly=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT uuid, sql FROM tables")
            saved = {str(key).replace("-", ""): query for key, query in cursor.fetchall()}
            cursor.execute("SELECT uuid, params FROM slices")
            charts = {
                str(key).replace("-", ""): json.loads(params) for key, params in cursor.fetchall()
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


def check_roles(admin: URL) -> None:
    with (
        closing(connect(admin, admin.database)) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "SELECT rolname FROM pg_roles WHERE rolsuper OR rolcreaterole OR rolcreatedb "
            "OR rolreplication OR rolbypassrls"
        )
        assert [row[0] for row in cursor.fetchall()] == [admin.username], "Privileged roles"
        cursor.execute(
            "SELECT datname, pg_get_userbyid(datdba), "
            "has_database_privilege('public', oid, 'CONNECT') "
            "FROM pg_database WHERE datname = ANY(%s)",
            (list(DATABASES),),
        )
        owners = {name: (owner, public) for name, owner, public in cursor.fetchall()}
    assert owners == {name: (name, False) for name in DATABASES}, owners
    print("Each tool database belongs to its own role and admits no other role by default.")


def check_reads(connection: psycopg2.extensions.connection, database: str) -> None:
    views = VIEWS[database]
    with connection.cursor() as cursor:
        for name in views:
            cursor.execute(
                sql.SQL("SELECT * FROM analytics.{} LIMIT 1").format(sql.Identifier(name))
            )
            cursor.fetchall()
        if database == "mem0":
            # Request paths show no account, memory or entity identifier.
            cursor.execute(
                "SELECT count(*) FROM analytics.requests "
                "WHERE path ~* '[0-9a-f]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'"
            )
            assert cursor.fetchone()[0] == 0, "A Mem0 request path shows an identifier"
        table = "users" if database == "mem0" else next(iter(views.values()))[0]
        for query in [
            sql.SQL("SELECT * FROM public.{} LIMIT 0").format(sql.Identifier(table)),
            sql.SQL("CREATE TABLE analytics.check_write_denied (id integer)"),
            sql.SQL("CREATE TEMP TABLE check_temp_denied (id integer)"),
        ]:
            try:
                cursor.execute(query)
            except psycopg2.errors.InsufficientPrivilege:
                connection.rollback()
            else:
                connection.rollback()
                raise AssertionError(f"Unexpected analytics privilege on {database}")


def check_readers(admin: URL) -> None:
    for role in PASSWORDS:
        for database in DATABASES:
            if role not in READERS.get(database, ()):
                try:
                    connect(admin, database, role).close()
                except psycopg2.OperationalError as error:
                    assert "permission denied" in str(error), error
                else:
                    raise AssertionError(f"{role} may connect to {database}")
                continue
            with closing(connect(admin, database, role)) as connection:
                # Writable sessions show that privileges, not the read-only default, deny writes.
                connection.set_session(readonly=False)
                check_reads(connection, database)
    print(
        "Analytics readers read their views alone; source tables, writes, temporary tables "
        "and other databases are denied."
    )


def main() -> None:
    check_definitions(make_url(os.environ["DATABASE_URL"]))
    admin = make_url(os.environ["POSTGRES_ADMIN_URL"])
    check_roles(admin)
    check_readers(admin)


if __name__ == "__main__":
    main()
