FROM python:3.13.16-slim-trixie AS upstream
COPY fetch_source.py /fetch.py
RUN python /fetch.py /upstream

FROM app
USER root
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --group memory
RUN mkdir -p /var/lib/knowledge-memory && chown app /var/lib/knowledge-memory
COPY --from=upstream /upstream/server/*.py /opt/mem0server/
COPY --from=upstream /upstream/server/alembic /opt/mem0server/alembic
COPY --from=upstream /upstream/server/routers /opt/mem0server/routers
COPY --from=upstream /upstream/server/scripts /opt/mem0server/scripts
COPY --from=upstream /upstream/server/alembic.ini /opt/mem0server/alembic.ini
COPY --from=upstream /upstream/LICENSE /opt/mem0server/LICENSE
COPY server.py server_state.py initialize.py /opt/mem0server/
RUN --mount=type=bind,source=patch_server.py,target=/tmp/patch_server.py python /tmp/patch_server.py
WORKDIR /opt/mem0server
ENV PYTHONPATH=/opt/mem0server
USER app
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers"]
