# Repository Structure Audit and Refactoring Blueprint

## 1. Purpose, Scope, and Refactoring Contract

This document provides a structural audit of the Knowledge Assistant repository and the target architecture specification for refactoring it. It is written as an executable engineering blueprint for an autonomous refactoring agent and for human maintainers.

### Objectives

1. Enforce strict layer boundaries and acyclic dependencies across backend Python packages and frontend TypeScript modules.
2. Eliminate import-time global side effects and establish an explicit composition root for dependency injection and lifecycle cleanup.
3. Separate deployable service runtimes (`api`, `worker`, `mem0`, `mem0-ui`, `ui-mcp`, `embedding`, `web`) cleanly from third-party infrastructure configuration (`infra/`).
4. Split god modules, oversized React page components, and mixed-concern files into small, single-responsibility files optimized for bounded-context auditing by humans and AI agents.
5. Make architectural boundaries mechanically verifiable in CI (`ruff`, AST/import boundary tests, ESLint `no-restricted-imports`, and automated contract checks).

### Behavioral Invariant

- Every structural refactoring phase must preserve runtime HTTP `/api/v1/*` routes, request/response JSON shapes, error envelopes (`{"error": {"code", "message", "details"}}`), Server-Sent Events (SSE) and AG-UI event schemas, Mem0 `/internal/users/{user_id}/*` endpoints, MongoDB/Neo4j/Qdrant/PostgreSQL schemas, and UI behavior.
- Functional, security, and race-condition defects live separately in `AUDIT.md`. Do not mix behavioral bug fixes into structural relocation commits; keep file moves and module splits behavior-preserving unless a phase explicitly specifies a schema/contract addition.

---

## 2. Quantitative Repository Baseline

### 2.1 Git-Tracked Repository Footprint

| Area | Tracked Files | Raw Lines | Contents |
|---|---:|---:|---|
| `(root)` | 8 | 862 | `compose.yaml` (526), `README.md` (157), `.env.example` (79), `AGENTS.md` (39), `.gitignore` (30), `compose.dev.yaml` (28), `.gitattributes` (2), `.python-version` (1) |
| `.github` | 1 | 108 | `.github/workflows/ci.yml` |
| `apps` | 291 | 52,433 | `apps/api`, `apps/embedding`, `apps/web` (plus lockfiles) |
| `docs` | 23 | 2,158 | `architecture.md`, `future-work.md`, `technical-documentation/` (`sections/`, `diagrams/`, `styles/`, `build.py`, `main.html`) |
| `evaluation` | 23 | 12,566 | Public corpus files (PDF/DOCX/XLSX), JSON/JSONL golden datasets, runners, offline checks/tests |
| `infra` | 78 | 7,828 | Configs/dashboards AND custom Python/Node/Next.js application services (`mem0`, `open-intelligent-ui`, `mlflow`, `superset`, `nginx`, `litellm`, `mongodb`, `postgres`, `prometheus`, `grafana`, `trino`) |
| `postman` | 3 | 9,110 | `knowledge-assistant.postman_collection.json` (9,024), 2 Postman environment JSONs |
| `scripts` | 2 | 104 | `configure_env.py` (65), `test_configure_env.py` (39) |
| **Total** | **429** | **85,169** | Across 8 top-level areas |

Untracked/local workspace entries observed at root: `.work/` (603 direct subdirectories/entries, including `.work/fullstack-e2e/` with Windows symlinks such as `models--Qdrant--bm25/.../arabic.txt` that raise `WinError 1920` on recursive filesystem scans), `.context/`, `.pytest_cache/`, `.ruff_cache/`, `.env`, `debug.log`, `policy.yaml`, `test-results/`, `AUDIT.md`, `STRUCTURE.md`.

### 2.2 Per-Service Source Breakdown

- **Backend (`apps/api`)**:
  - `src/knowledge_assistant/`: **101** `.py` files, **11,496** LOC across 14 subpackages + 7 root modules (`__init__.py`, `health.py`, `main.py`, `metrics.py`, `settings.py`, `tracing.py`, `worker.py`).
  - `tests/`: **48** `.py` files, **6,411** LOC (`conftest.py`, `integration/test_flow.py`, and 46 flat unit test files).
  - `checks/`: **1** `.py` file (`checks/document_state.py`, **354** LOC).
- **Frontend (`apps/web/src`)**:
  - **101** source files total: `app/` (**17** files), `components/` (**74** files: 11 flat root components, 4 `admin/`, 16 `chat/`, 12 `documents/`, 13 `graph/`, 18 `ui/` primitives), `lib/` (**10** files).
  - `tests/`: **20** files (`*.spec.ts`, fixtures, `native-runtime-api.mjs`).
  - `scripts/`: **2** files (`evaluate-visualizations.mjs` 150 LOC, `visualization-assets.mjs` 15 LOC).
- **Embedding (`apps/embedding`)**:
  - **6** tracked files: `main.py` (131 LOC), `checks/encoder.py` (80 LOC), `pyproject.toml` (38), `Dockerfile` (23), `.dockerignore` (3), `uv.lock` (1,125).

### 2.3 Top Backend Hotspots (`apps/api/src/knowledge_assistant`)

| LOC | Top-Level Defs (Func/Class) | Internal `knowledge_assistant` Deps | Module |
|---:|---:|---:|---|
| 519 | 17 / 5 | 16 | `chatrooms/router.py` |
| 481 | 18 / 2 | 1 | `documents/spreadsheets.py` |
| 480 | 10 / 1 | 17 | `chat/stream.py` |
| 445 | 18 / 3 | 14 | `documents/router.py` |
| 430 | 12 / 5 | 5 | `chat/tables.py` |
| 361 | 3 / 2 | 4 | `chat/analysis.py` |
| 354 | 15 / 1 | 13 | `chat/graph.py` |
| 337 | 9 / 0 | 12 | `spaces/router.py` |
| 325 | 12 / 0 | 5 | `indexing/graph_store.py` |
| 316 | 1 / 1 | 7 | `personal_memory/runtime.py` |
| 305 | 11 / 3 | 3 | `indexing/extract.py` |
| 268 | 10 / 0 | 12 | `worker.py` |
| 250 | 18 / 0 | 6 | `documents/service.py` |
| 248 | 7 / 0 | 18 | `indexing/pipeline.py` |
| 236 | 8 / 2 | 7 | `indexing/conflicts.py` |
| 211 | 3 / 2 | 4 | `chat/evidence.py` |
| 202 | 12 / 0 | 7 | `indexing/resolve.py` |
| 200 | 8 / 3 | 15 | `users/router.py` |
| 199 | 10 / 0 | 8 | `insights/router.py` |

### 2.4 Top Frontend Hotspots (`apps/web/src`)

| LOC | Internal `@/` Imports | Direct `@/lib/api` Calls | Module |
|---:|---:|---:|---|
| 572 | 7 | 0 | `components/graph/knowledge-graph.tsx` |
| 458 | 18 | 3 | `components/graph/graph-page.tsx` |
| 408 | 16 | 2 | `components/chat/chatroom-view.tsx` |
| 350 | 0 | 0 | `lib/types.ts` |
| 348 | 18 | 5 | `components/documents/document-dialog.tsx` |
| 306 | 16 | 3 | `components/admin/users-page.tsx` |
| 293 | 21 | 11 | `components/chat/chat-page.tsx` |
| 281 | 17 | 3 | `components/documents/document-page.tsx` |
| 277 | 15 | 4 | `components/admin/insights-page.tsx` |
| 267 | 11 | 2 | `components/chat/message-item.tsx` |
| 258 | 13 | 3 | `components/documents/upload-dialog.tsx` |
| 235 | 13 | 0 | `components/documents/documents-page.tsx` |
| 225 | 7 | 1 | `components/graph/rule-tables.tsx` |
| 211 | 12 | 2 | `components/documents/document-row.tsx` |
| 205 | 11 | 0 | `components/app-shell.tsx` |
| 202 | 12 | 1 | `components/graph/entity-panel.tsx` |

---

## 3. Critical Structural Audit (10 Verified Architectural Flaws)

### Flaw 1: Entangled Backend Package Graph (9 Direct Bidirectional Cycles + Multi-Hop Cycles)

AST analysis of `apps/api/src/knowledge_assistant` reveals a dense cyclic dependency mesh instead of a layered DAG:

**Package Fan-In / Fan-Out Profile:**
- `clients` (fan-in 14, fan-out 5) and `shared` (fan-in 14, fan-out 2) act as catch-all hubs that reach back into higher-level packages.
- `chat` (fan-out 10), `chatrooms` (fan-out 9), `documents` (fan-out 7), `indexing` (fan-out 7), `users` (fan-out 7), `spaces` (fan-out 6), `personal_memory` (fan-out 6).

**All 9 Direct Bidirectional Package Cycles (with verified file edges):**

1. `auth <-> users`:
   - `auth/router.py -> users.views`
   - `users/{groups,router,service}.py -> auth.{deps,passwords,sessions,tokens}`
2. `chat <-> chatrooms`:
   - `chat/stream.py -> chatrooms`, `chatrooms.service`, `chatrooms.views`
   - `chatrooms/router.py -> chat.{agui,stream}`; `chatrooms/service.py -> chat.memory`
3. `chatrooms <-> spaces`:
   - `chatrooms/router.py -> spaces.catalog`
   - `spaces/router.py -> chatrooms.service` (`chat_language`)
4. `chatrooms <-> visualizations`:
   - `chatrooms/router.py -> visualizations`, `visualizations.service`
   - `visualizations/service.py -> chatrooms.{service,views}`
5. `clients <-> shared`:
   - `clients/mongo.py -> shared.time`
   - `shared/rate_limit.py -> clients.redis`
6. `clients <-> usage`:
   - `clients/decisions.py -> usage.{pricing,tracker}`
   - `usage/totals.py -> clients.mongo`; `usage/tracker.py -> clients.llm`
7. `documents <-> indexing`:
   - `documents/service.py -> indexing.graph_store`
   - `indexing/pipeline.py -> documents`, `documents.service`; `indexing/rebuild.py -> documents.service`
8. `indexing <-> spaces`:
   - `indexing/conflicts.py -> spaces.catalog`
   - `spaces/evidence.py -> indexing.graph_store`; `spaces/facts.py -> indexing.extract`
9. `retrieval <-> spaces`:
   - `retrieval/catalog.py -> spaces.catalog`
   - `spaces/{facts,router}.py -> retrieval.search`

**Representative Multi-Hop Package Cycles (3-4 hops):**
- `auth -> users -> chatrooms -> auth`
- `auth -> users -> documents -> spaces -> auth`
- `chat -> documents -> spaces -> chatrooms -> chat`
- `chat -> retrieval -> spaces -> chatrooms -> chat`
- `clients -> usage -> shared -> clients`
- `documents -> spaces -> indexing -> documents`

**Impact:** Changes in low-level infrastructure or catalogs cascade unpredictably across unrelated features; isolated unit importing is impossible without hydrating the dependency graph.

### Flaw 2: Absent Persistence & Application Layers — HTTP Routers Execute Raw DB/Cypher Queries

Every major HTTP router directly imports raw database clients and embeds BSON queries, Mongo aggregations, Cypher strings, and S3 operations inline alongside FastAPI route handlers and Pydantic models:

- **Direct `clients.mongo` imports span 38 files** across almost every package, including **all 7 domain routers**:
  - `auth/router.py`
  - `chatrooms/router.py` (519 LOC, mixes 5 Pydantic schemas, cursor pagination queries, `_scope()` validation, Redis locks, and SSE dispatch)
  - `documents/router.py` (445 LOC, mixes Pydantic schemas, multipart streaming/conversion, Mongo updates, S3 puts, and pagination)
  - `insights/router.py` (199 LOC, has **zero** service or repository file — queries `conflicts`, `documents`, and `messages` directly inside route functions)
  - `spaces/router.py` (337 LOC, has **zero** `service.py` — embeds **14 module-level Cypher queries** plus raw MongoDB aggregation pipelines, and directly imports `clients.embedding.embed_query` and `clients.neo4j.rows`)
  - `users/router.py` (200 LOC, queries `chatrooms`, `groups`, `users`, `usage`, `documents`, `chatrooms.service.chat_language`, and `auth.sessions`)
  - `visualizations/router.py` (109 LOC, executes cursor pagination and atomic compare-and-set updates directly on `messages`)
- `clients.neo4j` is imported in 12 files (`health.py`, `indexing/*`, `retrieval/search.py`, `spaces/{evidence,facts,questions,router}.py`).
- `clients.llm` is imported directly in 20 files across `chat/`, `indexing/`, `retrieval/`, `personal_memory/`, `clients/decisions.py`, `usage/tracker.py`, and `health.py`.

### Flaw 3: Import-Time Global Singletons and Missing Composition Root

External connections and settings initialize eagerly at module import time:

- `settings.py:65`: `settings = Settings()` executes on first import anywhere in the tree.
- `clients/mongo.py:8-18`: constructs `AsyncMongoClient(settings.mongodb_uri)` and binds 8 collection globals at module import.
- `clients/neo4j.py:7`: constructs `AsyncGraphDatabase.driver(...)` at module import.
- `clients/redis.py:7`: constructs `Redis.from_url(...)` at module import.
- `clients/storage.py:16`: constructs `boto3.client("s3", ...)` at module import.
- `main.py:84`: executes `app = create_app()` at import time; neither `storage.s3` nor `clients.llm` / `clients.decisions` HTTP clients are systematically lifecycle-managed by one container.
- `chat/stream.py:65`: maintains module-global `_background: set[asyncio.Task] = set()` outside `app` lifespan management.
- `personal_memory/service.py:31` AND `personal_memory/runtime.py:28`: both define a class named `PersonalMemory`, and each package module instantiates an identically named module singleton `personal_memory = PersonalMemory()` — one is an HTTP client (`apps/api` side) and the other is an in-process Qdrant/SQLite executor (`mem0` side).

**Measured Testing Penalty:**
- `apps/api/tests/conftest.py` and `apps/api/checks/document_state.py:19-20` must mutate `os.environ` *before* importing `knowledge_assistant` so module-level `Settings()` and clients do not fail or hit live databases.
- **34 of 48** test files rely on **277 `monkeypatch.setattr` calls** to intercept module globals (`router` 57x, `service` 19x, `embedding` 18x, `stream` 17x, `llm` 15x, `"knowledge_assistant.clients.decisions._http_client"` 13x, `conflicts` 12x, `storage` 9x, etc.).

### Flaw 4: Collapsed Service Boundaries (`apps/api` Bundles 3 Runtimes and Leaks into `infra/`)

1. **`apps/api` bundles three distinct runtime topologies in one package (`apps/api/pyproject.toml`):**
   - HTTP API (`knowledge_assistant.main:app`)
   - Background indexing worker (`knowledge_assistant.worker`)
   - Mem0 memory server internals (`personal_memory/{engine.py,runtime.py,internal.py}` plus `[dependency-groups] memory` containing `mem0ai`, `fastembed`, `qdrant-client`, `sqlalchemy`, `alembic`, `passlib`, `bcrypt`, `python-jose`, `slowapi`, enabled by default via `default-groups = ["dev", "memory"]`).
2. **Monolithic `Settings` class (`settings.py`):** Mixes API web settings (`jwt_secret`, `cookie_secure`, `first_admin_email`), worker settings, AND Mem0 service secrets (`mem0_admin_password`, `qdrant_api_key`, `memory_directory`) — documented inline with `# Used by the api only; the worker leaves them empty`.
3. **Hard container coupling from `infra/mem0` into `apps/api`:**
   - `compose.yaml:180-183`: `mem0` builds via `additional_contexts: app: service:api`, and `infra/mem0/Dockerfile:5` starts `FROM app`.
   - `compose.dev.yaml:26-28`: bind-mounts `./apps/api/src:/app/src:ro` into `mem0` alongside `api` and `worker`.
   - Four files in `infra/mem0/` import `knowledge_assistant.*` directly:
     - `infra/mem0/server.py` (imports `tracing`, `clients.mongo`, `personal_memory.{internal,router.MemoryBody,runtime}`, `settings`, `shared.errors`)
     - `infra/mem0/server_state.py` (imports `personal_memory.{engine,runtime}`, `settings`)
     - `infra/mem0/initialize.py` (imports `settings`)
     - `infra/mem0/check_memory.py` (imports `personal_memory.{engine,runtime}`, `shared.errors`)
4. **First-party application services placed inside `infra/` instead of `apps/`:**
   - `infra/mem0/server.py` + `infra/mem0/dashboard/` (a full Next.js app with its own `next.config.mjs`, middleware, API route, and tests)
   - `infra/open-intelligent-ui/` (a TypeScript/Hono MCP HTTP server with `package.json`, `package-lock.json`, `tsconfig.json`, and `src/index.ts`)
5. **Brittle source string patching at Docker build time:** `infra/mem0/patch_server.py` and `infra/mem0/patch_dashboard.py` rewrite upstream `main.py`, `routers/entities.py`, `src/utils/api.ts`, and TSX pages using `.index()` / `.replace()` string surgery.

### Flaw 5: Oversized God Modules & Misplaced Subdomains

- **Domain logic trapped inside wrong packages:**
  - `documents/spreadsheets.py` (481 LOC) is a pure CSV/XLS/XLSX cell/format parser with zero database dependencies, yet lives inside `documents/` and is imported by `chat/tables.py` and `indexing/pipeline.py`.
  - `chatrooms/service.py` defines `chat_language()` which is imported by both `spaces/router.py` and `users/router.py`, creating cross-domain tangles.
  - `spaces/` mixes space catalog CRUD (`catalog.py`), graph neighborhood Cypher (`router.py`), fact formatting (`facts.py`), evidence visibility (`evidence.py`), and starter-question generation/normalization (`questions.py`, also imported by `insights/router.py` and `chat/stream.py`).
- **Infrastructure leaked into `shared/`:**
  - `shared/` is not pure cross-cutting utilities: `shared/catalog.py` (81 LOC) couples directly to `pymongo.AsyncCollection` CRUD, and `shared/rate_limit.py` (24 LOC) couples directly to `clients.redis` and `metrics.RATE_LIMITED`.
- **Flat package root:** `knowledge_assistant/` places `health.py`, `main.py`, `metrics.py`, `settings.py`, `tracing.py`, and `worker.py` (268 LOC combining claim/heartbeat queries, reconciliation maintenance, and retry state machine) directly at the package root rather than separating `core/`, `infra/`, and `entrypoints/`.
- **Oversized orchestration modules:** `chat/stream.py` (480 LOC, 17 deps) interleaves Redis locking, message persistence, LangGraph execution, title task management, citation construction, visualization saving, background memory job queueing, and SSE formatting in one file. `chat/tables.py` (430 LOC), `chat/analysis.py` (361 LOC), `chat/graph.py` (354 LOC), `indexing/graph_store.py` (325 LOC), and `indexing/extract.py` (305 LOC) similarly pack multiple distinct responsibilities.

### Flaw 6: Frontend (`apps/web`) Missing Data Layer, Scattered Query Keys, Cross-Feature Cycles, and God Components

1. **No API/Query service layer — 31 UI/page files import `@/lib/api` directly:** Components (`chat-page.tsx` with ~11 API calls, `document-dialog.tsx` 5, `saved-memories-page.tsx` 5, `insights-page.tsx` 4, `users-page.tsx` 3, `graph-page.tsx` 3, `document-page.tsx` 3, `upload-dialog.tsx` 3, `chatroom-view.tsx` 2, etc.) construct endpoint URLs and HTTP method calls inline inside components.
2. **51 inline TanStack Query `queryKey` arrays scattered across 25+ files:** Keys like `["chatroom", selectedId]`, `["document", doc.id]` / `["document", id]`, `["facts", spaceId, kind, documentId]`, `["graph", spaceId, focus, depth, documentId]`, `["me"]`, `["personal-memories"]`, `["users"]` are duplicated as raw string arrays across `components/admin/`, `components/chat/`, `components/documents/`, `components/graph/`, `components/app-shell.tsx`, `app/change-password/page.tsx`, `lib/auth.tsx`, and `lib/catalogs.ts`. Missing one key variant during invalidation silently leaves stale UI caches.
3. **Monolithic `lib/types.ts` (350 LOC):** Combines API contracts across auth, users, spaces, chatrooms, messages, documents, indexing stages, knowledge graph, paths, facts, insights, and personal memory in one file.
4. **Cross-feature coupling & cyclic feature dependencies:**
   - `components/documents` <-> `components/graph`: `document-page.tsx` imports `@/components/graph/{chips,relations}`, while `graph-page.tsx` imports `@/components/documents/views` (`documentsPath`) and `chips.tsx` imports `@/components/document-viewer`.
   - `components/admin/insights-page.tsx` reaches into both `@/components/chat/answer` and `@/components/graph/{chips,relations}`.
   - `components/chat` imports directly from `@/components/documents/original-file`, `@/components/documents/views`, `@/components/graph/{chips,entity-search,type-dot}`, and `@/components/document-viewer`.
5. **Inconsistent component organization & mixed file types:**
   - Page-level components (`account-page.tsx` 81 LOC, `saved-memories-page.tsx` 128 LOC) and complex modal widgets (`document-viewer.tsx` 127 LOC) sit flat at `components/` root alongside tiny UI atoms (`brand.tsx` 21, `tag.tsx` 10, `query-error.tsx` 14, `catalog-name.tsx` 15, `confirm-dialog.tsx` 51).
   - Pure logic/domain `.ts` modules live inside JSX component folders: `components/chat/message-history.ts` (131 LOC, fetches API), `components/documents/views.ts` (86 LOC), `components/graph/{colors,icons,layouts,relations}.ts`.
6. **Inconsistent App Router (`src/app/`) conventions:** Protected pages under `app/(app)/**/page.tsx` are clean 5-7 LOC thin wrappers, whereas `app/login/page.tsx` (67 LOC) and `app/change-password/page.tsx` (105 LOC, importing `post` from `@/lib/api` and invalidating `["me"]`) contain full form state and mutations directly in `src/app/`.
7. **Duplicate responsive hook:** `components/graph/graph-page.tsx:54-64` reimplements `useCompact()` via `useSyncExternalStore(window.matchMedia(...))` instead of reusing `lib/use-media-query.ts` (14 LOC).
8. **Module-level mutable global state:** `components/chat/chatroom-view.tsx:29` exports `firstQuestions = new Map<string, { question: string; visualize: boolean }>()`, mutated by `chat-page.tsx`; `lib/api.ts:17-19` holds module-level mutable `accessToken`, `refreshing`, and `sessionEnded`.
9. **Oversized UI components (10 files > 250 LOC):** `knowledge-graph.tsx` (572 LOC, mixes Sigma setup, pictogram program builder, spiral/hubMap/lanes/path layout orchestration, keyboard navigation, and hover HUD), `graph-page.tsx` (458 LOC, mixes URL searchParam routing, expansion query aggregation, desktop/compact views, and trail state), `chatroom-view.tsx` (408 LOC), `document-dialog.tsx` (348 LOC), `users-page.tsx` (306 LOC), `chat-page.tsx` (293 LOC), `document-page.tsx` (281 LOC), `insights-page.tsx` (277 LOC), `message-item.tsx` (267 LOC), `upload-dialog.tsx` (258 LOC).

### Flaw 7: Fragmented Testing, Checks, Evaluation, and Lint Configuration

1. **Flat backend test directory (`apps/api/tests/`):** 46 unit test files sit flat without matching `src/` subpackage hierarchy. Several combine unrelated domains (`test_documents_and_passwords.py`, `test_usage_and_time.py`, `test_chat_memory_titles_catalog.py`), while `test_chat_decisions.py` is 667 LOC.
2. **Sys.path root leakage in pytest:** `apps/api/pyproject.toml:80` sets `pythonpath = ["../.."]` so `apps/api/tests/integration/test_flow.py:19` can execute `from evaluation.client import ApiClient, read_events`. That adds the entire repository root to `sys.path` during API tests.
3. **Orphaned & private-coupled checks:**
   - `apps/api/checks/document_state.py` (354 LOC) is **not run in `.github/workflows/ci.yml`** and imports private symbols (`from knowledge_assistant.documents.router import _finish_upload`), causing silent bit-rot when internal modules change.
   - `evaluation/check_decisions.py:16` imports private `knowledge_assistant.indexing.resolve._judge` directly from `evaluation/`.
   - `evaluation/` places corpus PDFs/DOCX/XLSX, JSON/JSONL golden files, Python CLI runners (`run.py` 378 LOC, `kg_eval.py` 324 LOC), HTTP client (`client.py` 47 LOC), checks (`check_decisions.py`, `check_documents.py`), and unit tests (`test_*.py`) in one folder; `test_flow.py` duplicates `.env` parsing logic found in `evaluation/`.
4. **Six separate Ruff configurations with drift:**
   - Separate configs exist in `apps/api/pyproject.toml`, `apps/embedding/pyproject.toml`, `docs/technical-documentation/ruff.toml` (omits `C90`), `evaluation/ruff.toml`, `infra/mem0/ruff.toml`, `infra/mlflow/ruff.toml`, and `infra/nginx/ruff.toml`.
   - `scripts/` and `infra/superset/` have no local `ruff.toml`; CI (`.github/workflows/ci.yml:38`) manually enumerates 9 directory paths in `uvx ruff@0.16.10 check ...` using Ruff defaults instead of a unified rule set (`C90`, `TID`, `RUF100`).

### Flaw 8: Unverified 3-Way API Contract Drift

- All API routers declare `-> dict` or `-> list[dict]` return types instead of Pydantic response models. As a result, FastAPI's generated OpenAPI schema lacks response schemas for domain objects (`UserOut`, `DocumentOut`, `ChatroomOut`, `MessageOut`, `SpaceOverview`, `UsageSummary`).
- `apps/web/src/lib/types.ts` (350 LOC) and `postman/knowledge-assistant.postman_collection.json` (9,024 LOC) are hand-maintained mirrors of untyped Python dicts with no CI check validating parity between backend schemas, TypeScript types, and Postman collection endpoints/payloads.

### Flaw 9: Hardcoded File-Path Coupling Across Docs, CI, and Build Configs

Moving source files without updating coupled references breaks builds and CI checks across:
- `docs/technical-documentation/sections/*.html`: contains **44** `data-source="<repo-path>"` attributes checked by `docs/technical-documentation/build.py --check` (`python docs/technical-documentation/build.py --check` fails immediately if any referenced path is moved or deleted without updating both the section HTML and regenerating `main.html`).
- `apps/web/next.config.ts:21`: hardcodes `"./src/lib/generative-ui/sandbox.ts"` in `turbopack.resolveAlias["@jetbrains/websandbox"]`.
- `compose.yaml` and `compose.dev.yaml`: bind-mounts and build contexts (`./apps/api/src:/app/src:ro` for `api`, `worker`, `mem0`; `infra/mem0`, `infra/open-intelligent-ui`).
- `.github/workflows/ci.yml`: manually lists paths for `scripts`, `services`, `gateway`, `mongodb-analytics`.

### Flaw 10: AI-Agent and Human Auditability Friction

For an engineer or AI agent inspecting one capability (e.g., answering a chat question or adding a document field):
- Tracing a single chat turn requires loading `chatrooms/router.py` (519), `chat/stream.py` (480), `chat/graph.py` (354), `chat/analysis.py` (361), `chat/evidence.py` (211), `chat/tables.py` (430), `chat/prompts.py` (125), `chat/generation.py` (132), `chat/citations.py` (35), `chat/coverage.py` (48), `visualizations/apps.py` (137), and `retrieval/search.py` (140) — over **2,970 LOC across 12 interleaved files** with back-edges into `chatrooms`, `spaces`, `documents`, and `personal_memory`.
- Cross-module private imports (`_http_client`, `_finish_upload`, `_judge`, `while_locked as _while_locked`) and duplicate class names (`PersonalMemory` in `personal_memory/service.py` vs `personal_memory/runtime.py`) cause symbol collisions and break safe refactoring.
- Local root `.work/` artifacts sit beside source directories and contain Windows symlinks that break naive recursive file-walking tools.

---

## 4. Target Repository Architecture and Directory Blueprint

### 4.1 Top-Level Monorepo Layout

Separate first-party deployable services (`apps/`), shared workspace Python code (`packages/`), third-party infrastructure/config (`infra/`), evaluation suites (`evaluation/`), API contracts (`postman/`), and documentation (`docs/`):

```text
.
├── .dockerignore                  # Excludes .work, .context, .git, caches, test-results, node_modules, .venv
├── .env.example
├── .github/workflows/ci.yml       # Adds architectural boundary + contract checks
├── .gitignore
├── .python-version
├── AGENTS.md                      # Updated repo layout, commands, and boundary rules
├── README.md
├── compose.yaml
├── compose.dev.yaml
├── pyproject.toml                 # UV workspace root (apps/api, apps/mem0, packages/ka_common, evaluation)
├── ruff.toml                      # Single authoritative Ruff policy for all Python files
│
├── packages/
│   └── ka_common/                 # Pure shared Python package (zero framework/service ownership)
│       ├── pyproject.toml
│       └── src/ka_common/
│           ├── __init__.py
│           ├── errors.py          # ApiError, not_found, error envelope helpers
│           ├── http.py            # Shared ApiClient (replaces evaluation/client.py & pytest pythonpath hack)
│           ├── logging.py         # RequestIdMiddleware, JSON/structured setup_logging
│           ├── memory_contract.py # Shared Pydantic payloads between apps/api & apps/mem0
│           ├── pagination.py
│           ├── time.py
│           └── tracing.py         # MLflow tracing helper
│
├── apps/
│   ├── api/                       # Core Knowledge Assistant FastAPI + indexing worker ONLY
│   │   ├── Dockerfile             # Independent build using workspace context (no [memory] deps)
│   │   ├── pyproject.toml         # Depends on ka_common; NO mem0ai/fastembed/qdrant/sqlalchemy
│   │   ├── checks/                # Executed in CI against mock services using public service APIs
│   │   ├── src/knowledge_assistant/
│   │   │   └── ...                # See Section 4.2
│   │   └── tests/                 # Mirrors src/ hierarchy + integration/
│   │       ├── conftest.py
│   │       ├── test_architecture.py
│   │       ├── unit/
│   │       │   ├── core/
│   │       │   ├── infra/
│   │       │   ├── features/
│   │       │   │   ├── auth/
│   │       │   │   ├── chatrooms/
│   │       │   │   ├── conversations/
│   │       │   │   ├── documents/
│   │       │   │   ├── indexing/
│   │       │   │   ├── insights/
│   │       │   │   ├── personal_memory/
│   │       │   │   ├── retrieval/
│   │       │   │   ├── spaces/
│   │       │   │   ├── spreadsheets/
│   │       │   │   ├── users/
│   │       │   │   └── visualizations/
│   │       │   └── entrypoints/
│   │       └── integration/
│   │           └── test_flow.py
│   │
│   ├── embedding/                 # CPU EmbeddingGemma 2 FastAPI service
│   │   ├── Dockerfile
│   │   ├── pyproject.toml
│   │   ├── main.py
│   │   └── checks/encoder.py
│   │
│   ├── mem0/                      # Moved out of infra/mem0; owns Mem0 runtime + [memory] deps exclusively
│   │   ├── Dockerfile
│   │   ├── pyproject.toml         # Depends on ka_common + mem0ai, qdrant-client, fastembed, sqlalchemy, alembic
│   │   ├── alembic/               # Or upstream fetch step
│   │   ├── fetch_source.py
│   │   ├── initialize.py
│   │   ├── patch_server.py
│   │   ├── server.py
│   │   ├── server_state.py
│   │   ├── runtime/               # Relocated from apps/api/src/knowledge_assistant/personal_memory/
│   │   │   ├── engine.py
│   │   │   ├── worker.py          # Renamed from runtime.py -> unambiguous Mem0MemoryRuntime
│   │   │   └── internal_router.py # Relocated from personal_memory/internal.py
│   │   └── tests/
│   │       └── check_memory.py
│   │
│   ├── mem0-ui/                   # Moved out of infra/mem0/dashboard + Dockerfile.ui
│   │   ├── Dockerfile
│   │   ├── fetch_source.py
│   │   ├── patch_dashboard.py
│   │   ├── src/
│   │   └── tests/
│   │
│   ├── ui-mcp/                    # Moved out of infra/open-intelligent-ui
│   │   ├── Dockerfile
│   │   ├── fetch_source.py
│   │   ├── package.json
│   │   ├── tsconfig.json
│   │   ├── src/index.ts
│   │   └── check_resources.mjs
│   │
│   └── web/                       # Feature-sliced Next.js 16 application (see Section 4.3)
│       └── ...
│
├── infra/                         # Strictly third-party service configurations, initdb, provisioning, dashboards
│   ├── grafana/
│   ├── litellm/
│   ├── mlflow/                    # Pinned MLflow server Dockerfile, patch, monitoring init & unit tests
│   ├── mongodb/
│   ├── nginx/
│   ├── postgres/
│   ├── prometheus/
│   ├── superset/
│   └── trino/
│
├── evaluation/
│   ├── README.md
│   ├── corpus/                    # corpus.json, corpus.py, documents/
│   ├── datasets/                  # golden.jsonl, kg_golden.json, decision_cases.json, visualization_cases.json
│   ├── runners/                   # run.py, kg_eval.py, check_decisions.py, check_documents.py
│   └── tests/                     # test_client.py, test_run.py, test_kg.py
│
├── docs/
├── postman/
└── scripts/
```

**Docker Build Context Strategy for `ka_common`:**
- When `apps/api` and `apps/mem0` depend on `packages/ka_common` via a `uv` workspace (`root pyproject.toml`), `compose.yaml` sets `build: { context: ., dockerfile: apps/api/Dockerfile }` and `build: { context: ., dockerfile: apps/mem0/Dockerfile }` alongside a strict root `.dockerignore` (ignoring `.git`, `.work`, `.context`, `evaluation/documents`, `apps/web/node_modules`, `apps/web/.next`, `.venv`, `.env`).
- This completely removes `additional_contexts: app: service:api` (`FROM app`) and the `compose.dev.yaml` cross-service mount `./apps/api/src:/app/src:ro` onto `mem0`.
- **Lighter Alternative (if keeping per-app Docker build contexts isolated):** Vendor or build `ka_common` as a tiny wheel/copy step only in `apps/api` and `apps/mem0`; however, the `uv` workspace with root context + `.dockerignore` is cleaner, eliminates duplicate lock/sync logic, and removes `pythonpath = ["../.."]` from `apps/api/pyproject.toml`.

---

### 4.2 Target Backend Layout (`apps/api/src/knowledge_assistant/`)

Four strict downward-only layers (`entrypoints -> features -> infra -> core`):

```text
apps/api/src/knowledge_assistant/
├── __init__.py
├── core/                                    # Layer 1: Pure types, config, metrics definitions, zero DB/HTTP calls
│   ├── settings.py                          # BaseAppSettings, ApiSettings, WorkerSettings (no module-level Settings())
│   ├── metrics.py                           # Prometheus metric definitions (split from runtime HTTP calls)
│   ├── pricing.py                           # Relocated from usage/pricing.py (pure dict/calculations)
│   ├── catalog_types.py                     # CatalogId, Name, Description, CatalogCreate, CatalogUpdate
│   └── knowledge_schema.py                  # Entity/Fact schema constants & validation rules (no LLM/DB)
│
├── infra/                                   # Layer 2: External clients, lifecycle-managed adapters & generic DB helpers
│   ├── mongo/
│   │   ├── client.py                        # MongoStore class (client, db, indexes, close()); NO module singletons
│   │   ├── catalog_repo.py                  # MongoCatalogRepository (relocated from shared/catalog.py)
│   │   └── usage_repo.py                    # Usage aggregation queries (relocated from usage/totals.py)
│   ├── neo4j/
│   │   ├── client.py                        # Neo4jClient (driver, rows(), ensure_schema(), close())
│   │   └── schema.py                        # Cypher SCHEMA DDL constants
│   ├── redis/
│   │   ├── client.py                        # Redis lifecycle wrapper
│   │   └── rate_limit.py                    # RateLimiter (relocated from shared/rate_limit.py)
│   ├── storage/
│   │   └── s3.py                            # S3Storage class wrapping boto3 (with explicit close/cleanup)
│   ├── llm/
│   │   ├── chat_client.py                   # LiteLLM LangChain factory + _http_client encapsulated inside class
│   │   ├── mock_llm.py                      # Deterministic mock model responses
│   │   ├── decisions.py                     # Jev /v1/systemone HTTP client (reuses llm client cleanly, no _http_client hack)
│   │   └── usage_tracker.py                 # LangChain UsageTracker callback (depends only on core.pricing + metrics)
│   ├── embedding/
│   │   └── client.py                        # EmbeddingClient with LRU cache + single-flight deduplication
│   ├── gotenberg/
│   │   └── client.py                        # PDF conversion HTTP client
│   └── mem0/
│       └── client.py                        # Owner-scoped HTTP client to apps/mem0 (PersonalMemoryHttpClient)
│
├── features/                                # Layer 3: Acyclic vertical slices (router -> service -> repo -> models -> schemas)
│   ├── spreadsheets/                        # Leaf domain: zero DB/feature imports
│   │   ├── parser.py                        # Split from documents/spreadsheets.py (zip/xml/xlsx/xls/csv parsing)
│   │   ├── formatter.py                     # Split from documents/spreadsheets.py (Excel number display formatting)
│   │   └── evidence.py                      # Cell, SheetEvidence, bounds checks
│   │
│   ├── identity/                            # Merged & un-cycled from auth/ + users/ (depends only on core, infra, shared)
│   │   ├── schemas.py                       # LoginBody, UserCreate, UserUpdate, PasswordChange, Group models, UserOut
│   │   ├── passwords.py                     # Argon2id executor + temporary password generator
│   │   ├── tokens.py                        # JWT access/file tokens + password_stamp
│   │   ├── repo.py                          # UserRepo, SessionRepo, GroupRepo (Mongo CRUD)
│   │   ├── auth_service.py                  # Login, refresh rotation, logout, session revocation
│   │   ├── user_service.py                  # Create/update user, password change, seed_first_admin, groups
│   │   ├── deps.py                          # FastAPI dependencies reading request.app.state.container (CurrentUser, AdminUser)
│   │   └── router.py                        # /auth/*, /me, /users/*, /groups/* routers (delegates to services; zero DB imports)
│   │
│   ├── spaces/                              # Space catalog + knowledge-graph inspection (depends on core, infra, indexing.schema)
│   │   ├── schemas.py                       # SpaceOut, SpaceOverviewOut, EntityOut, FactOut, PathOut
│   │   ├── repo.py                          # SpaceCatalogRepo + SpaceGraphRepo (all 14 Cypher queries extracted from router.py)
│   │   ├── evidence.py                      # Published document eligibility & fact provenance filtering
│   │   ├── questions.py                     # Question normalization & starter question selection
│   │   ├── service.py                       # Space overview, neighbourhood/path expansion, entity search & facts
│   │   └── router.py                        # /spaces/* and facts HTTP endpoints ONLY
│   │
│   ├── documents/                           # Upload, lifecycle state machine, conversion, review (depends on core, infra, spreadsheets, spaces)
│   │   ├── schemas.py                       # ApproveBody, RejectBody, DocumentOut, StatusHistoryOut
│   │   ├── conversion.py                    # Format validation, filename normalization, page counts, Gotenberg delegation
│   │   ├── repo.py                          # DocumentRepo (atomic status transitions, slot counts, cleanup markers)
│   │   ├── visibility.py                    # visible_to, actor, view projection helpers
│   │   ├── lifecycle_service.py             # Approve, reject, activate/deactivate, retire, upload reservation, cleanup
│   │   └── router.py                        # /documents/* and /files/* endpoints ONLY
│   │
│   ├── indexing/                            # Document ingestion pipeline + worker domain logic (depends on spreadsheets, documents, spaces)
│   │   ├── schemas.py
│   │   ├── ocr.py                           # PDF splitting + high-detail LLM transcription
│   │   ├── chunking.py                      # Page-bound chunking with Markdown table header preservation
│   │   ├── summary.py                       # Document description generation
│   │   ├── extract.py                       # Entity/fact extraction, quote grounding & rejection counters
│   │   ├── resolve.py                       # Vector/fuzzy candidate lookup + Jev judge_merge() public API
│   │   ├── knowledge.py                     # Orchestrates extract + resolve + embeddings (moved from build_knowledge)
│   │   ├── graph_repo.py                    # Neo4j Inactive->Active graph writes, rebuild swap & entity repair
│   │   ├── conflicts.py                     # Cross-document conflict detection & conflict repo
│   │   ├── changes.py                       # Replacement version delta comparison
│   │   ├── suggest.py                       # Per-document starter question generation
│   │   ├── pipeline.py                      # Stage runner orchestration (uses DocumentRepo + GraphRepo)
│   │   └── maintenance.py                   # Extracted from worker.py: claim, heartbeat, requeue, cleanup, retire_superseded
│   │
│   ├── retrieval/                           # Hybrid RAG search (depends on infra, documents.visibility, spaces.evidence)
│   │   ├── fusion.py                        # Reciprocal Rank Fusion
│   │   ├── catalog.py                       # Space document count & description retrieval
│   │   └── search.py                        # Vector/full-text/fact/entity search + Neo4j/Mongo eligibility filter
│   │
│   ├── visualizations/                      # Generative UI apps + snapshot state (depends on core, infra, documents.visibility)
│   │   ├── schemas.py                       # ControlState, ViewUpdate, VisualizationOut
│   │   ├── apps.py                          # OpenIntelligentUI MCP skill client + cache
│   │   ├── generate.py                      # Visual instructions, source review formatting
│   │   ├── repo.py                          # Message visualization snapshot CAS persistence
│   │   ├── service.py                       # Ownership/source eligibility & stored view representation
│   │   └── router.py                        # /chatrooms/{id}/visualizations & /messages/{id}/visualization
│   │
│   ├── chatrooms/                           # Room, section & message CRUD + Redis room lock (depends on spaces, documents, visualizations)
│   │   ├── schemas.py                       # ChatroomCreate, ChatroomUpdate, MessageCreate, RunOptions, FeedbackBody
│   │   ├── guard.py                         # Redis duplicate-question guard
│   │   ├── repo.py                          # ChatroomRepo, SectionRepo, MessageRepo (cursor pagination & soft deletes)
│   │   ├── service.py                       # Room ownership, answer lock lease, document scope resolution, sections, deletion
│   │   ├── views.py                         # Serialization projections
│   │   └── router.py                        # /chatrooms/*, /sections/*, /messages/*/feedback routes (thin HTTP adapter)
│   │
│   ├── conversations/                       # Renamed/refocused from chat/ (depends on chatrooms, retrieval, spreadsheets, visualizations, memory_client)
│   │   ├── prompts.py
│   │   ├── context_memory.py                # Token-budgeted rolling summary + compaction CAS (from chat/memory.py)
│   │   ├── analysis.py                      # Question intent/language/effort Jev+LLM analyzer
│   │   ├── table_planner.py                 # Split from chat/tables.py (Pydantic plan schemas + LLM planning)
│   │   ├── table_executor.py                # Split from chat/tables.py (pure Decimal range/filter/aggregate engine)
│   │   ├── evidence_review.py               # Source relevance evaluation & single-retry query refinement (from chat/evidence.py)
│   │   ├── generation.py                    # Streaming response & citation alignment
│   │   ├── citations.py
│   │   ├── coverage.py                      # Post-answer coverage gap classifier
│   │   ├── titles.py                        # Async chatroom title generation
│   │   ├── workflow.py                      # LangGraph StateGraph builder (injects deps via config/factory, no globals)
│   │   ├── agui.py                          # CopilotKit AG-UI event adapter
│   │   └── stream.py                        # SSE streaming + TaskRegistry lifecycle (replaces module _background set)
│   │
│   ├── insights/                            # Admin insights (depends on core, infra, chatrooms.views, spaces, indexing.conflicts)
│   │   ├── schemas.py                       # GapOut, RatedAnswerOut, ConflictOut
│   │   ├── repo.py                          # Mongo queries for gaps, feedback, conflicts
│   │   ├── service.py                       # Aggregation & deduplication logic
│   │   └── router.py                        # /insights/* routes ONLY
│   │
│   └── personal_memory/                     # API-side user endpoints only (delegates to infra/mem0/client.py)
│       ├── schemas.py                       # MemoryBody, MemorySettings (shared or synced via ka_common.memory_contract)
│       └── router.py                        # /me/memories/* routes (rate limited)
│
└── entrypoints/                             # Layer 4: Application wiring ONLY (no business logic)
    ├── container.py                         # AppContainer dataclass: settings, mongo, neo4j, redis, storage, llm, embedding, mem0, tasks
    ├── health.py                            # Readiness/liveness routes receiving AppContainer
    ├── api.py                               # create_app(settings=None) factory; uvicorn --factory knowledge_assistant.entrypoints.api:create_app
    └── worker.py                            # Builds WorkerContainer, runs Prometheus + worker loop delegating to indexing.maintenance
```

### 4.3 Cycle Elimination Matrix (9 Current Cycles -> Strictly Acyclic)

| Current Cycle | Why It Exists Today | Exact Structural Resolution |
|---|---|---|
| `auth <-> users` | `auth/router.py` formats responses via `users.views`; `users/` uses `auth.deps/passwords/sessions/tokens`. | Merge into `features/identity/` with strict internal layering `schemas -> repo -> passwords/tokens -> auth_service/user_service -> deps -> router`. |
| `clients <-> shared` | `clients/mongo.py` uses `shared.time`; `shared/rate_limit.py` uses `clients.redis` & `metrics`. | Move `time` to `ka_common` (or `core/`) and move `rate_limit.py` to `infra/redis/rate_limit.py`. |
| `clients <-> usage` | `clients/decisions.py` uses `usage.pricing` & `usage.tracker`; `usage/tracker.py` uses `clients.llm`; `usage/totals.py` uses `clients.mongo`. | Move `pricing.py` to `core/`; move `usage_tracker.py` into `infra/llm/`; move `usage_repo.py` into `infra/mongo/`. |
| `documents <-> indexing` | `documents/service.py` calls `indexing.graph_store` cleanup; `indexing/pipeline.py` calls `documents.service`. | Extract pure `infra/neo4j/` cleanup primitive + `documents/repo.py` atomic status persistence; `indexing` depends on `documents`, never the reverse. |
| `indexing <-> spaces` | `indexing/conflicts.py` reads `spaces.catalog`; `spaces/evidence.py` & `facts.py` import `indexing.graph_store` & `indexing.extract`. | Move `FACT_FIELDS` / schema helpers to `core/knowledge_schema.py` or `spaces/`; `indexing` imports `spaces` schema/catalog only; `spaces` never imports `indexing`. |
| `retrieval <-> spaces` | `retrieval/catalog.py` calls `spaces.catalog`; `spaces/facts.py` & `router.py` call `retrieval.search.lucene_words`. | Move pure text helper `lucene_words` to `infra/neo4j/` or `ka_common/`; `retrieval` sits above `spaces.catalog`, never imported by `spaces`. |
| `chatrooms <-> visualizations` | `chatrooms/router.py` calls `visualizations.service`; `visualizations/service.py` calls `chatrooms.service` (`owned_chatroom`, `document_statuses`). | Move `active_sources` / `document_statuses` ownership helpers to `chatrooms/ownership.py` or pass room/message context down; `chatrooms` handles routes or `visualizations` calls `chatrooms.repo`, never mutual service imports. |
| `chatrooms <-> spaces` | `chatrooms/router.py` validates `spaces.catalog`; `spaces/router.py` calls `chatrooms.service.chat_language`. | Extract `user_language()` query to `infra/mongo/user_language.py` (or `features/identity/`); `spaces` never imports `chatrooms`. |
| `chat <-> chatrooms` | `chat/stream.py` imports `chatrooms.{guard,service,views}`; `chatrooms/router.py` imports `chat.{agui,stream}`; `chatrooms/service.py` imports `chat.memory`. | Rename `chat` -> `conversations`; move chat streaming endpoints to `conversations/router.py` (or keep orchestration in `conversations` calling downward into `chatrooms.{repo,service,guard}`), and move `context_memory` cleanup hook down or pass a callback so `chatrooms` never imports `conversations`. |

---

### 4.4 Target Frontend Layout (`apps/web/src/`)

Four strict downward-only layers (`app -> features -> shared -> components/ui`):

```text
apps/web/src/
├── components/ui/                           # Layer 1: Pure shadcn/Radix UI primitives ONLY (zero @/features or @/shared/api)
│
├── shared/                                  # Layer 2: Cross-feature primitives, transport, central query keys & design helpers
│   ├── api/
│   │   ├── client.ts                        # Encapsulated ApiClient (replaces raw module globals cleanly; same public helpers)
│   │   ├── query-keys.ts                    # SINGLE authoritative TanStack Query key factory (all 51 keys unified)
│   │   └── catalogs.ts                      # useSpaces, useGroups, useSpaceNames using queryKeys
│   ├── components/
│   │   ├── app-shell.tsx                    # Navigation shell + sidebar + pending-count badge
│   │   ├── providers.tsx                    # QueryClientProvider + AuthProvider + ThemeProvider
│   │   ├── brand.tsx
│   │   ├── catalog-name.tsx
│   │   ├── confirm-dialog.tsx
│   │   ├── query-error.tsx
│   │   ├── tag.tsx
│   │   ├── document-viewer.tsx              # Moved out of flat components/; uses shared viewer API hook
│   │   ├── answer-markdown.tsx              # Shared Markdown + CitationList (used by chat + admin insights)
│   │   └── entity-chip.tsx                  # Shared entity/source chip UI (breaks admin/documents -> graph cycle)
│   ├── domain/
│   │   └── relations.ts                     # Predicate labels & entity formatting (relocated from components/graph/relations.ts)
│   ├── hooks/
│   │   └── use-media-query.ts               # Reused by graph-page, replacing duplicate useCompact()
│   ├── lib/
│   │   ├── format.ts
│   │   ├── utils.ts
│   │   └── generative-ui/
│   │       ├── sandbox.ts                   # Update next.config.ts turbopack.resolveAlias to match new path
│   │       └── websandbox-native.d.ts
│   ├── routes.ts                            # documentsPath(), graphPath(), chatPath() URL builders (out of documents/views.ts)
│   └── types/
│       └── common.ts                        # Pagination Page<T>, Usage, SpaceId, Language, Role, ReasoningEffort, CatalogEntry
│
├── features/                                # Layer 3: Self-contained vertical feature slices (public index.ts boundary)
│   ├── auth/
│   │   ├── api.ts                           # login, logout, refresh, changePassword, fetchMe
│   │   ├── hooks.tsx                        # AuthProvider, useAuth, useMe (using queryKeys.me)
│   │   ├── types.ts                         # User, Me, LoginResponse
│   │   └── components/
│   │       ├── auth-frame.tsx               # AuthFrame & PasswordInput
│   │       ├── login-form.tsx               # Extracted from app/login/page.tsx
│   │       └── change-password-form.tsx     # Extracted from app/change-password/page.tsx
│   │
│   ├── account/
│   │   └── components/
│   │       └── account-page.tsx             # Moved out of flat components/account-page.tsx
│   │
│   ├── memories/
│   │   ├── api.ts                           # listMemories, saveMemory, editMemory, deleteMemory, clearMemories, setMemoryEnabled
│   │   ├── hooks.ts                         # useMemories, memory mutations using queryKeys.personalMemories
│   │   ├── types.ts
│   │   └── components/
│   │       └── saved-memories-page.tsx      # Moved out of flat components/saved-memories-page.tsx
│   │
│   ├── documents/
│   │   ├── api.ts
│   │   ├── hooks.ts                         # useDocuments, useDocument, upload/review/delete/status mutations + invalidators
│   │   ├── types.ts                         # DocumentStatus, KnowledgeDocument, IndexingStage, etc.
│   │   ├── lib/
│   │   │   └── views.ts                     # Document queue tab/filter configs (non-URL logic)
│   │   └── components/
│   │       ├── document-dialog.tsx          # Decomposed sub-components (Metrics, Activity, ReviewActions)
│   │       ├── document-page.tsx
│   │       ├── document-list-page.tsx
│   │       ├── document-row.tsx
│   │       ├── documents-page.tsx
│   │       ├── file-drop.tsx
│   │       ├── indexing-record.tsx
│   │       ├── original-file.tsx
│   │       ├── processing.tsx
│   │       ├── status-badge.tsx
│   │       └── upload-dialog.tsx
│   │
│   ├── graph/
│   │   ├── api.ts                           # spaceOverview, graphSubgraph, entityDetail, paths, facts, search
│   │   ├── hooks.ts                         # useGraph, useEntity, usePaths, useFacts, useSpaceOverview
│   │   ├── types.ts
│   │   ├── lib/                             # Pure non-JSX helpers extracted from components/graph/
│   │   │   ├── colors.ts
│   │   │   ├── icons.ts
│   │   │   ├── layouts.ts
│   │   │   └── scene-builder.ts             # Extracted from 572-LOC knowledge-graph.tsx (Graphology assembly + layout application)
│   │   ├── components/
│   │   │   ├── knowledge-graph.tsx          # Thin Sigma canvas container + controls (<220 LOC)
│   │   │   ├── graph-hover-card.tsx         # Extracted hover HUD from knowledge-graph.tsx
│   │   │   ├── graph-page.tsx               # Decomposed layout + mobile/desktop switch using shared useMediaQuery
│   │   │   ├── entity-panel.tsx
│   │   │   ├── entity-search.tsx
│   │   │   ├── path-finder.tsx
│   │   │   ├── rule-tables.tsx
│   │   │   ├── start-here.tsx
│   │   │   ├── chips.tsx
│   │   │   └── type-dot.tsx
│   │   └── index.ts                         # Exports ONLY GraphPage, TypeDot, EntitySearch (minimal public surface)
│   │
│   ├── chat/
│   │   ├── api.ts
│   │   ├── hooks.ts                         # useChatrooms, useChatroom, useMessageHistory, useVisualizations, room mutations
│   │   ├── types.ts
│   │   ├── lib/
│   │   │   ├── first-question-context.tsx   # React context provider replacing module-global `export const firstQuestions = new Map()`
│   │   │   ├── chatroom-status.ts           # Status text mapping & SSE helpers (extracted from chatroom-view.tsx)
│   │   │   └── message-history.ts           # Relocated from components/chat/message-history.ts
│   │   └── components/
│   │       ├── chat-page.tsx                # Split desktop/mobile nav shell from NewChat panel
│   │       ├── new-chat.tsx                 # Extracted from chat-page.tsx
│   │       ├── chatroom-view.tsx            # Focused conversation view (<220 LOC)
│   │       ├── pending-message.tsx          # Extracted from chatroom-view.tsx
│   │       ├── chat-spaces.tsx              # Extracted from chatroom-view.tsx
│   │       ├── chat-navigation.tsx
│   │       ├── chat-runtime.tsx
│   │       ├── citation-card.tsx
│   │       ├── composer.tsx
│   │       ├── document-scope.tsx
│   │       ├── entity-links.tsx
│   │       ├── message-item.tsx
│   │       ├── native-visualization.tsx
│   │       ├── space-chips.tsx
│   │       ├── start-points.tsx
│   │       ├── visualization-library.tsx
│   │       └── visualization.tsx
│   │
│   └── admin/
│       ├── api.ts
│       ├── hooks.ts
│       ├── types.ts                         # AdminUser, Conflict, KnowledgeGap, RatedAnswer
│       └── components/
│           ├── admin-tabs.tsx
│           ├── insights-page.tsx            # Split into GapsTab, FeedbackTab, ConflictsTab subcomponents
│           ├── settings-page.tsx
│           ├── users-page.tsx               # Split CreateUserDialog, PasswordDialog, UserRow into separate files
│           └── user-dialogs.tsx
│
└── app/                                     # Layer 4: Next.js App Router thin wrappers ONLY (<= 20 LOC each)
    ├── (app)/**/page.tsx                    # Re-exports feature page components
    ├── api/copilotkit/route.ts              # CopilotKit server proxy (calls lib or auth helper)
    ├── login/page.tsx                       # Thin wrapper rendering <LoginForm /> from @/features/auth
    └── change-password/page.tsx             # Thin wrapper rendering <ChangePasswordForm /> from @/features/auth
```

---

## 5. Strict Architectural Rules and Automated Enforcement

### 5.1 Backend Boundary Rules (CI Enforced via `tests/test_architecture.py` + `ruff`)

Add `apps/api/tests/test_architecture.py` (AST import graph verifier run automatically inside `uv run pytest`):

1. **Downward Layer Rule:**
   - `knowledge_assistant.core` imports ONLY stdlib, `pydantic`, `pydantic_settings`, `prometheus_client`, `ka_common`. Zero `pymongo`, `neo4j`, `redis`, `boto3`, `fastapi`, `langchain*`, `infra`, `features`, or `entrypoints` imports.
   - `knowledge_assistant.infra` imports ONLY stdlib, third-party drivers/clients, `ka_common`, and `core`. Never imports `features` or `entrypoints`.
   - `knowledge_assistant.features.*` imports ONLY `core`, `infra`, `ka_common`, and **lower-ranked** features in the strict acyclic order below.
   - `knowledge_assistant.entrypoints` imports `core`, `infra`, `features`. Features never import `entrypoints`.
2. **Feature DAG Topological Order (No Package Cycles Permitted):**
   - Rank 0: `spreadsheets`, `personal_memory`
   - Rank 1: `identity`, `spaces`
   - Rank 2: `documents`
   - Rank 3: `indexing`, `retrieval`, `visualizations`
   - Rank 4: `chatrooms`, `insights`
   - Rank 5: `conversations`
   - Any import from rank `i` to rank `j > i` or any intra-rank cycle fails `test_architecture.py`.
3. **Router Hygiene Rule:**
   - Any file matching `features/*/router.py` or `features/*/*router.py` must NOT import `pymongo`, `neo4j`, `redis`, `boto3`, `httpx`, or `knowledge_assistant.infra.{mongo,neo4j,redis,storage,llm,embedding}`. Routers import ONLY FastAPI/Pydantic, `deps`, `schemas`, `service`, and `ka_common.errors`.
4. **Zero Import-Time Side Effects & Private Imports:**
   - Assert zero module-level instantiation of `Settings()`, `AsyncMongoClient`, `AsyncGraphDatabase.driver`, `Redis.from_url`, `boto3.client`, `httpx.AsyncClient`, or `FastAPI` outside `entrypoints/`.
   - Disallow cross-module imports of leading-underscore private names (`from x import _private` or `x._private`) across the repository (`test_architecture.py` + evaluation/check scripts).
5. **Single Root `ruff.toml`:**
   - Replace the 6 scattered `ruff.toml` / `[tool.ruff]` blocks with one repository-root `ruff.toml`:
     - `line-length = 100`, `target-version = "py313"`, `max-complexity = 10`
     - `ban-relative-imports = "all"`
     - `select = ["E", "F", "I", "B", "UP", "SIM", "C90", "TID", "ISC", "RUF100"]`
   - Run `uvx ruff@0.16.10 check . && uvx ruff@0.16.10 format --check .` in CI across the entire repo instead of enumerating 9 directory paths manually.

### 5.2 Frontend Boundary Rules (CI Enforced via `apps/web/eslint.config.mjs`)

Extend `apps/web/eslint.config.mjs` with `no-restricted-imports` rules scoped by path globs:

1. **UI Components Must Not Perform Raw HTTP Calls:**
   - Files under `src/features/*/components/**`, `src/shared/components/**`, `src/components/ui/**`, and `src/app/**/page.tsx` forbid importing `@/shared/api/client`. All API calls live in `src/features/*/api.ts` and `src/shared/api/catalogs.ts`, wrapped by TanStack Query hooks in `hooks.ts`.
2. **Feature Encapsulation (Zero Cross-Feature Deep Imports):**
   - `src/features/<A>/**` may import from `@/shared/**`, `@/components/ui/**`, or `@/features/<B>` (barrel `index.ts` ONLY) — forbid `@/features/<B>/components/*`, `@/features/<B>/api`, `@/features/<B>/hooks`, `@/features/<B>/lib/*`.
   - Enforce acyclic feature direction: `shared` -> `auth`, `account`, `memories` -> `documents` -> `graph` -> `chat` -> `admin`.
3. **Design System Purity:**
   - `src/components/ui/**` forbids importing `@/features/**`, `@/shared/api/**`, or `@/shared/components/**`.
4. **Centralized Query Key Registry:**
   - All `queryKey` values in `useQuery`, `useQueries`, `invalidateQueries`, and `setQueryData` come from `src/shared/api/query-keys.ts` (`queryKeys.*`). Add a targeted lint/grep check forbidding literal inline `queryKey: ["..."]` arrays in `components/` and `app/`.
5. **Zero Module-Level Mutable Feature State:**
   - Replace `chatroom-view.tsx`'s `export const firstQuestions = new Map()` with React Context (`FirstQuestionProvider`).

### 5.3 Size & Contract Budgets

| Rule | Target | Soft Ceiling | Hard Split Trigger |
|---|---:|---:|---:|
| Source module length (Python & TS/TSX) | <= 180 LOC | 250 LOC | **300 LOC** (must decompose into cohesive submodules) |
| Cyclomatic complexity (Python via Ruff `C90`) | <= 7 | 10 | **10** (hard fail in Ruff) |
| Typed FastAPI `response_model` | 100% of JSON routes | — | Zero untyped `-> dict` endpoints outside SSE/streams/metrics |

---

## 6. Exhaustive Module-by-Module Refactoring Map

### 6.1 Backend Module Mapping (`apps/api/src/knowledge_assistant/` & Related Services)

| Current Path (LOC) | Target Path(s) & Split Plan |
|---|---|
| `settings.py` (65) | `core/settings.py`: split into `BaseAppSettings`, `ApiSettings`, `WorkerSettings`; instantiate in `entrypoints/container.py` (plus Mem0 config in `apps/mem0/`). |
| `main.py` (84), `health.py` (73), `metrics.py` (92) | `entrypoints/api.py` (`create_app(settings=None)` factory), `entrypoints/health.py`, `entrypoints/container.py` (lifecycle + shutdown of mongo, neo4j, redis, storage, llm, embedding, mem0, tasks), `core/metrics.py`. |
| `tracing.py` (142), `shared/{errors,logging,pagination,time}.py` (177 total) | `packages/ka_common/src/ka_common/{tracing,errors,logging,pagination,time}.py`. |
| `shared/catalog.py` (81), `shared/rate_limit.py` (24) | `infra/mongo/catalog_repo.py`, `infra/redis/rate_limit.py`. |
| `clients/{mongo,neo4j,redis,storage}.py` (263 total) | `infra/{mongo,neo4j,redis,storage}/client.py` (explicit classes instantiated by container; `neo4j/schema.py` holds DDL). |
| `clients/{llm,mock_llm,decisions,embedding,gotenberg}.py` (504 total) | `infra/llm/{chat_client,mock_llm,decisions}.py` (`_http_client` removed; explicit client injection + lifecycle close), `infra/embedding/client.py`, `infra/gotenberg/client.py`. |
| `usage/pricing.py` (58), `usage/totals.py` (51), `usage/tracker.py` (101) | `core/pricing.py`, `infra/mongo/usage_repo.py`, `infra/llm/usage_tracker.py`. |
| `auth/*` (349 total) + `users/*` (317 total) | `features/identity/{schemas,passwords,tokens,repo,auth_service,user_service,deps,router}.py`; extract DB queries out of `auth/router.py` and `users/router.py` (200) into `repo.py` + services; extract `user_language()` to `infra/mongo/user_language.py`. |
| `documents/spreadsheets.py` (481) | `features/spreadsheets/{formatter,evidence,parser}.py` (~150 LOC each; zero DB dependencies). |
| `documents/router.py` (445) + `documents/{service,conversion,views}.py` (450) | `features/documents/{schemas,conversion,visibility,repo,lifecycle_service,router}.py`; split `router.py` HTTP adapters from DB queries and slot/conversion orchestration. |
| `spaces/router.py` (337) + `spaces/{catalog,evidence,facts,questions}.py` (366) | `features/spaces/{schemas,repo,evidence,questions,service,router}.py`; move all 14 Cypher queries + Mongo aggregations from `router.py` into `repo.py` and orchestration into `service.py`. |
| `indexing/pipeline.py` (248) + `graph_store.py` (325) + `extract.py` (305) + `conflicts.py` (236) + `resolve.py` (202) + `{changes,chunking,knowledge,ocr,rebuild,suggest,summary}.py` (553) | `features/indexing/`: split `graph_store.py` -> `graph_repo.py` + Neo4j low-level helpers; expose public `judge_merge()` in `resolve.py` (eliminates `evaluation` importing `_judge`); split `extract.py` -> `extract_llm.py` + `extract_validation.py`; extract `worker.py` (268) business logic into `features/indexing/maintenance.py` leaving `entrypoints/worker.py` < 90 LOC. |
| `retrieval/{catalog,fusion,search}.py` (215) | `features/retrieval/{catalog,fusion,search}.py`; decouple `lucene_words` to `infra/neo4j/` or `ka_common/`. |
| `visualizations/{apps,generate,models,router,service}.py` (463) | `features/visualizations/{schemas,apps,generate,repo,service,router}.py`; move Mongo CAS updates out of `router.py` into `repo.py`. |
| `chatrooms/router.py` (519) + `{guard,sections,service,views}.py` (327) | `features/chatrooms/{schemas,guard,repo,service,views,router}.py`; move cursor queries, `_scope()`, and Mongo writes into `repo.py` + `service.py`. |
| `chat/stream.py` (480) + `tables.py` (430) + `analysis.py` (361) + `graph.py` (354) + `evidence.py` (211) + `{agui,citations,coverage,generation,memory,prompts,titles}.py` (638) | `features/conversations/`: split `tables.py` into `table_planner.py` + `table_executor.py`; split `stream.py` into SSE transport formatting, task tracking (`TaskRegistry` on container), and answer persistence; split `analysis.py` into schemas/prompting + execution; split `graph.py` state/routing nodes cleanly from dependency wiring. |
| `insights/router.py` (199) | `features/insights/{schemas,repo,service,router}.py` (extract Mongo aggregation & dedup loops out of FastAPI route handlers). |
| `personal_memory/service.py` (133) + `router.py` (77) | `infra/mem0/client.py` (`Mem0HttpClient`) + `features/personal_memory/{schemas,router}.py`. |
| `personal_memory/{engine,runtime,internal}.py` (523) + `infra/mem0/*` | Move ALL runtime Mem0 server code, `engine.py`, `runtime.py`, `internal.py`, `server.py`, `server_state.py`, `initialize.py`, `check_memory.py`, and `[dependency-groups] memory` into `apps/mem0/`. Rename `runtime.PersonalMemory` -> `Mem0MemoryRuntime`. Move `infra/mem0/dashboard/` + `Dockerfile.ui` -> `apps/mem0-ui/`. |
| `infra/open-intelligent-ui/*` | Move to `apps/ui-mcp/` (zero source logic changes; update `compose.yaml` & `.github/workflows/ci.yml`). |

### 6.2 Frontend Module Mapping (`apps/web/src/`)

| Current Path (LOC) | Target Path(s) & Split Plan |
|---|---|
| `lib/types.ts` (350) | `shared/types/common.ts` (~40 LOC) + per-feature `features/{auth,documents,graph,chat,admin,memories}/types.ts`. |
| `lib/api.ts` (149), `lib/auth.tsx` (77), `lib/catalogs.ts` (21) | `shared/api/{client,query-keys,catalogs}.ts` + `features/auth/{api,hooks,types}`. |
| `components/{account-page,saved-memories-page,document-viewer}.tsx` (336) | `features/account/components/account-page.tsx`, `features/memories/components/saved-memories-page.tsx`, `shared/components/document-viewer.tsx`. |
| `components/graph/knowledge-graph.tsx` (572) | `features/graph/lib/scene-builder.ts` (Graphology construction + layout geometry + keyboard ordering) + `features/graph/components/graph-hover-card.tsx` + slim `features/graph/components/knowledge-graph.tsx` (<200 LOC). |
| `components/graph/graph-page.tsx` (458) | Reuse `shared/hooks/use-media-query.ts` (delete `useCompact()`); extract `pathGraph`/`merge` into `features/graph/lib/graph-transforms.ts` and header/breadcrumb/filter bar into `features/graph/components/graph-toolbar.tsx`; `graph-page.tsx` <220 LOC. |
| `components/graph/{colors,icons,layouts,relations}.ts` (305) | Move `{colors,icons,layouts}.ts` -> `features/graph/lib/`; move `relations.ts` -> `shared/domain/relations.ts` (used by both `graph` and `admin/insights` and `documents`). |
| `components/chat/chatroom-view.tsx` (408) | `features/chat/lib/first-question-context.tsx` (replaces module global `firstQuestions`), `features/chat/components/{chat-spaces,pending-message,chatroom-view}.tsx` (each <220 LOC). |
| `components/chat/chat-page.tsx` (293) | `features/chat/hooks.ts` (all 11 API calls moved to hooks/api.ts) + `features/chat/components/{new-chat,chat-page}.tsx`. |
| `components/chat/message-item.tsx` (267) | Extract feedback modal/controls + usage tooltip into `features/chat/components/message-actions.tsx`; `message-item.tsx` <180 LOC. |
| `components/chat/message-history.ts` (131) | `features/chat/lib/message-history.ts` + `features/chat/api.ts`. |
| `components/documents/document-dialog.tsx` (348) & `document-page.tsx` (281) | Move mutations/queries to `features/documents/{api,hooks}.ts`; extract shared `<KnowledgeMetrics />`, `<DocumentActivity />`, `<DocumentReviewPanel />` used by both dialog and full page into `features/documents/components/document-details-sections.tsx`. |
| `components/documents/views.ts` (86) | Split URL builders (`documentsPath`, etc.) -> `shared/routes.ts`; document list view filters -> `features/documents/lib/views.ts`. |
| `components/documents/{upload-dialog,documents-page,document-row}.tsx` (704) | Move API calls/mutations to `features/documents/{api,hooks}.ts`; keep components <200 LOC each. |
| `components/admin/users-page.tsx` (306) & `insights-page.tsx` (277) | Move API calls/queries to `features/admin/{api,hooks}.ts`; split `CreateUserDialog` & `PasswordDialog` -> `user-dialogs.tsx`; split `GapsTab`, `FeedbackTab`, `ConflictsTab` -> `insights-tabs.tsx`. |
| `app/login/page.tsx` (67) & `app/change-password/page.tsx` (105) | Extract form logic + auth mutations into `features/auth/components/{login-form,change-password-form}.tsx`; keep `app/**/page.tsx` <= 15 LOC. |

---

## 7. Cross-Cutting Coupling and Blast-Radius Checklist

Before moving or renaming any file, verify and update all coupled references atomically inside the same phase/commit:

1. **Engineering Guide (`docs/technical-documentation/sections/*.html`) — 44 Enforced `data-source` References:**
   `python docs/technical-documentation/build.py --check` fails if ANY of these 44 paths breaks without updating the HTML section and running `python docs/technical-documentation/build.py`:
   - `apps/api/src/knowledge_assistant/`: `main.py`, `health.py`, `tracing.py`, `worker.py`, `auth/{deps,router}.py`, `chat/{citations,evidence,graph,memory,stream}.py`, `chatrooms/router.py`, `clients/{decisions,llm,mongo}.py`, `documents/{conversion,router,service}.py`, `indexing/{extract,graph_store,knowledge,pipeline,rebuild,resolve}.py`, `insights/router.py`, `retrieval/search.py`, `spaces/{evidence,questions}.py`, `usage/totals.py`.
   - `apps/api/tests/conftest.py`
   - `apps/embedding/main.py`
   - `apps/web/next.config.ts`, `apps/web/src/components/graph/graph-page.tsx`, `apps/web/src/lib/{api.ts,auth.tsx}`, `apps/web/tests/knowledge.spec.ts`
   - `compose.yaml`, `evaluation/{kg_eval,run}.py`, `infra/litellm/config.yaml`, `infra/mem0/server.py`, `infra/mlflow/monitoring.py`, `postman/knowledge-assistant.postman_collection.json`, `scripts/configure_env.py`.
   - Also check `docs/technical-documentation/test_build.py`, `docs/architecture.md`, `README.md`, and `AGENTS.md`.
2. **Compose & Dockerfiles:**
   - `compose.yaml`: `api`, `worker`, `mem0-init`, `mem0`, `mem0-ui`, `open-intelligent-ui` build contexts/commands/additional_contexts (`apps/api/src/knowledge_assistant/entrypoints/api:create_app --factory`, `python -m knowledge_assistant.entrypoints.worker`).
   - `compose.dev.yaml`: update `api` uvicorn reload target and remove `mem0` volume mount `./apps/api/src:/app/src:ro` once `apps/mem0` is independent (or mount `apps/mem0` + `packages/ka_common` consistently).
   - `apps/api/Dockerfile`, `apps/mem0/Dockerfile`, `apps/mem0-ui/Dockerfile`, `apps/ui-mcp/Dockerfile`, and new root `.dockerignore`.
3. **Frontend Bundler Aliases (`apps/web/next.config.ts`):**
   - Line 21: `turbopack.resolveAlias["@jetbrains/websandbox"]` currently points to `"./src/lib/generative-ui/sandbox.ts"` -> must update when moved to `"./src/shared/lib/generative-ui/sandbox.ts"`.
4. **CI Workflow (`.github/workflows/ci.yml`):**
   - `scripts` job: update Ruff command + `evaluation/` test/check paths.
   - `services` job: update `open-intelligent-ui` build/run paths if moved to `apps/ui-mcp`.
   - `api` and `web` jobs: ensure architecture tests and lint boundary checks execute on every PR.
5. **Monkeypatch Migration Strategy (`apps/api/tests/`):**
   - 277 `monkeypatch.setattr` calls currently patch module-level symbols (`router`, `service`, `stream`, `llm`, `_http_client`, etc.).
   - During any single phase, migrate both the source module AND its corresponding unit test patches together in that phase's commit; favor passing explicit fakes/container fixtures over module-global patching once DI is introduced, and remove any temporary compatibility shims before closing the phase.

---

## 8. Phased Execution Plan for the Refactoring Agent

Execute phases strictly in order. Never combine multiple phases in one undifferentiated sweep, and run all phase checks before advancing.

### Phase 0: Workspace, Root Lint & CI Guardrails (Zero Source Moves)

- **Scope:**
  - Create unified root `ruff.toml` and remove redundant split rules (or inherit cleanly if needed); add `ruff` coverage for `scripts/` and `infra/superset/`.
  - Add root `.dockerignore` excluding `.work/`, `.context/`, `.git/`, `evaluation/documents/`, `test-results/`, `playwright-report/`, `.venv/`, `node_modules/`, `.next/`.
  - Add `apps/api/tests/test_architecture.py` (initially baselining current exceptions as an explicit allowlist that shrinks monotonically to empty by Phase 4).
  - Update `apps/web/eslint.config.mjs` with `no-restricted-imports` rules (initially scoped or warn-to-error per Phase 5-6).
- **Verify:**
  - `cd apps/api && uv run ruff check && uv run ruff format --check && uv run pytest`
  - `cd apps/web && npm run lint && npx next typegen && npx tsc --noEmit && npm test`
  - `python docs/technical-documentation/build.py --check`

### Phase 1: Extract Shared `ka_common` Package & Fix `evaluation/` / `checks/`

- **Scope:**
  - Initialize `uv` workspace at root `pyproject.toml` containing `packages/ka_common`, `apps/api`, and `evaluation` (or install `ka_common` cleanly).
  - Move `errors.py`, `time.py`, `pagination.py`, `logging.py`, `tracing.py`, `ApiClient`/`read_events`, and `memory_contract.py` into `packages/ka_common`.
  - Remove `pythonpath = ["../.."]` from `apps/api/pyproject.toml`.
  - Expose public `judge_merge()` in `indexing/resolve.py` and public `finish_upload()` in `documents/service.py` so `evaluation/check_decisions.py` and `apps/api/checks/document_state.py` drop private `_judge` / `_finish_upload` imports; organize `evaluation/` into `corpus/`, `datasets/`, `runners/`, `tests/`.
  - Wire `apps/api/checks/` syntax/import/unit smoke verification into CI so it cannot drift silently.
- **Verify:**
  - `cd apps/api && uv run ruff check && uv run pytest`
  - `uv run evaluation/check_documents.py && uv run evaluation/test_client.py && uv run evaluation/test_run.py && uv run evaluation/test_kg.py`

### Phase 2: Decouple `apps/mem0`, `apps/mem0-ui`, and `apps/ui-mcp` Out of `infra/` and `apps/api`

- **Scope:**
  - Move `infra/open-intelligent-ui/` -> `apps/ui-mcp/`.
  - Move `infra/mem0/dashboard/` + `Dockerfile.ui` -> `apps/mem0-ui/`.
  - Move `infra/mem0/*.py` + `Dockerfile` -> `apps/mem0/`, along with `personal_memory/{engine,runtime,internal}.py` from `apps/api`. Remove `[dependency-groups] memory` from `apps/api/pyproject.toml` and `FROM app` / `additional_contexts` / cross-service `compose.dev.yaml` bind mount on `mem0`. Both `apps/api` and `apps/mem0` consume `ka_common`.
  - Add contract verification covering Mem0 HTTP client (`apps/api`) against `apps/mem0` internal router schemas (`ka_common.memory_contract`).
- **Verify:**
  - `cd apps/api && uv run pytest`
  - `docker build` checks on `api`, `mem0`, `mem0-ui`, `ui-mcp` (and `infra/mem0` `check_memory.py` unit/isolated verification + `check_resources.mjs`).

### Phase 3: Backend Core & Infrastructure Layers + Composition Root

- **Scope:**
  - Create `knowledge_assistant/core/` (`settings.py`, `metrics.py`, `pricing.py`, `catalog_types.py`, `knowledge_schema.py`) and `knowledge_assistant/infra/` (`mongo/`, `neo4j/`, `redis/`, `storage/`, `llm/`, `embedding/`, `gotenberg/`, `mem0/`).
  - Replace module-level client singletons and `Settings()` instantiation with explicit `AppContainer` & `WorkerContainer` in `entrypoints/container.py`, guaranteeing `close()` on all Mongo, Neo4j, Redis, S3/boto3, httpx, and Mem0 clients plus background `TaskRegistry`.
  - Move `shared/catalog.py` -> `infra/mongo/catalog_repo.py`, `shared/rate_limit.py` -> `infra/redis/rate_limit.py`, `usage/totals.py` -> `infra/mongo/usage_repo.py`, `usage/tracker.py` -> `infra/llm/usage_tracker.py`, `documents/spreadsheets.py` -> `features/spreadsheets/{parser,formatter,evidence}.py`.
  - Eliminate `_http_client` cross-module import between `decisions.py` and `llm.py`.
- **Verify:**
  - `cd apps/api && uv run ruff check && uv run ruff format --check && uv run pytest` (migrating affected monkeypatches to inject fakes cleanly via container/factory).

### Phase 4: Backend Feature Vertical Slices & Cycle Elimination

- **Scope:**
  - Execute one feature at a time (leaf-to-root order):
    1. `identity` (merges `auth` + `users`; resolves `auth <-> users`)
    2. `spaces` (extracts 14 Cypher queries from `router.py` into `repo.py` + `service.py`)
    3. `documents` (extracts `repo.py` + `lifecycle_service.py`; resolves `documents <-> indexing` & `documents -> spreadsheets`)
    4. `indexing` + `maintenance` (splits `graph_store.py`, `extract.py`, `worker.py`)
    5. `retrieval` & `visualizations`
    6. `chatrooms` & `insights` (thin routers, `repo.py` + `service.py`)
    7. `conversations` (renames `chat/`, splits `tables.py` into planner/executor, splits `stream.py`, replaces `_background` with `TaskRegistry`, passes DI dependencies into LangGraph state/config)
  - Mirror `apps/api/tests/unit/<layer>/...` to match `src/`, remove all architecture-test allowlists, and verify zero cycles and zero router DB imports remain.
- **Verify:**
  - `apps/api/tests/test_architecture.py` passes with **zero allowlist exemptions**.
  - `cd apps/api && uv run ruff check && uv run ruff format --check && uv run pytest`

### Phase 5: Backend Typed Response Contracts & OpenAPI Parity

- **Scope:**
  - Add Pydantic `response_model` definitions on JSON FastAPI routes (matching existing response keys and types 1:1 without changing runtime payloads).
  - Export OpenAPI JSON cleanly in a deterministic CI check script without requiring live DBs (`create_app` using test/default config without network calls on startup).
  - Verify `postman/knowledge-assistant.postman_collection.json` path/method coverage against FastAPI route paths in a lightweight offline check.
- **Verify:**
  - Full `apps/api` suite + OpenAPI schema check + `postman` path parity check pass.

### Phase 6: Frontend Shared Foundation, Auth, Account & Memories Slices

- **Scope:**
  - Create `apps/web/src/shared/` (`api/client.ts`, `api/query-keys.ts`, `api/catalogs.ts`, `components/`, `domain/relations.ts`, `hooks/`, `lib/`, `routes.ts`, `types/common.ts`).
  - Update `apps/web/next.config.ts` `turbopack.resolveAlias["@jetbrains/websandbox"]` to `./src/shared/lib/generative-ui/sandbox.ts`.
  - Migrate `features/auth`, `features/account`, and `features/memories`; slim down `app/login/page.tsx` and `app/change-password/page.tsx` to thin wrappers.
- **Verify:**
  - `cd apps/web && npm run lint && npx next typegen && npx tsc --noEmit && npm test`

### Phase 7: Frontend Documents, Graph, Chat, Admin Slices + Final Boundary Lock + Docs Sync

- **Scope:**
  - Migrate `features/documents`, `features/graph`, `features/chat`, and `features/admin` using the `api.ts -> hooks.ts -> components/` split; decompose all >250 LOC UI god files (`knowledge-graph.tsx`, `graph-page.tsx`, `chatroom-view.tsx`, `document-dialog.tsx`, `users-page.tsx`, `chat-page.tsx`, `document-page.tsx`, `insights-page.tsx`, `message-item.tsx`, `upload-dialog.tsx`); replace `firstQuestions` Map with React Context and remove `useCompact()` duplicate.
  - Turn all `apps/web/eslint.config.mjs` boundary rules (`no-restricted-imports`, `query-keys` enforcement) to strict `error` with zero overrides.
  - Update all 44 `data-source` links in `docs/technical-documentation/sections/*.html`, update `docs/architecture.md`, `README.md`, `AGENTS.md`, rebuild `docs/technical-documentation/main.html`, and update `.github/workflows/ci.yml`.
- **Verify:**
  - `python docs/technical-documentation/build.py && python docs/technical-documentation/build.py --check`
  - `python docs/technical-documentation/test_build.py && python scripts/test_configure_env.py`
  - `uvx ruff@0.16.10 check . && uvx ruff@0.16.10 format --check .`
  - `cd apps/api && uv run pytest`
  - `cd apps/web && npm run lint && npx next typegen && npx tsc --noEmit && npm test`

---

## 9. AI-Agent and Human Auditability Standards

1. **Bounded Feature Auditability:** Inspecting or modifying any endpoint or screen should touch at most 4 predictable files (`schemas.py`/`types.ts` -> `repo.py`/`api.ts` -> `service.py`/`hooks.ts` -> `router.py`/component) totaling well under 800 LOC.
2. **Predictable File Vocabulary:** Every backend feature uses standardized module names (`schemas.py`, `repo.py`, `service.py`, `router.py`) and every frontend feature uses standardized names (`api.ts`, `hooks.ts`, `types.ts`, `lib/`, `components/`, `index.ts`).
3. **Zero Side Effects on Import:** Importing any Python or TypeScript module must never open sockets, parse `.env` files with missing required secrets outside entrypoints, or allocate background worker tasks.
4. **Zero Cross-Module Private Coupling:** Importing `_`-prefixed internals from another file, package, or test/check script is forbidden and blocked by AST checks.
5. **Workspace Hygiene:** Keep build/test outputs (`.work/`, `.pytest_cache/`, `.ruff_cache/`, `test-results/`) ignored by both `.gitignore` and root `.dockerignore`, and keep runnable checks wired into CI rather than unexecuted directories.
