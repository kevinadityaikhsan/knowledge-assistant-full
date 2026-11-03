FROM apache/superset:6.1.0

USER root
COPY requirements.txt /tmp/requirements.txt
RUN uv pip install --python /app/.venv/bin/python --no-cache -r /tmp/requirements.txt
COPY superset_config.py /app/pythonpath/
USER superset
