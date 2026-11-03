#!/bin/bash
# Creates one database per tool and a read-only user that Trino uses on the litellm database.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<-SQL
	CREATE DATABASE litellm;
	CREATE DATABASE mlflow;
	CREATE DATABASE superset;
	CREATE ROLE trino_ro LOGIN PASSWORD '${POSTGRES_TRINO_PASSWORD}';
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname litellm <<-SQL
	GRANT USAGE ON SCHEMA public TO trino_ro;
	ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO trino_ro;
SQL
