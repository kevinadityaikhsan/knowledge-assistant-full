# AGENTS.md

Knowledge Assistant: a Next.js web app, a FastAPI + LangGraph API with an indexing worker, an embedding service, and the services around them in Docker Compose. `docs/architecture.md` describes the system; `docs/technical-documentation/main.html` is the engineering guide to its execution paths, assembled from its chapter files, diagrams and styles with `python docs/technical-documentation/build.py`; `postman/knowledge-assistant.postman_collection.json` is the API contract.

## Layout
- `apps/api`: API and worker, one image with two commands. Python 3.13, uv.
- `apps/embedding`: embedding service. Python 3.13, uv; the lock file targets Linux only (CPU PyTorch), so run it in Docker.
- `apps/web`: Next.js 16. Read `apps/web/AGENTS.md` before changing it.
- `evaluation/`: public document corpus, golden set and MLflow evaluation runner; scripts declare their dependencies inline and run with `uv run`.
- `infra/`: service images, configuration, bootstrap scripts and dashboards. Rebuild images when their source changes and restart services when mounted configuration changes; `mongodb/initdb` and `postgres/initdb` run only on an empty data volume.

## Commands

| Task | Command |
|---|---|
| Settings | `python scripts/configure_env.py` fills `.env` with generated passwords and keys |
| Start the app services | `docker compose up -d` (web app at http://localhost:3000) |
| Same, with API auto-reload | `docker compose -f compose.yaml -f compose.dev.yaml up -d` |
| Start the tools | `docker compose --profile observability --profile analytics up -d` |
| API lint | `cd apps/api && uv run ruff check && uv run ruff format --check` |
| API unit tests | `cd apps/api && uv run pytest` |
| End-to-end tests (stack running) | `cd apps/api && uv run pytest -m integration` |
| Python lint, every directory | `uvx ruff@0.16.10 check . && uvx ruff@0.16.10 format --check .` |
| Corpus, settings, comment and guide checks | `uv run evaluation/check_documents.py && python scripts/test_configure_env.py && uv run scripts/check_comments.py && uv run scripts/test_check_comments.py && python docs/technical-documentation/test_build.py && python docs/technical-documentation/build.py --check` |
| Offline evaluation checks | `uv run evaluation/test_client.py && uv run evaluation/test_run.py && uv run evaluation/test_kg.py` |
| Evaluation (stack and observability running) | `uv run evaluation/run.py`; `--effort low\|medium\|high` fixes the answer effort |
| Web dev server | `docker compose stop nginx web`, then `cd apps/web && npm run dev` |
| Web lint, types, production build and browser tests | `cd apps/web && npm run lint && npx next typegen && npx tsc --noEmit && npm test` |

## Principles
- **Root causes:** Fix a defect where its cause lives, together with every path that shares that cause, not where the symptom appeared. Each fix comes with a test that fails without it.
- **Robust by construction:** Prefer designs whose correctness doesn't depend on timing, on repeated attempts, or on matching text to recover an identity. The server states identities and the client never infers them. A shared rule has one definition. Work that must finish runs where cancellation can't cut it short. Computation runs in code, not in a model's reasoning.
- **Evidence first:** Check a finding from a review, report or audit against the code, a reproduction or the running stack before changing anything, and choose the fix the evidence supports, whatever the finding proposed.
- **Fresh start:** The repository reads as if it were built fresh: no migration, upgrade or compatibility code for earlier development states. A one-off change to existing data is done by hand and described as an operation.

## Conventions
- **IT IS WHAT IT IS:** Code, comments and documentation describe current behavior, configuration and constraints as a fresh implementation. Keep conversation context, development history, before/after comparisons and justifications for development changes out of repository content. Explain current invariants and operational limits where needed. Before completing each task, review every added or edited line against this rule. Feature plans belong in `docs/future-work.md`.
- Python: type hints on all functions, absolute imports only, ruff with line length 100 and max complexity 10, from the root `ruff.toml`.
- Comments and docstrings only where the code can't say it, such as a reason, an invariant or an outside system's quirk: one sentence on one line, stating what is, without semicolons. A deliberate shortcut is a `shortcut:` comment whose sentence names its limit and what to change. `uv run scripts/check_comments.py` checks every tracked code, script, SQL and configuration file.
- Tests cover changed logic and its failure boundaries. Tests and checks that call live models spend credits and run only when asked for.
- API: base path `/api/v1`; errors `{"error": {"code", "message", "details"}}`. An endpoint change updates the Postman collection in the same change.
- Model aliases live in `infra/litellm/config.yaml`, Jev's `decide` and `merge` included; their prices live in `apps/api/src/knowledge_assistant/usage/pricing.py`, and both change together. A model missing from the price list inside the pinned LiteLLM image carries its price in the config too.
- Usage and cost fields are returned to their owner and to admins.
- Secrets live in `.env`, which stays out of version control; `.env.example` lists every variable.
- Docs describe the current state. `docs/architecture.md`, and the engineering guide's chapters when an execution path changes, change together with the code; rebuild `main.html` after editing a chapter.

## Prompt quality
- Review every prompt change against [the prompt quality standard](docs/prompt-quality.md) before completion, including schema descriptions, decision criteria, tool descriptions and imported guidance.
- Inspect the complete assembled request and its consuming code. Keep instructions separate from untrusted task data and describe only capabilities the runtime exposes.
- Verify representative success, missing-evidence, ambiguity and adversarial cases through the normal entry points. Use offline checks for request construction and authorized live evaluations for model behavior. Report the boundary of each result.
- Re-review after fixes for conflicting instructions, duplicated rules, task-specific examples that bias unrelated tasks and conversation-history leakage. Record pending behavioral evaluations in `docs/future-work.md`.
