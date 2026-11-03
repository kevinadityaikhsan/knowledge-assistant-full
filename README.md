# Knowledge Assistant

A department knowledge assistant. Users chat with shared knowledge spaces (Finance, HR, Marketing), and every answer cites the source document and page. Users propose documents, admins review them, and approved documents are converted, transcribed and indexed into a knowledge graph.

- **Knowledge graph with evidence:** every fact quotes the passage and page it comes from and passes checks in code; entities merge across documents and languages, judged by a model. Answers draw on vector, full-text, fact and entity-graph retrieval on Neo4j, merged with Reciprocal Rank Fusion.
- **Graph explorer:** a map of each space's documents and the entities they share; an entity in lanes, what points at it on the left and what it points at on the right; Roles and Rules tables of who approves what and of deadlines, limits and requirements; the chains of facts that connect two entities; search over entities and facts. Every fact carries its quote and a page link.
- **Streaming chat:** a LangGraph flow streamed over Server-Sent Events. Citations preview their passage and open the PDF at the cited page; the entities an answer names link to the graph; a chat can be limited to one document.
- **Ways in:** the start page offers questions the documents answer, each space at a glance and a fact worth knowing; every answer suggests what to ask next. The questions are written once per document in English and Indonesian and follow the language of the user's latest chat.
- **Document catalog:** questions about which documents exist, how many there are, or whether one covers a topic are answered from descriptions written at indexing, citing each document's first page.
- **Conversation memory:** follow-ups build on a rolling summary of earlier turns plus the latest ones, so the prompt stays bounded however long a chat runs. A small model titles each chat from its questions.
- **Two models, reasoning effort per question:** `gpt-6-luna` analyses each question and chooses how much `gpt-6.1-sol` reasons before it answers (`low`, `medium` or `high`). `gpt-6.1-sol` also extracts the knowledge graph's facts and writes the questions each document answers; `gpt-6-luna` transcribes pages, judges entity merges, reviews new versions and possible conflicts, checks how much of a question the documents covered, describes documents, and writes chat titles and memory summaries.
- **Indexing pipeline:** Office files and images → PDF (Gotenberg) → OCR → description → page-level chunks → embeddings (EmbeddingGemma 2) → entities and facts.
- **Governance:** admin review with a PDF preview, upload slots, versioned replacement with what changed between versions, documents switched between active and inactive, chatroom quotas, rate limits and daily cost caps.
- **Insights for admins:** questions the documents didn't cover, answers rated down with the reason, and possible conflicts between documents, found at indexing and judged by a model.
- **Documents:** documents grouped by status (processing, pending review, active, inactive and the archive), with drag-and-drop upload anywhere on the page; each document has a page with what it says, what changed and the questions it answers.
- **Phones and dark mode:** a tab bar and a chat drawer on phones, touch-sized controls, and light, dark or system themes.
- **Cost tracking:** token usage and cost in USD per answer, per document and per user, cache reads and writes included.
- **Evaluation:** a golden set scored in MLflow for cited pages, correctness, language, effort routing, latency and cost, comparing routed and fixed efforts; a knowledge-graph gold set scored for fact recall and precision, entity merges and structure.
- **Operations:** MLflow traces, a Prometheus + Grafana dashboard with alerts, and a Superset dashboard over Trino.

| Layer | Tools |
|---|---|
| Web | Next.js 16, React 19, TanStack Query, shadcn/ui, sigma.js |
| API and worker | FastAPI, LangGraph, LangChain, PyMongo (async), Neo4j |
| Models | OpenAI `gpt-6.1-sol` and `gpt-6-luna` through LiteLLM; EmbeddingGemma 2 on CPU |
| Data | MongoDB, Neo4j, RustFS (S3 API), Redis, Postgres |
| Operations | Docker Compose, MLflow, Prometheus, Grafana, cAdvisor, Trino, Superset |

## Quick start
Requirements: Docker with 8 GB of memory, Node.js 24, and [uv](https://docs.astral.sh/uv/) for the tests and the evaluation.

1. Copy `.env.example` to `.env` and fill in the empty secrets (`openssl rand -hex 32`).
   - `LITELLM_CONFIG=config.yaml` and `OPENAI_API_KEY` give real answers.
   - `LITELLM_CONFIG=config.mock.yaml` answers with canned responses and needs no API key.
2. Start the app services:
   ```sh
   docker compose up -d
   ```
   The first start downloads the embedding model (about 1.5 GB).
3. Start the web app, then open http://localhost:3000 and log in with `FIRST_ADMIN_EMAIL` and `FIRST_ADMIN_PASSWORD`:
   ```sh
   cd apps/web
   npm install
   npm run dev
   ```

Observability and analytics run in their own profiles. Restart `api` and `worker` afterwards so they send traces to MLflow:

```sh
docker compose --profile observability --profile analytics up -d
docker compose restart api worker
```

For API development, `docker compose -f compose.yaml -f compose.dev.yaml up -d` mounts the source and reloads the API on change.

## Local URLs

| Service | URL | Login |
|---|---|---|
| Web app | http://localhost:3000 | `FIRST_ADMIN_EMAIL` / `FIRST_ADMIN_PASSWORD` |
| API docs | http://localhost:8000/docs | – |
| Grafana | http://localhost:3001 | `admin` / `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | http://localhost:9090 | – |
| MLflow | http://localhost:5000 | – |
| Superset | http://localhost:8088/superset/dashboard/knowledge-assistant/ | `admin` / `SUPERSET_ADMIN_PASSWORD` |
| Trino | http://localhost:8080 | any user name |
| Neo4j Browser | http://localhost:7474 | `neo4j` / `NEO4J_PASSWORD` |
| RustFS console | http://localhost:9001/rustfs/console/ | `RUSTFS_ACCESS_KEY` / `RUSTFS_SECRET_KEY` |
| LiteLLM UI | http://localhost:4000/ui | `admin` / `LITELLM_MASTER_KEY` |

## Tests

```sh
cd apps/api
uv run pytest                  # unit tests
uv run pytest -m integration   # end to end, against the running stack
```

The end-to-end tests cover accounts, upload, review, indexing with the document's questions, a cited answer with the questions to ask next, a catalog answer, chat titles, a chat limited to one document, feedback and knowledge gaps, the graph's facts with their quotes and pages, replacement with what changed, a possible conflict between two documents, deletion, upload slots and the chatroom rules. They take about two and a half minutes.

## Evaluation

```sh
uv run evaluation/run.py                # routed effort, with the app and the observability profile up
uv run evaluation/run.py --effort high  # every answer at one effort: low, medium or high
uv run evaluation/run.py --reindex      # after a change to OCR, chunking or extraction
uv run evaluation/kg_eval.py            # the knowledge graph of the sample corpus
```

The runner indexes a sample corpus of 7 documents (26 pages; Word, PDF, PowerPoint and Excel; one in Indonesian), asks the 39 questions in `evaluation/golden.jsonl` through the API, and records the scores in the MLflow experiment `knowledge-assistant-evaluation`. Each answerable question is labelled with the effort it needs: 25 lookups (`low`), five of them with facts on two pages, and 10 hard questions (`medium` or `high`) that apply a rule to a case or chain rules across pages. `gpt-6.1-sol` judges correctness and language.

| Metric | Routed | Fixed `low` | Fixed `high` |
|---|---|---|---|
| Correctness | 1.00 | 1.00 | 1.00 |
| Correctness, hard questions | 1.00 | 1.00 | 1.00 |
| Cites the page that holds the facts | 1.00 | 1.00 | 1.00 |
| Citations to an expected document | 1.00 | 1.00 | 1.00 |
| Expected status (answered or refused) | 1.00 | 1.00 | 1.00 |
| Same language as the question | 1.00 | 1.00 | 1.00 |
| Router chose the labelled effort | 0.81 | – | – |
| Time to first token, lookups | 3.7 s | 3.5 s | 3.5 s |
| Time to first token, hard questions | 5.7 s | 4.1 s | 5.2 s |
| Time to first token, p90 | 6.1 s | 4.3 s | 5.0 s |
| Cost per answer, hard questions | USD 0.0029 | USD 0.0025 | USD 0.0032 |
| Cost per answer, mean | USD 0.0022 | USD 0.0021 | USD 0.0023 |

`kg_eval.py` scores the knowledge graph against `evaluation/kg_golden.json` and records the scores in the MLflow experiment `knowledge-assistant-kg`. `gpt-6.1-sol` judges the graph's facts against the source text each sample document is built from.

| Metric | Score |
|---|---|
| Gold facts the graph states (71) | 1.00 |
| Graph facts the transcribed documents support (128) | 1.00 |
| Names merged into one entity | 3 of 3 |
| Entities that link two documents | 3 of 3 |
| Look-alike names kept apart | 13 of the 13 pairs the graph holds |

## Repository

| Path | Content |
|---|---|
| `apps/web` | Next.js app |
| `apps/api` | API and indexing worker (one image, two commands) |
| `apps/embedding` | Embedding service |
| `evaluation/` | Sample corpus, golden set and MLflow evaluation runner |
| `infra/` | Configuration for LiteLLM, Grafana, Prometheus, MLflow, Trino, Superset and database init |
| `postman/` | API contract: every request with example responses |
| `docs/architecture.md` | Design, data model, security, observability, milestones |
