-- Checks a freshly initialized volume: each tool database belongs to its own role, admits no other
-- role by default, and Trino's reader neither inherits privileges nor writes.
\set ON_ERROR_STOP 1
DO $$
DECLARE
  tools text[] := ARRAY['litellm', 'mlflow', 'mem0', 'superset'];
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_roles
    WHERE rolname <> current_user AND rolname NOT LIKE 'pg\_%'
      AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
  ) THEN
    RAISE EXCEPTION 'Only the administrator may manage roles and databases';
  END IF;
  IF (SELECT count(*) FROM pg_database WHERE datname = ANY(tools) AND pg_get_userbyid(datdba) = datname)
      <> cardinality(tools) THEN
    RAISE EXCEPTION 'Each tool database belongs to the role of the same name';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_database
    WHERE datname = ANY(tools) AND has_database_privilege('public', oid, 'CONNECT, TEMPORARY')
  ) THEN
    RAISE EXCEPTION 'A tool database admits every role';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_roles
    WHERE rolname = 'trino_ro' AND rolcanlogin AND NOT rolinherit
      AND 'default_transaction_read_only=on' = ANY(rolconfig)
  ) THEN
    RAISE EXCEPTION 'Trino reads through a read-only role that inherits nothing';
  END IF;
  RAISE NOTICE 'Tool databases belong to their roles and admit no other role by default.';
END
$$;
