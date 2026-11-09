FROM ghcr.io/mlflow/mlflow:v3.18.0

RUN pip install --no-cache-dir psycopg2-binary==2.9.13 boto3==1.43.110

RUN --mount=type=bind,source=online-scoring.patch,target=/tmp/online-scoring.patch \
    python -c "from importlib.metadata import version; assert version('mlflow') == '3.18.0'" \
    && apt-get update \
    && apt-get install -y --no-install-recommends patch \
    && patch --batch --fuzz=0 -p1 -d /usr/local/lib/python3.11/site-packages < /tmp/online-scoring.patch \
    && apt-get purge -y --auto-remove patch \
    && rm -rf /var/lib/apt/lists/*
