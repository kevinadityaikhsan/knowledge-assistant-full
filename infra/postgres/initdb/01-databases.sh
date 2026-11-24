#!/bin/bash
# Creates Trino's reader role and each tool's database, which only its owner and granted readers may open.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" \
	-v litellm="$POSTGRES_LITELLM_PASSWORD" \
	-v mlflow="$POSTGRES_MLFLOW_PASSWORD" \
	-v mem0="$POSTGRES_MEM0_PASSWORD" \
	-v superset="$POSTGRES_SUPERSET_PASSWORD" \
	-v trino="$POSTGRES_TRINO_PASSWORD" <<-'SQL'
	CREATE ROLE litellm LOGIN PASSWORD :'litellm';
	CREATE ROLE mlflow LOGIN PASSWORD :'mlflow';
	CREATE ROLE mem0 LOGIN PASSWORD :'mem0';
	CREATE ROLE superset LOGIN PASSWORD :'superset';
	CREATE ROLE trino_ro LOGIN NOINHERIT PASSWORD :'trino';
	ALTER ROLE trino_ro SET default_transaction_read_only = on;
	CREATE DATABASE litellm OWNER litellm;
	CREATE DATABASE mlflow OWNER mlflow;
	CREATE DATABASE mem0 OWNER mem0;
	CREATE DATABASE superset OWNER superset;
	REVOKE ALL ON DATABASE litellm, mlflow, mem0, superset FROM PUBLIC;
SQL
