"""Check analytics reads and database permission boundaries against the running tools."""

import os
from contextlib import closing

import psycopg2
from configure_postgres import ROLE, VIEWS
from psycopg2 import sql
from sqlalchemy.engine import make_url


def main() -> None:
    admin = make_url(os.environ["DATABASE_URL"])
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
