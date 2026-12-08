# Knowledge Assistant

A document knowledge assistant. Users chat with shared knowledge spaces, and answers grounded in documents cite their source and page. Users propose documents, admins review them, and approved documents are converted, transcribed and indexed into a knowledge graph.

- **Evidence and graph exploration:** hybrid retrieval combines meaning, words and extracted facts. Answers cite source pages, where the sentences that prove a claim are marked; the graph exposes shared entities, responsibilities, rules and connections with their supporting quotes.
- **Visual answers:** a visual agent draws a chart, table, list or calculator with CopilotKit's standard components, between the answer's first sentence and its details. The server fills its data from the answer's queries and checks it is honest before it renders. Jev identifies suitable questions, the per-answer Visualize option asks for a visual, and a follow-up message changes the latest one.
- **Streaming chat:** English and Indonesian answers, document-scoped conversations, catalog questions, starter questions and evidence-based follow-ups.
- **Personal memory:** room context stays within each chat; Mem0 saves durable preferences across chats using shared Gemma embeddings and Qdrant. The Saved memories page and chat provide inspect, edit, forget and disable controls. Chat deletion retains memories unless source-memory removal is selected.
- **Model routing:** Jev classifies intent, safety, language and reasoning effort, with an OpenAI fallback. LiteLLM supplies task aliases and budgets; one CPU embedding service serves document retrieval and personal memory.
- **Document governance:** PDF, Office and image uploads pass through conversion, OCR and graph indexing. Admin review, version confirmation, active/inactive states, quotas and recoverable cleanup control availability.
- **Insights and usage:** admins see how many people ask how much, how often answers cover it and which documents they rest on, and work through a list of missing information, poor ratings and possible policy conflicts, without who asked what. Owners and admins can inspect token usage, provider-cache usage, latency and cost.
- **Evaluation and operations:** golden-set and graph evaluations, MLflow traces with online judges and issue detection, Prometheus/Grafana monitoring, Superset analytics and a Mem0 administration dashboard.
- **Responsive interface:** shared controls and formatting, keyboard interaction, narrow-screen layouts and light/dark themes.

| Layer | Tools |
|---|---|
| Web | Next.js 16, React 19, TanStack Query, shadcn/ui, sigma.js |
| API and worker | FastAPI, LangGraph, LangChain, PyMongo (async), Neo4j |
| Models | OpenAI `gpt-6.1-terra` and `gpt-6-luna`, TypeSafe `jev-1.14.0`, through LiteLLM; EmbeddingGemma 2 on CPU |
| Data | MongoDB, Neo4j, RustFS (S3 API), Redis, Postgres |
| Personal memory | Mem0 OSS service and dashboard, Qdrant, shared EmbeddingGemma 2, SQLite history |
| Operations | Docker Compose, NGINX, MLflow, Prometheus, Grafana, cAdvisor, Trino, Superset |

## Where things are
| Folder | What it holds |
|---|---|
| `apps/web` | The website |
| `apps/api` | The server that answers questions, and the worker that reads documents |
| `apps/embedding` | The service that turns text into searchable meaning |
| `infra` | One folder of settings per service in `compose.yaml` |
| `evaluation` | Public test documents and the checks of answer quality |
| `docs` | [Architecture](docs/architecture.md), [the path from a document to an answer](docs/document-to-answer.md), [numbers](docs/numbers.md) and the engineering guide |

Inside `apps/api/src/knowledge_assistant`, a change goes where its subject lives:

| Subject | Folder |
|---|---|
| Understanding a question and writing its answer | `chat/` |
| Finding passages, and querying worksheets | `retrieval/`, `tables/` |
| Visual answers: the visual agent, surface checks and saved visuals | `visualizations/` |
| Uploaded files, their formats, versions and review | `documents/` |
| Reading a document into passages, facts and entities | `indexing/`, `knowledge/` |
| Accounts, sign-in and admin views | `auth/`, `users/`, `insights/` |
| Chats, knowledge spaces and saved memories | `chatrooms/`, `spaces/`, `personal_memory/` |
| Models, databases and other services | `clients/`, `decisions.py` |
| Costs and limits | `usage/` |
| Small helpers every folder may use | `shared/` |

## Quick start
Requirements: Docker, Python 3.13, Node.js 24, and [uv](https://docs.astral.sh/uv/) for the tests and the evaluation.

1. Create `.env` with generated passwords and keys:
   ```sh
   python scripts/configure_env.py
   ```
   - `OPENAI_API_KEY` and `TYPESAFE_API_KEY` give real answers.
   - `LLM_MODE=mock` answers with canned responses and needs no API key.
2. Start the app services, the web app included:
   ```sh
   docker compose up -d
   ```
   The first start downloads the embedding model (about 1.5 GB).
3. Open http://localhost:3000 and log in with `FIRST_ADMIN_EMAIL` and `FIRST_ADMIN_PASSWORD`.

NGINX serves this origin: pages and `/api/copilotkit` route to Next.js; `/api/v1/` routes to FastAPI. It streams answers and uploads, caps requests at 21 MiB (20 MiB files plus multipart overhead), and logs request IDs, status and timing without query strings or signed file tokens. `docker compose logs nginx` shows gateway traffic; `/_gateway/health` checks NGINX itself.

For a public HTTPS tunnel, point it at NGINX on port 3000 and set `COOKIE_SECURE=true` in `.env`, then run `docker compose up -d api`. Use the HTTPS URL for sign-in; plain local HTTP uses `COOKIE_SECURE=false`. Cloud TLS and domain setup are in [future work](docs/future-work.md#deployment).

For frontend work, stop the gateway and web containers and run the dev server:

```sh
docker compose stop nginx web
cd apps/web
npm install
npm run dev
```

Observability and analytics run in their own profiles. API and worker tracing connects automatically when MLflow is available:

```sh
docker compose --profile observability --profile analytics up -d
```

For API development, `docker compose -f compose.yaml -f compose.dev.yaml up -d` mounts the source and reloads the API on change.

## Local URLs

| Service | URL | Login |
|---|---|---|
| Web app (NGINX) | http://localhost:3000 | `FIRST_ADMIN_EMAIL` / `FIRST_ADMIN_PASSWORD` |
| API docs | http://localhost:8000/docs | – |
| PostgreSQL | `127.0.0.1:5432` | `knowledge` / `POSTGRES_PASSWORD` |
| Grafana | http://localhost:3001 | `admin` / `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | http://localhost:9090 | – |
| MLflow | http://localhost:5000 | – |
| Superset | http://localhost:8088/superset/dashboard/knowledge-assistant/ | `admin` / `SUPERSET_ADMIN_PASSWORD` |
| Trino | http://localhost:8080 | any user name |
| Neo4j Browser | http://localhost:7474 | `neo4j` / `NEO4J_PASSWORD` |
| Mem0 dashboard | http://localhost:3002 | `FIRST_ADMIN_EMAIL` / `MEM0_ADMIN_PASSWORD` |
| Mem0 REST docs | http://localhost:8888/docs | `MEM0_API_KEY` or Mem0 admin session |
| Qdrant dashboard | http://localhost:6333/dashboard | `QDRANT_API_KEY` |
| RustFS console | http://localhost:9001/rustfs/console/ | `RUSTFS_ACCESS_KEY` / `RUSTFS_SECRET_KEY` |
| LiteLLM UI | http://localhost:4000/ui | `admin` / `LITELLM_MASTER_KEY` |

Mem0 runs one memory writer and a separate Next.js dashboard. Qdrant serves its own dashboard. Mem0 administration, the Saved memories page and chat controls use the same saved records; the application manages providers and extraction rules. The dashboard's first admin password is seeded once; reset it with `docker compose exec -e EMAIL=<email> -e PASSWORD=<password> mem0 python scripts/reset_admin_password.py`.

Superset's SQL Lab provides **LiteLLM (PostgreSQL)**, **MLflow (PostgreSQL)** and **Mem0 (PostgreSQL)** connections. Select the `analytics` schema to browse spend, experiment/run metrics and request activity. The `superset_ro` role uses `POSTGRES_SUPERSET_READER_PASSWORD` and cannot read source tables or write data.

`MAX_SAVED_MEMORIES` defaults to 100 per user. Forgetting removes saved-memory recall; original chat text and Mem0's internal history remain stored.

## Tests

```sh
cd apps/api
uv run pytest                  # unit tests
uv run pytest -m integration   # end to end, against the running stack, with live models

cd apps/web
npx playwright install chromium
npm test                       # production build and browser tests with fixture API responses
```

From the repository root, `python scripts/test_configure_env.py` checks settings and `uv run evaluation/check_documents.py` the public corpus. The offline evaluation checks are `uv run evaluation/test_client.py`, `uv run evaluation/test_run.py` and `uv run evaluation/test_kg.py`. With the stack up, two checks run against isolated records and a model stub:

```sh
docker compose run --rm --no-deps -e LLM_MODE=mock -e PYTHONPATH=/verify/src -v "${PWD}/apps/api:/verify:ro" --entrypoint python api /verify/checks/document_state.py
docker compose run --rm --no-deps -e PYTHONPATH=/verify -v "${PWD}/apps/embedding:/verify:ro" --entrypoint python embedding /verify/checks/encoder.py
```

The end-to-end tests cover account and document lifecycles, cited and catalog answers, room scope, graph evidence, feedback, conflicts and quota rules.

`docker compose run --rm --no-deps -v "${PWD}/infra/mem0:/verify:ro" --entrypoint python mem0 /verify/check_memory.py` checks shared embeddings, mock extraction, hybrid search and CRUD in an isolated Qdrant collection. It makes no provider calls. The Mem0 image build checks concurrent dashboard session refresh.

MongoDB analytics checks verify projected views and denied source access with temporary canary records:

```sh
docker compose cp infra/mongodb/check_analytics.js mongodb:/tmp/check_analytics.js
docker compose exec -T mongodb mongosh --quiet /tmp/check_analytics.js
```

With observability and analytics running, `docker compose --profile analytics run --rm --no-deps -v "${PWD}/infra/superset:/verify:ro" --entrypoint python superset-init /verify/check_postgres.py` checks provisioned dataset SQL, database ownership, analytics reads, and denied source-table, write, temporary-table and cross-database access.

`docker compose exec -T postgres psql -X -q -U knowledge -d postgres -f - < infra/postgres/check_roles.sql` checks that each tool database belongs to its own role and admits no other role by default.

## Evaluation

```sh
uv run evaluation/run.py                # routed effort, with the app and the observability profile up
uv run evaluation/run.py --effort high  # every answer at one effort: low, medium or high
uv run evaluation/run.py --reindex      # delete and upload the public corpus
uv run evaluation/kg_eval.py            # the knowledge graph of the public corpus
node apps/web/scripts/evaluate-visualizations.mjs --live  # billable browser checks against Compose
```

`--reindex` deletes matching queued and indexed samples before upload. Processing samples must finish first; interruption can leave samples unavailable. Activate inactive samples before evaluation. The runner renews expired sessions during setup and prediction.

The runner creates the named spaces in `evaluation/corpus.json`, indexes its public source files and asks the questions in `evaluation/golden.jsonl` through the API. The corpus contains England school guidance, DOCX healthcare templates, attendance statistics in PDF/XLSX and a financial-report excerpt. The manifest records editions, licensing, checksums and physical page counts; [source notes](evaluation/README.md) describe attribution and evidence numbering. Indexing and judges make paid model calls; estimate the selected batch before running a full evaluation.

`kg_eval.py` scores graph fact recall, grounded precision, entity merges and cross-document links against `evaluation/kg_golden.json` in the `knowledge-assistant-kg` experiment. MLflow records the model configuration, scores, latency and cost for each run.

The browser evaluation uses `evaluation/visual_answers.json` to check grounded visual answers, selected-view edits, topic switching and unsupported requests at desktop and phone widths. It requires the public documents to be indexed. Results and screenshots stay in `.work/visualization-evaluation`; its chats are deleted and its dedicated account is disabled after the run.

`evaluation/decision_cases.json` holds labelled English and Indonesian cases for Jev's routing, language, effort, guard and entity identity. The check calls TypeSafe, billed to the API's LiteLLM key, and reports the decisions accepted, those left to `gpt-6-luna`, wrong accepted labels, merge results, latency and usage:

```sh
docker compose run --rm --no-deps -v "${PWD}/evaluation:/evaluation:ro" --entrypoint python api /evaluation/check_decisions.py --live
```

`evaluation/visual_agent_cases.json` holds labelled briefs for the visual agent: development cases the prompt is tuned on, held-out test cases on other worksheets and documents that only measure it, and regression cases. `check_visual_agent.py` runs each brief's SQL on its real worksheet table and reads its passages from the index, draws it with the app's own `draw()` and its correction round, and reports per case whether it was drawn, on the first surface, in a form its label allows, the refusals and the time taken. CopilotKit's guide, catalog and render tool come from `apps/web/tests`, which the generative UI browser test keeps current. `--dry` reads the evidence without a model, `--alias` and `--effort` try another model than the one `draw()` uses, and `--set`, `--case` and `--repeat` choose what runs; the drawn surfaces in the report can be rendered for review:

```sh
docker compose run --rm --no-deps -v "${PWD}/evaluation:/evaluation:ro" -v "${PWD}/apps/web/tests:/web-tests:ro" --entrypoint python api /evaluation/check_visual_agent.py --live --set test
```

`check_visual_answers.py` asks the questions of `evaluation/visual_answers.json` through the app's own chat graph, with retrieval, Jev's decisions, table queries and the visual agent, a follow-up after the answer it follows. It reports per case whether a visual was shown when one was expected, its form, whether it holds the case's items and periods and runs largest first where the case asks, whether the answer's sentence came before it, the facts the answer left out, any sentence it wrote twice, the visual agent's refusals, the prose around the visual and the time taken. The cases come in development, test and regression sets like the visual agent's; `--alias` answers with another alias than the loop's own, and `--effort` sets every answer's reasoning effort as a reader can:

```sh
docker compose run --rm --no-deps -v "${PWD}/evaluation:/evaluation:ro" -v "${PWD}/apps/web/tests:/web-tests:ro" --entrypoint python api /evaluation/check_visual_answers.py --live --set test
```

`check_suggestions.py` asks the first and the middle suggested question of every active document, in English and in Indonesian, through the running API as its own evaluation account. It reports how many are answered in full, cite their own document, are judged alike in both languages, record no knowledge gap and are answered in their own language, and the answer language an English question gets after an Indonesian answer. It deletes its chats and switches its account off afterwards. A run over 13 documents asks 54 questions for about USD 0.15:

```sh
docker compose run --rm --no-deps -v "${PWD}/evaluation:/evaluation:ro" --entrypoint python api /evaluation/check_suggestions.py --live
```

## Repository

| Path | Content |
|---|---|
| `apps/web` | Next.js app |
| `apps/api` | API and indexing worker (one image, two commands) |
| `apps/embedding` | Embedding service |
| `evaluation/` | Public document corpus and its checks, golden sets, Jev decision cases and MLflow evaluation runners |
| `infra/` | Service images, configuration, bootstrap scripts and dashboards |
| `scripts/` | `configure_env.py`: `.env` with generated passwords and keys |
| `postman/` | API contract and request/response examples |
| `docs/document-to-answer.md` | The path from an uploaded document to a cited answer, in diagrams |
| `docs/architecture.md` | System boundaries, data ownership and operational constraints |
| `docs/prompt-quality.md` | The standard every prompt change is reviewed against |
| `docs/validation.md` | What each feature promises, the checks that hold it and what is still unmeasured |
| `docs/future-work.md` | Deployment, capacity and coordination plans |
| `docs/plans/` | Feature plans too large for `future-work.md` |
| `docs/plans/simplification.md` | Parts that could do the same with fewer services, code or dependencies, each waiting for a decision |
| `docs/technical-documentation/` | Engineering guide to the execution paths: chapters, diagrams and styles assembled into `main.html` with `python docs/technical-documentation/build.py` |
