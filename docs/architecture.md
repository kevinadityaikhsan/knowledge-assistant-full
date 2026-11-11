# Knowledge Assistant architecture

Knowledge Assistant answers work questions from shared Finance, HR and Marketing documents. MongoDB controls ownership and document eligibility; Neo4j supplies searchable evidence with page citations.

The [engineering guide](technical-documentation/main.html) explains execution paths. The [Postman collection](../postman/knowledge-assistant.postman_collection.json) defines the API contract, and [Compose](../compose.yaml) defines service versions and runtime configuration.

## 1. Product

Admins create accounts, review uploads and manage document availability. Users own private chats and upload proposals; every account can read shared knowledge in all three spaces. Department selects the initial chat space.

Chat supports document questions, catalog questions and personal-memory controls in English and Indonesian. Answers link to evidence and the knowledge graph. Admin insights collect coverage gaps, negative feedback and possible policy conflicts.

## 2. System

```text
Browser -> NGINX :3000 -> Next.js pages or FastAPI /api/*
FastAPI -> MongoDB, Neo4j, Redis, RustFS, Gotenberg, embedding, LiteLLM, Mem0
Worker  -> MongoDB, Neo4j, RustFS, embedding, LiteLLM
Mem0 UI :3002 -> Mem0 :8888 -> MongoDB, Qdrant, embedding, LiteLLM
MLflow -> Postgres, RustFS, LiteLLM
Prometheus -> API, worker, Mem0, embedding, cAdvisor
Grafana -> Prometheus
Superset -> Trino -> MongoDB and LiteLLM Postgres
Superset -> Postgres analytics views in LiteLLM, MLflow and Mem0
```

API and worker use one application image with separate commands. Mem0 extends that image with its memory dependency group; its infrastructure adapter and Next.js dashboard live in `infra/mem0`. The API talks to Mem0 through authenticated, owner-scoped HTTP operations.

Services without profiles form the application. The `observability` profile adds MLflow, Prometheus, Grafana and cAdvisor; `analytics` adds Trino and Superset. Management ports bind to loopback. The [README URL table](../README.md#local-urls) lists access details.

## 3. Data

| Store | Authority and persistent data |
|---|---|
| MongoDB | Accounts, hashed refresh tokens, private rooms/messages, document lifecycle, background markers, usage and conflicts |
| Neo4j | Documents, chunks, entity mentions and facts; full-text and vector indexes |
| RustFS | PDF objects and MLflow artifacts through S3 |
| Redis | Rate counters, duplicate-question guards and answer leases |
| Postgres | Separate LiteLLM, MLflow, Superset and Mem0 metadata databases |
| Qdrant | Owner-scoped saved-memory text, vectors and provenance |
| Mem0 `memory-data` volume | SQLite memory history and the BM25 encoder cache |

MongoDB is the document eligibility boundary. Searchable graph labels and PDF storage are separate representations; cross-store changes use durable repair markers. Retired document records and deleted-chat transcripts remain stored.

Backups include the databases, object store and both personal-memory volumes. Database initialization scripts run only on empty volumes; Mem0 metadata initialization applies schema migrations and seeds its first administrator once.

## 4. Documents

Uploads accept PDF, Word, Excel/CSV, PowerPoint and images, with a 20 MiB input limit and 100 pages after conversion. Gotenberg converts supported non-PDF formats; RustFS stores PDFs. Filename normalization identifies versions within a space.

An upload reservation is hidden until storage succeeds. Regular users have five pending-upload slots; admin uploads do not consume slots. Admin uploads queue directly, while ordinary uploads require review. A MongoDB unique index permits one queued or processing version per space/filename.

```text
uploading -> pending_review -> queued -> processing -> indexed <-> inactive
                 |                         |
              rejected                   failed -> queued
indexed/inactive -> replaced or deleted
```

The worker performs OCR, description, page-bound chunking, embeddings, entity/fact extraction, entity resolution, graph writes, starter questions and version/conflict review. Facts retain their quote and source page, and code validates them before storage. Optional enrichment failures do not discard otherwise valid document evidence.

Graph data is prepared as inactive before publication. Retrieval checks current MongoDB status as well as graph labels. A replacement requires the confirmed predecessor IDs and publishes before retiring those versions.

Activation uses monotonic search revisions. Failed graph synchronization leaves a repair marker. Retirement records the final status before graph/PDF cleanup; failures remain marked for worker maintenance. Unfinished upload reservations and orphan PDFs are reconciled after one hour.

The worker retries indexing up to three attempts and recovers claims whose heartbeat expires. Container init forwards stop signals and reaps child processes. It runs as one indexing worker; multiple workers require fenced claim ownership. Rebuilds require an empty indexing queue and prepare replacement knowledge before switching facts in one transaction.

Execution details: [document lifecycle](technical-documentation/main.html#documents), [indexing](technical-documentation/main.html#indexing), [consistency](technical-documentation/main.html#consistency).

## 5. Chat

A user has up to five active rooms. Each room enables at least one knowledge space and can narrow retrieval to up to five active documents. Room and message operations check ownership.

The request flow validates scope, obtains the room's Redis lease, saves the user message and analyzes intent. Jev classifies routing, language, safety and answer effort; uncertain decisions fall back to the analysis model. Unsafe or unrelated requests receive a guard reply. Memory commands use owner-scoped operations; catalog questions use indexed document descriptions.

Knowledge retrieval combines passage vectors, full-text hits, fact vectors and entity-linked passages. Document-scoped searches use exact similarity over the selected documents. Reciprocal Rank Fusion selects up to twelve source passages; MongoDB eligibility filters candidates before generation. Citations retain document ID, filename, page range and excerpt.

The API streams status, tokens, citations, errors and completion through SSE, with keepalives during idle periods. A renewable Redis lease prevents concurrent answers in one room. Cancellation preserves partial answer text and returned usage before releasing the lease. Saving an answer updates room usage and title; coverage and follow-up questions use its evidence.

Room memory contains a compact summary plus recent turns. Background folding preserves circumstances, constraints and open tasks while keeping prompt context bounded.

Saved personal memory is separate from document evidence. Mem0 learns durable user-stated facts through the `memory` model alias, reusing the Gemma embedding service and Qdrant BM25 scoring. Current requests override saved preferences; saved text cannot grant access or establish company policy.

The Saved memories page and chat provide listing, explicit saves, edits, forgetting, clearing and enable/disable controls. The save quota defaults to 100 per user and applies to new writes. Existing records remain visible and removable when that quota changes. Recall has a two-second wait budget and falls back to room context when unavailable.

The API persists learning jobs on source assistant messages in MongoDB. One Mem0 writer serializes SDK/SQLite operations, resumes interrupted jobs and permits two extraction attempts. Returned model usage is billed to the source answer and room. User revisions invalidate stale jobs after edits, forgetting or disabling memory.

Repeated facts merge provenance. Chat deletion retains saved memories by default; optional source-memory removal preserves facts also saved elsewhere. Forgetting removes active recall, while original transcripts and internal history remain stored. Mem0 runs one writer; multi-replica claims and shared history are [future work](future-work.md#multi-replica-coordination).

Execution details: [chat](technical-documentation/main.html#chat), [retrieval and evidence](technical-documentation/main.html#evidence).

## 6. Models

[LiteLLM configuration](../infra/litellm/config.yaml) defines task aliases. [Pricing](../apps/api/src/knowledge_assistant/usage/pricing.py) defines application billing for those aliases; missing upstream prices are also configured in LiteLLM. Both sources change together.

| Model | Work |
|---|---|
| TypeSafe `jev-1.14.0` | Probabilistic chat decisions and entity-merge judgments |
| OpenAI `gpt-6-luna` | Analysis fallback, OCR, descriptions, version/conflict review, coverage, titles and memory |
| OpenAI `gpt-6.1-terra` | Cited answers with routed effort, graph extraction, document questions and evaluation judging |
| EmbeddingGemma 2 | Shared 768-dimensional document/query embeddings on CPU |

Only LiteLLM holds provider credentials. API, worker, evaluation and MLflow use separate budgeted virtual keys. Callbacks record returned token usage, provider cache usage, cost and latency. Owners and admins can see usage fields.

The embedding service uses float32 weights, batches of eight and one encoder worker. Its bounded queue rejects excess requests with retry information. The API caches 1,024 query vectors and shares concurrent misses; failures remain retryable and cancelled waiters do not cancel shared inference.

Execution details: [models and accounting](technical-documentation/main.html#models).

## 7. Security

API startup requires a signing secret of at least 32 bytes. Access JWTs last 15 minutes; refresh sessions last seven days and rotate through an HttpOnly, SameSite=Strict cookie. Secure cookies require HTTPS. Every authenticated API request reloads the active account, uses its current role and checks the password timestamp. Password changes invalidate older access tokens and revoke renewable sessions. Concurrent refreshes cannot renew a revoked session.

Admin-created accounts must replace their temporary password before ordinary operations. Password changes require the current password except when setting a password from the matching temporary-password session. Conditional writes preserve an overlapping admin reset. Password hashing uses Argon2id on a dedicated executor; unknown accounts undergo dummy verification.

Shared knowledge is readable across departments. Unshared uploads are visible only to their owner and admins; foreign private records return 404. PDF links are short-lived, purpose-specific JWTs issued after a visibility check, and file serving checks current document state.

NGINX routes pages and API traffic on one origin, streams uploads/answers and permits 21 MiB requests for multipart overhead. Logs omit query strings and signed file tokens. Host frontend development uses the Next.js API rewrite.

Redis rate limits and the configured daily user cost budget protect application actions; LiteLLM virtual-key budgets apply independently. Secrets are generated into untracked `.env`; `.env.example` lists configuration fields.

Mem0 administration uses an independent account/session secret and an API key. Its internal owner routes require the service key, and admin mutations use the application coordinator. Providers and extraction rules are application-managed. Management services require private or authenticated access when deployed.

Execution details: [identity](technical-documentation/main.html#identity).

## 8. Observability and analytics

MLflow records application traces, golden-set evaluations and knowledge-graph evaluations in separate experiments. Online judges sample application traces; scheduled issue detection groups findings. The executor supports one active MLflow server with non-overlapping restarts. Version-pinned checkpoint behavior is tested offline; recovery retains the SDK's one-hour lookback.

Prometheus scrapes API, worker, Mem0, embedding and cAdvisor metrics. Grafana provisions dashboards and alerts from `infra/grafana`. Labels use bounded task/service values; user and document IDs belong in protected traces and logs.

Superset queries curated MongoDB fields and the PostgreSQL `analytics.spend` view through Trino. Direct PostgreSQL connections expose spend, MLflow experiment/run metrics and Mem0 request activity through the `analytics` schema. The `superset_ro` role can read these views but cannot read source tables or write data; Trino's PostgreSQL role also reads only analytics views. Message text, saved memories, credentials and authentication sessions are excluded from analytics. PostgreSQL binds port 5432 to loopback for local administration.

Readiness checks dependencies without model inference. Worker heartbeats identify abandoned document claims. Request IDs connect gateway and application logs.

Execution details: [operation](technical-documentation/main.html#operation).

## 9. Frontend

Next.js App Router, TanStack Query, shadcn/ui components and shared formatting helpers form the web interface. Page components live under `src/app`; feature components live under `src/components`; transport, authentication and domain types live under `src/lib`.

Authentication restores the session before protected reads. Query keys encode scope and pagination; mutations invalidate affected documents, graph evidence, citations and account data. Failed initial reads provide retry actions, and failed refreshes retain cached content. Later pages retain a route back when their contents disappear.

Account contains profile, quotas, usage and password changes. `/memories` manages saved personal memory. The shared desktop/phone account menu provides page navigation, theme selection and logout. Admin Insights filters positive and negative answer feedback by rating time and knowledge space without exposing account identity.

Chat SSE and upload progress remain separate transports with consistent session-error handling. The graph canvas uses sigma.js, while document/insight views use shared containers and controls. Components support keyboard interaction, narrow layouts and light/dark themes.

## 10. API

The application base path is `/api/v1`. Errors use `{"error": {"code", "message", "details"}}`; lists return items and pagination metadata. Errors before a chat stream starts are JSON; stream errors use SSE events. Usage fields are limited to owners and admins.

The Postman collection covers application endpoints and the separate Mem0 administration API. Endpoint changes update that contract alongside code. Mem0 authentication and application memory errors use the application envelope; upstream diagnostic handlers retain their native format.

## 11. Repository

| Path | Responsibility |
|---|---|
| `apps/api` | API, worker and application memory logic; Python dependencies, unit and integration tests |
| `apps/embedding` | Shared embedding encoder and its isolated check |
| `apps/web` | Main Next.js interface and Playwright tests |
| `infra` | Third-party service images, adapters, configuration, bootstrap and dashboards |
| `evaluation` | Sample corpus, golden sets, decision cases and evaluation runners |
| `postman` | API collection and environment templates |
| `docs/technical-documentation` | Engineering-guide chapters, diagrams, styles and generated HTML |
| `scripts` | Local settings generation and checks |

Python uses type hints, absolute imports and Ruff with a 100-character line limit and maximum complexity ten. Comments explain important behavior or constraints. Code and documentation describe the current system; pending proposals belong in `docs/future-work.md`.

## 12. Environments

`python scripts/configure_env.py` fills missing `.env` settings and generates secrets without replacing configured values. `LLM_MODE=live` calls providers through LiteLLM; `mock` uses canned responses. Provider keys are entered separately.

`docker compose up -d --build` starts application services. Observability and analytics use their profiles. Named volumes survive `docker compose down`; credentials must remain consistent with persisted data.

`compose.dev.yaml` mounts application sources into API, worker and Mem0. The API reloads; worker and Mem0 load source changes at process startup. Infrastructure adapters require image rebuilds. Stop NGINX and web before running the frontend development server on port 3000.

For an HTTPS tunnel, point it at NGINX, enable secure cookies and sign in through HTTPS. Domain/TLS automation and multi-replica coordination are deployment work in `docs/future-work.md`.

Size hosts from concurrent indexing, evaluation and analytics latency, anonymous memory and swap pressure. Database cache and JVM sizes are configured in `.env`. Containers use the host allocation; allocator/thread settings and shared inference avoid unnecessary per-process work.

## 13. Verification

The [README](../README.md#tests) and `AGENTS.md` list commands. Unit tests and browser fixtures run without paid model calls. Container checks exercise document lifecycle, hybrid memory CRUD, embedding cancellation and gateway routing using isolated data or stubs.

Integration tests, golden-set evaluation, decision checks, graph rebuilds and conflict review can use provider credits. Run these only with explicit authorization. Golden-set accounts disable cross-chat memory to isolate cases. MLflow records model configuration and measured scores for each evaluation run.
