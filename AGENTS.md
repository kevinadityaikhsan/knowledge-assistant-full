# AGENTS.md

Knowledge Assistant: a Next.js web app, a FastAPI + LangGraph API with an indexing worker, an embedding service, and the services around them in Docker Compose. `docs/architecture.md` describes the system; `postman/knowledge-assistant.postman_collection.json` is the API contract.

## Layout
- `apps/api`: API and worker, one image with two commands. Python 3.13, uv.
- `apps/embedding`: embedding service. Python 3.13, uv; the lock file targets Linux only (CPU PyTorch), so run it in Docker.
- `apps/web`: Next.js 16. Read `apps/web/AGENTS.md` before changing it.
- `evaluation/`: sample corpus, golden set and MLflow evaluation runner; scripts declare their dependencies inline and run with `uv run`.
- `infra/`: configuration mounted into the compose services. A service reads its files when it starts, so restart it after a change; `mongodb/initdb` and `postgres/initdb` run only on an empty data volume.

## Commands

| Task | Command |
|---|---|
| Start the app services | `docker compose up -d` |
| Same, with API auto-reload | `docker compose -f compose.yaml -f compose.dev.yaml up -d` |
| Start the tools | `docker compose --profile observability --profile analytics up -d` |
| API lint | `cd apps/api && uv run ruff check && uv run ruff format --check` |
| API unit tests | `cd apps/api && uv run pytest` |
| End-to-end tests (stack running) | `cd apps/api && uv run pytest -m integration` |
| Embedding and evaluation lint | `uvx ruff@0.16.10 check apps/embedding evaluation && uvx ruff@0.16.10 format --check apps/embedding evaluation` |
| Evaluation (stack and observability running) | `uv run evaluation/run.py`; `--effort low\|medium\|high` fixes the answer effort |
| Web dev server | `cd apps/web && npm run dev` |
| Web lint and build | `cd apps/web && npm run lint && npm run build` |

## Conventions
- Python: type hints on all functions, absolute imports only, ruff with line length 100 and max complexity 10.
- Comments only where a line or block needs explaining: one sentence, stating what is.
- API: base path `/api/v1`; errors `{"error": {"code", "message", "details"}}`. An endpoint change updates the Postman collection in the same change.
- Model aliases live in `infra/litellm/config.yaml`; their prices live in `apps/api/src/knowledge_assistant/usage/pricing.py`, and both change together.
- Usage and cost fields are returned to their owner and to admins.
- Secrets live in `.env`, which stays out of version control; `.env.example` lists every variable.
- Docs describe the current state. `docs/architecture.md` changes together with the code.
