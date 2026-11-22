#!/bin/sh
# Prepares metadata, the admin account, analytics connections and dashboards.
set -eu

superset db upgrade
# An existing admin is kept, with its password set to SUPERSET_ADMIN_PASSWORD for provisioning.
superset fab create-admin --username admin --password "$SUPERSET_ADMIN_PASSWORD" \
  --email "$ADMIN_EMAIL" --firstname Admin --lastname User
superset fab reset-password --username admin --password "$SUPERSET_ADMIN_PASSWORD"
superset init
python /app/configure_postgres.py

# Dashboard imports preserve existing datasets and charts, which are imported explicitly.
python - <<'PY'
import shutil
from zipfile import ZipFile

shutil.make_archive("/tmp/dashboards", "zip", "/app", "dashboards")
with ZipFile("/tmp/dashboards.zip") as source, ZipFile("/tmp/datasets.zip", "w") as target:
    for name in source.namelist():
        if name.startswith(("dashboards/databases/", "dashboards/datasets/")):
            target.writestr(name, source.read(name))
    target.writestr("dashboards/metadata.yaml", "version: 1.0.0\ntype: SqlaTable\n")
with ZipFile("/tmp/dashboards.zip") as source, ZipFile("/tmp/charts.zip", "w") as target:
    for name in source.namelist():
        if name.startswith(("dashboards/databases/", "dashboards/datasets/", "dashboards/charts/")):
            target.writestr(name, source.read(name))
    target.writestr("dashboards/metadata.yaml", "version: 1.0.0\ntype: Slice\n")
PY
superset import-datasources --path /tmp/datasets.zip --username admin
python /app/configure_charts.py
superset import-dashboards --path /tmp/dashboards.zip --username admin
