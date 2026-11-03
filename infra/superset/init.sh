#!/bin/sh
# Prepares the metadata database, the admin account, the Trino connections and the dashboards.
set -eu

superset db upgrade
superset fab create-admin --username admin --password "$SUPERSET_ADMIN_PASSWORD" \
  --email "$ADMIN_EMAIL" --firstname Admin --lastname User || true
superset init

# The import reads a ZIP with one top-level folder, the layout Superset exports.
python -c "import shutil; shutil.make_archive('/tmp/dashboards', 'zip', '/app', 'dashboards')"
superset import-dashboards --path /tmp/dashboards.zip --username admin
