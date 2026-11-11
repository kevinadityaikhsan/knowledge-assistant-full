#!/bin/bash
# Creates tool databases and the Trino role; Superset provisions analytics view access.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<-SQL
	CREATE DATABASE litellm;
	CREATE DATABASE mlflow;
	CREATE DATABASE superset;
	CREATE ROLE trino_ro LOGIN PASSWORD '${POSTGRES_TRINO_PASSWORD}';
SQL
