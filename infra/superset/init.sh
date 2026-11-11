#!/bin/sh
# Prepares metadata, the admin account, analytics connections and dashboards.
set -eu

superset db upgrade
superset fab create-admin --username admin --password "$SUPERSET_ADMIN_PASSWORD" \
  --email "$ADMIN_EMAIL" --firstname Admin --lastname User || true
superset init
python /app/configure_postgres.py

# The import reads a ZIP with one top-level folder, the layout Superset exports.
python -c "import shutil; shutil.make_archive('/tmp/dashboards', 'zip', '/app', 'dashboards')"
superset import-dashboards --path /tmp/dashboards.zip --username admin
