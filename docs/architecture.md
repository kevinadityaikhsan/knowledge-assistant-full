# Knowledge Assistant · Architecture

A department knowledge assistant. Users chat with three shared knowledge spaces (Finance, HR, Marketing), and answers grounded in documents cite their source document and page. Users propose documents, admins review them, and approved documents are indexed into a knowledge graph.

The frontend–backend contract is the Postman collection in `postman/`.

---

## 1. Product

### Accounts
- Admins create accounts: email, name, department (`finance` | `hr` | `marketing`), role (`user` | `admin`).
- The server generates a temporary password, shown once to the admin. At first login the user replaces it, entering the new password twice; the temporary password isn't asked again.
- Admins edit name, department and role, disable accounts, and reset passwords. Admins keep their own account active and admin.
- The first admin is created from environment variables at startup.

### Spaces
- Fixed set: `finance`, `hr`, `marketing`, defined in code.
- Every user reads every space and can propose documents to any space.
- Each space has a knowledge graph: the entities its documents are about and the facts they state, each fact with its quote and page. Users explore it as a map of its documents, entity by entity, as tables of who approves and handles what and of the deadlines, limits and requirements, and as the chains of facts that connect two entities.

### Chatrooms
- At most 5 active chatrooms per user. Deleting one (a soft delete) frees a slot.
- Each chatroom has one toggle per space. At least one is on; a new chatroom starts with the user's department on.
- Toggles can change at any time. Each answer records the spaces it used.
- The assistant answers work questions about the spaces. Other questions get a short refusal, without retrieval, and a request to override its instructions or reveal its internal instructions or credentials gets the guard's reply.
- Questions about the documents themselves (which exist, how many, whether one covers a topic) are answered from the document catalog.
- Answers come in the user's language (Indonesian or English) and cite sources as `[1]`, `[2]`. A citation opens the PDF in a viewer at the cited page.
- The assistant follows the conversation: a follow-up builds on earlier turns, including what the user said about themselves, such as their role or grade.
- Each chatroom is titled from its questions, and the title is refreshed as the chat goes on until the user renames it.
- A chatroom can be limited to chosen documents; it answers from them alone until the user lifts the limit.
- The start page offers what each space holds, a fact worth knowing and two questions the documents answer; an answer offers the questions to ask next, from the documents it cites. Both follow the language of the user's latest chat.
- Citations preview their passage, the entities an answer names link to the graph, and a thumbs-down asks what was wrong.

### Documents
- Upload formats: PDF; Word (DOC, DOCX); Excel (XLS, XLSX, CSV); PowerPoint (PPT, PPTX); images (PNG, JPG/JPEG). Maximum 20 MB, and 100 pages after conversion.
- Every upload is converted to PDF on upload. The PDF is the stored copy: OCR reads it, and the viewer shows it.
- Each user has 5 upload slots. An upload waiting for review takes a slot; approval, rejection or withdrawal by the uploader frees it.
- An admin's upload goes straight to indexing, unless a version of the same name is indexed, inactive or being indexed; then it waits for review.
- Same filename in the same space = a new version. Approving it replaces the current version, active or inactive; approval shows the documents that will be replaced and needs explicit confirmation of exactly those. One version of a name is indexed at a time.
- Before approving, admins open the PDF in the viewer next to its details: space, format, size, pages, uploader.
- Indexing writes a two-sentence description of each document. Its details show it, and the document catalog uses it.
- Indexing also writes the questions each document answers, in English and Indonesian; a new version records what changed since the version it replaces; and each new document is checked against the space's other active documents for statements that may contradict each other.
- Each document has a page: its description, what changed, the questions it answers, its facts by relation, its entities, the documents it shares entities with, its earlier versions and its history.
- Admins switch an indexed document between active and inactive. An inactive document stays indexed and its PDF stays viewable, but answers and the knowledge graph view leave it out.
- Admins see every document. A user sees the knowledge base (active and switched-off documents and their earlier versions) and their own uploads at every stage, each with its status, processing progress, uploader and dates; another user's upload that is pending, in progress, failed, rejected or deleted is not found. The documents page groups them by status, and each group opens as a full list.
- Records stay permanently (soft delete). The PDF is kept while the document is in review, queued, processing, indexed (active or inactive) or failed.

### Insights
- Admins review recent knowledge gaps and rated-down answers within the last 30 days, plus possible conflicts between active documents. Gap frequencies cover the newest 500 eligible answers; rated-down results are also capped at 500. Admins can dismiss or reopen conflicts.
- Questions are shown without who asked them.

### Usage and cost
- Token counts and cost in USD are recorded for every LLM call.
- Admins see everyone's usage. A user sees only their own: their chatrooms, their messages, the documents they uploaded, and their account totals.

---

## 2. System

```
Browser
  │  one origin: pages and /api/*
  ▼
web · Next.js (rewrites /api/* to the API)
  │
  ▼
api (FastAPI + LangGraph) ─┬─► gotenberg (Office files, images → PDF)
                           ├─► rustfs (PDF storage, S3 API)
                           ├─► mongodb (application data)
                           ├─► neo4j (graph, vector and full-text indexes)
                           ├─► redis (rate limits, locks, message guard)
                           ├─► embedding (EmbeddingGemma 2)
                           └─► litellm ─┬─► OpenAI API (gpt-6.1-terra, gpt-6-luna)
                                        └─► TypeSafe API (jev-1.14.0, System One)
worker (indexing) ─► rustfs · litellm · embedding · neo4j · mongodb
mlflow ◄─ traces from api and worker; evaluation runs
prometheus ◄─ /metrics from api, worker, embedding, cadvisor
grafana ─► prometheus (dashboard, alerts)
superset ─► trino ─► mongodb, postgres (litellm database)
postgres: litellm, mlflow, superset
```

| Service | Image | Role | Profile | Port |
|---|---|---|---|---|
| `web` | built from `apps/web` | Next.js production server (standalone build) | – | 127.0.0.1:3000 |
| `api` | built from `apps/api` | REST, auth, upload, chat (SSE) | – | 127.0.0.1:8000 |
| `worker` | same image as `api` | Document indexing | – | – |
| `embedding` | built from `apps/embedding` | Text embeddings | – | – |
| `litellm` | `litellm/litellm:v1.108.1` | LLM gateway | – | 127.0.0.1:4000 |
| `litellm-init` | `curlimages/curl:8.22.0` | Creates missing virtual keys, then exits | – | – |
| `mongodb` | `mongo:9.0.2` | Application data | – | 127.0.0.1:27017 |
| `neo4j` | `neo4j:2026.09.0-community` | Knowledge graph and search | – | 127.0.0.1:7474, 7687 |
| `rustfs` | `rustfs/rustfs:1.0.1` | PDF storage | – | 127.0.0.1:9001 (console) |
| `gotenberg` | `gotenberg/gotenberg:8.37.0` | Conversion to PDF (LibreOffice) | – | – |
| `postgres` | `postgres:18.6-alpine` | Databases for litellm, mlflow, superset | – | – |
| `redis` | `redis:8.10.2-alpine` | Counters and locks | – | – |
| `mlflow` | `ghcr.io/mlflow/mlflow:v3.18.0` + drivers | Tracing, evaluation, online judges, issue detection | `observability` | 127.0.0.1:5000 |
| `mlflow-init` | the `mlflow` image | Sets the judges, the issue-detection schedule and their gateway endpoints, then exits | `observability` | – |
| `prometheus` | `prom/prometheus:v3.15.0` | Metrics store | `observability` | 127.0.0.1:9090 |
| `grafana` | `grafana/grafana:13.2.3` | Metrics dashboard, alerts | `observability` | 127.0.0.1:3001 |
| `cadvisor` | `ghcr.io/google/cadvisor:v0.60.6` | Container CPU and memory | `observability` | – |
| `superset`, `superset-init` | `apache/superset:6.1.0` + drivers | Dashboards | `analytics` | 127.0.0.1:8088 |
| `trino` | `trinodb/trino:483` | SQL over MongoDB and Postgres | `analytics` | 127.0.0.1:8080 |

- `web` serves the production build of the web app; for frontend work, `npm run dev` takes its place (§12). The `api` starts once MongoDB, Neo4j, Redis, RustFS, the embedding service and Gotenberg are healthy, and `web` once the `api` is.
- One `compose.yaml`, compose project `knowledge-assistant`. The app services have no profile; `--profile observability` and `--profile analytics` add the rest. Compose names containers `knowledge-assistant-<service>-<n>`; commands address services by name (`docker compose logs api`).
- Every port binds to `127.0.0.1`.
- `api` and `worker` share one image and run different commands. Compose defines one instance of each. Chatroom-quota locks are local to the API process; worker claims use document status and heartbeat timestamps without ownership tokens.
- One Postgres with the databases `litellm`, `mlflow` and `superset`, plus a read-only role for Trino.
- Redis databases: `0` api (rate limits, locks, message guard), `1` superset. MongoDB is the source of truth; Redis holds counters, locks and caches.

---

## 3. Data

### 3.1 MongoDB
Database `knowledge`:

```
users          { _id, email (unique), password_hash, password_changed_at, must_change_password,
                 name, department, role, is_active, chatroom_count,
                 created_by, created_at, updated_at }

auth_sessions  { _id, user_id, token_hash, expires_at, created_at, revoked_at }

chatrooms      { _id, user_id, title, title_source: "auto" | "user", space_ids,
                 documents: [{ id, filename, space_id }],
                 memory: { summary, through },
                 usage: { input_tokens, output_tokens, cost_usd },
                 created_at, updated_at, last_message_at, deleted_at }

messages       { _id, chatroom_id, user_id, role: "user" | "assistant", content, created_at,
                 # assistant messages only:
                 status: "completed" | "refused" | "failed",
                 question, standalone, guarded, space_ids, language,
                 citations: [{ n, document_id, filename, page_start, page_end, chunk_id, snippet }],
                 suggestions: [question],
                 coverage: { level: "full" | "partial" | "none", missing },
                 usage: { input_tokens, output_tokens, cost_usd },
                 latency: { first_token_ms, total_ms },
                 reasoning_effort: "low" | "medium" | "high",
                 feedback: { rating: "up" | "down",
                             reason: "wrong" | "incomplete" | "outdated" | "off_topic", comment, at },
                 trace_id }

documents      { _id, space_id, filename, filename_key, source_format, size_bytes, page_count,
                 summary, language, questions: [{ en, id, entities }],
                 changes: { previous: { id, filename, indexed_at },
                            items: [{ kind, summary, before, after, page }], compared_at },
                 status, status_history: [{ status, at, by: { user_id, name }, note }],
                 uploaded_by: { user_id, name }, uploaded_at, upload_started_at,
                 reviewed_by: { user_id, name }, reviewed_at, review_note,
                 replaced_by, replaced_at, replacement_ids,
                 search_revision, search_sync_pending,
                 processing: { stage, progress: { done, total }, attempts, queued_at,
                               started_at, heartbeat_at, finished_at, duration_ms, error,
                               stages: [{ name, attempt, started_at, duration_ms, error,
                                          input_tokens, output_tokens, cost_usd }] },
                 usage: { input_tokens, output_tokens, cost_usd },
                 knowledge: { entities, facts, merged, rejected },
                 cleanup_pending, cleanup_entities, deleted_at, deleted_by: { user_id, name } }

conflicts      { _id, key (unique), space_id, entity: { id, name }, predicate,
                 statements: [{ statement, quote, document_id, filename, page }],
                 document_ids, explanation, status: "open" | "dismissed", found_at,
                 reviewed_by, reviewed_at }
```

- **Soft delete:** `chatrooms.deleted_at` and the `deleted` document status. Messages stay with their chatroom for audit and usage totals.
- **`filename_key`:** the filename without its extension, lower-cased, with whitespace collapsed. Same-name matching is per space, so `Policy.docx` is a new version of `Policy.pdf`.
- **Chat memory and titles:** `memory.summary` covers the messages up to the one created at `memory.through` (§5.5). `title_source` is `user` once the user names the chatroom (§5.6).
- **`summary`:** the document's description, written at indexing (§4.4). **`questions`**, **`language`** and **`changes`**: §4.10 and §4.7.
- **Answers:** `question` is the question as typed and `standalone` as the analysis rewrote it; `guarded` marks a reply the message guard wrote (§5.1). `suggestions` and `coverage`: §5.10.
- **`chatrooms.documents`:** the documents a chatroom is limited to, empty for the whole of its spaces (§5.3).
- **`conflicts`:** possible contradictions between two documents' statements (§4.10); `key` is a hash of both statements with their documents.
- **Chatroom quota:** creation counts the user's active chatrooms and inserts only below 5, and deletion sets `deleted_at` only on an active chatroom. Both run under a per-user lock in the api process, so two tabs can't both take the last slot, and both then set `chatroom_count` to the actual active count, which `/me` shows.
- **Versions in flight:** `replacement_ids` are the versions an approval confirmed this one replaces (§4.3). `search_revision` and `search_sync_pending` order activation changes and mark one the graph hasn't applied yet (§4.8). `cleanup_entities` are the entities a graph removal touched, kept until they are recomputed (§4.7).
- **Upload slots:** the user's documents in `pending_review`, counted on upload.
- **Usage:**
  - Token counts come from the provider through LiteLLM; output tokens include reasoning tokens.
  - `cost_usd` is priced per call from the tokens, with cache reads and writes at their own prices (§6.1), and rounded once a request's or stage's total is summed.
  - An answer writes `messages.usage` and `$inc`s `chatrooms.usage`.
  - An indexing stage writes its entry in `documents.processing.stages` and `$inc`s `documents.usage`.
- **Visibility:** usage fields (and the token and cost fields inside `processing.stages`) are returned to the owner and to admins. `trace_id` stays internal; it links a message to its MLflow trace.
- **Daily user cost:** the sum of the user's `messages.usage.cost_usd` since 00:00 Asia/Jakarta, deleted chatrooms included.
- **Timestamps:** UTC, truncated to milliseconds (MongoDB's precision), so a returned value matches the stored one.

Indexes:
- `users.email` (unique)
- `auth_sessions.token_hash` (unique), `auth_sessions.expires_at` (TTL)
- `chatrooms (user_id, deleted_at, updated_at)`
- `messages (chatroom_id, created_at, _id)`, `messages (user_id, created_at)`
- `documents (space_id, filename_key, status)`, `documents (status, processing.queued_at)`, `documents (uploaded_by.user_id, status)`
- `documents (space_id, filename_key)` unique among `queued` and `processing` documents (`one_indexing_version`): one version of a name is indexed at a time
- `conflicts.key` (unique), `conflicts (space_id, status)`

### 3.2 RustFS
One bucket, `knowledge-assistant`:

```
documents/<document_id>.pdf    the converted PDF, read by OCR and shown in the viewer
mlflow/                        MLflow artifacts
```

### 3.3 Neo4j

```
(:Document {id, space_id, filename, search_revision})
(:Chunk {id, space_id, document_id, filename, page_start, page_end, section, text, embedding})-[:PART_OF]->(:Document)
(:Entity {id, space_id, name, type, aliases, keys, alias_text, document_ids, embedding})
(:Chunk)-[:MENTIONS {name, surface, aliases, type, description}]->(:Entity)
(:Fact {id, space_id, document_id, chunk_id, predicate, value, condition, statement, quote, embedding})
(:Chunk)-[:STATES]->(:Fact)-[:SUBJECT]->(:Entity)
(:Fact)-[:OBJECT]->(:Entity)
```

- A chunk lies within one page: `page_start` equals `page_end`.
- An inactive document's chunks carry the label `InactiveChunk` instead of `Chunk`, and its facts `InactiveFact` instead of `Fact` (§4.8). `Document.search_revision` is the last activation change the labels apply.
- Entities, facts and their checks: §4.6.
- Schema, created by the api at startup:
  - unique `Document.id`, `Chunk.id`, `Entity.id`, `Fact.id`;
  - indexes on `Chunk.document_id`, `InactiveChunk.document_id`, `InactiveChunk.id`, `Entity.space_id`, `Fact.document_id` and `InactiveFact.document_id`;
  - vector indexes on `Chunk.embedding`, `Entity.embedding` and `Fact.embedding` (768 dims, cosine) with `space_id` as a filter property (`WITH [c.space_id]`, Cypher 25);
  - full-text indexes `chunk_text` on `Chunk.text`, `entity_names` on `Entity.name` and `Entity.alias_text`, and `fact_text` on `Fact.statement` and `Fact.value`.
- Space filtering happens inside the vector index: `SEARCH c IN (VECTOR INDEX ... WHERE c.space_id IN $space_ids LIMIT $k)`.

---

## 4. Documents

### 4.1 Status

| From | Event | To |
|---|---|---|
| – | User upload, or admin upload with a same-name version indexed, inactive, queued or processing | `pending_review` |
| – | Admin upload, no same-name version | `queued` |
| `pending_review` | Approve | `queued` |
| `pending_review` | Reject (note required) | `rejected` |
| `pending_review` | Withdrawn by the uploader | `deleted` |
| `queued` | Worker claims it | `processing` |
| `processing` | Success | `indexed` |
| `indexed` | Admin deactivates | `inactive` |
| `inactive` | Admin activates | `indexed` |
| `processing` | Failure, attempts left | `queued` |
| `processing` | Third failed attempt | `failed` |
| `processing` | A version it replaces wasn't confirmed | `pending_review` |
| `failed` | Retry (3 new attempts) | `queued` |
| `indexed`, `inactive` | A newer same-name version is indexed | `replaced` |
| `pending_review`, `queued`, `indexed`, `inactive`, `failed` | Admin delete | `deleted` |

Deletion waits until processing ends. Every change is a conditional update on the current status, so concurrent actions resolve to one outcome (409 `INVALID_STATE` for the other). One version of a name is `queued` or `processing` at a time (`one_indexing_version`, §3.1): queuing another returns 409 `DOCUMENT_VERSION_IN_PROGRESS`.

### 4.2 Upload (api)
1. A regular user with 5 uploads in `pending_review` gets 409 `UPLOAD_SLOTS_FULL`.
2. Read up to 20 MB; larger → 413 `FILE_TOO_LARGE`.
3. Check the extension against the file content (415 `UNSUPPORTED_FILE_TYPE`):
   - PDF, PNG, JPEG: their magic bytes;
   - DOCX, XLSX, PPTX: ZIP;
   - DOC, XLS, PPT: OLE;
   - CSV: UTF-8 text.
4. Non-PDF: convert with Gotenberg within the request (60 s timeout). Spreadsheets (CSV, XLS, XLSX) convert with one page per sheet (`singlePageSheets`), so wide sheets keep whole rows. Failure → 422 `CONVERSION_FAILED`.
5. Count pages. More than 100 → 422 `TOO_MANY_PAGES`.
6. Store `documents/<id>.pdf`, insert the record, and return it with `would_replace`: the same-name documents in that space that are `indexed` or `inactive`. An admin upload that loses the race for the indexing slot to a same-name upload waits in `pending_review` instead.

Upload slots are counted before conversion, so simultaneous uploads by one user can pass the check together.

### 4.3 Review (admin)
- The review list opens each document's details and its PDF in the viewer.
- **Approve:** when `would_replace` is not empty, it requires `replace_confirmed: true` and `replacement_ids` holding the ids of those documents; otherwise 409 `REPLACE_CONFIRMATION_REQUIRED` with the documents in `details.replaces`, so a version that appeared since the review needs confirming too. The document becomes `queued` and keeps the confirmed ids in `replacement_ids`.
- **Reject:** note required. The document becomes `rejected` and its PDF is removed.
- The response to an admin's own same-name upload shows the document that would be replaced.

### 4.4 Indexing (worker)
The queue is the set of documents with status `queued`. A worker claims the oldest one atomically:

```python
document = await documents.find_one_and_update(
    {"status": "queued", "deleted_at": None},
    {"$set": {"status": "processing", "processing.started_at": now(),
              "processing.heartbeat_at": now()},
     "$inc": {"processing.attempts": 1},
     "$push": {"status_history": history("processing")}},
    sort=[("processing.queued_at", 1)],
    return_document=ReturnDocument.AFTER,
)
```

- Each worker handles one document at a time and polls every 3 seconds when idle. Claims are atomic; heartbeat timestamps identify abandoned work. Claims have no ownership token to fence writes from a reassigned worker.
- While it indexes a document, the worker sets `processing.heartbeat_at` every 30 seconds.
- On start and then every minute between documents, maintenance:
  - moves a `processing` document whose heartbeat is over 2 minutes old back to `queued`, or to `failed` after its third attempt;
  - finishes the removal that a retired document left `cleanup_pending`, and recomputes the entities a removal left in `cleanup_entities` (§4.7);
  - applies the activation changes still marked `search_sync_pending` (§4.8);
  - retires, as `replaced`, an older version of a name that a newer `indexed` or `inactive` version confirmed in its `replacement_ids` and left behind.
- Maintenance runs between documents, so a long indexing job delays it.
- On start, the worker writes missing questions for active and inactive documents from their facts. Descriptions are generated during indexing.
- A failed attempt re-queues the document; the third sets `failed`. Both apply only while the document is still `processing`. Each attempt first removes graph data left by an earlier one.
- Before its first model call and again before `finalize`, the worker checks that every `indexed` or `inactive` version of the name is in `replacement_ids`. One that isn't sends the document back to `pending_review` with its attempts reset, for an admin to confirm.
- LLM calls run up to 8 at a time per stage (`LLM_CONCURRENCY`); the first failed call cancels the stage's other calls and waits for them to stop before the stage fails. LiteLLM retries 429 and 5xx responses.

| Stage | Work | Progress unit |
|---|---|---|
| `ocr` | Split the PDF into pages in memory (pypdf). Send each page inline to the `ocr` alias, which returns Markdown | pages |
| `summarize` | The `summarize` alias describes the document in two sentences from the opening of every page: 8,000 characters shared out among the pages, and at least 300 of each | – |
| `chunk` | Split each page into chunks (§4.5) | – |
| `embed` | Embedding service, batches of 8 | chunks |
| `extract` | Per chunk, the `extract` alias returns entities and facts as structured output (§4.6) | chunks |
| `merge` | Check each chunk's extraction, group mentions by identity, merge them with the space's entities (Jev's `merge` task), and embed entities and facts (§4.6) | – |
| `write` | Neo4j: Document and Chunks, then one transaction for entities, mentions and facts, all unpublished (`InactiveChunk`, `InactiveFact`); the entities it touched are recomputed | – |
| `suggest` | The `suggest` alias writes the questions the document answers, in English and Indonesian, from its facts (§4.10) | – |
| `compare` | A new version only: what changed since the version it replaces (§4.7) | – |
| `conflicts` | The document's statements that may contradict the space's other active documents, leaving out the versions it replaces (§4.10) | – |
| `finalize` | Publish the graph data (`Chunk`, `Fact`) in one transaction; set status `indexed`; replace older versions (§4.7) | – |

- Each stage records its attempt, start, duration, tokens and cost in `processing.stages`; a stage that fails records its error and what its finished calls spent.
- Search and the graph view see a document's chunks and facts only once `finalize` publishes them; `conflicts` checks the new document's unpublished facts against the space's published ones.
- `suggest`, `compare` and `conflicts` never fail the indexing: a failed stage keeps its entry with the error and what it spent, its result stays unset, and the worker's start writes missing questions.
- `processing.stage` and `processing.progress` drive the progress display. Queue position = the number of older `queued` documents, computed on read.

### 4.5 Chunking
1. Each page's Markdown is split on its own, so every chunk cites exactly one page.
2. LangChain's `RecursiveCharacterTextSplitter`:
   - Markdown-aware separators: headings, paragraphs, lines, sentences;
   - `chunk_size` 3,000 characters, `chunk_overlap` 400, `add_start_index=True`.

   A page shorter than 3,000 characters is one chunk.
3. `section` is the heading that opens the chunk, or the nearest one above it, which may sit on an earlier page.
4. Embedded as `title: <filename> · <section> | text: <chunk>`.

Chunk size and overlap are constants in `indexing/chunking.py`; the evaluation set checks retrieval quality (§8.1).

### 4.6 Knowledge graph
The graph holds what each document states: entities, and facts about them, each fact tied to the chunk and page it comes from.

1. **Extraction** (`extract` alias, one structured call per chunk). The prompt carries the document's title, its description (§4.4) and the chunk's section.
   - Entities: the name as the passage writes it, in full and in the singular; the text as written (`surface`); aliases the passage gives, such as an abbreviation or a translation; a type (`role`, `department`, `process`, `policy`, `form`, `system`, `document` or `concept`); and one sentence on what the passage says about it. Amounts, dates, times, durations, colour codes and ratios are values of facts, never entities, and the document itself is never an entity.
   - Facts: a subject, a predicate, an object entity or a value, a condition, a one-sentence statement, and a quote copied from the passage. In a table, each cell is one fact, and its row and column headers make the condition.

   | Predicate | Fact |
   |---|---|
   | `approves`, `responsible_for` | A role or department approves, does or owns something |
   | `requires`, `uses`, `applies_to`, `part_of`, `related_to` | A link between two entities |
   | `has_limit`, `has_deadline`, `has_value` | A value of the subject, in `value` |
   | `defined_as` | What a term means |
2. **Checks in code** keep what the chunk shows. Text is compared without case, Markdown or table markup.
   - An entity's text or name appears in the chunk.
   - A fact's quote appears in the chunk; every number in its value appears in the quote, and every number in its condition in the chunk, since a table cell's condition comes from its headers. Numbers compare as written, sign and decimal and thousands separators included, so "1.5 days" never matches "15 days".
   - A fact's subject and object are extracted entities; a fact without an object states a value.
   - `approves` and `responsible_for` take a role or department as subject; any other subject makes the fact `related_to`.
   - An entity named like the document itself is dropped.

   `documents.knowledge` records the entities and facts a document added, how many of its entities joined others, and what the checks set aside, by reason.
3. **Identity.** A document's mentions group by an identity key: the form or document code when the name carries exactly one (`EC-01` in "Expense Claim Form (EC-01)"), otherwise the name without case, punctuation, articles or the plural of its last word. Entity id = `ent_` + SHA-1 of `<space_id>:<key>` (16 hex characters).
4. **Merging.** A group joins the space's entity that shares a key of its name or aliases. Names that only look alike go to Jev's `merge` task (§6.1): each group is paired with its three nearest names of the same type, in the document and in the space, at an embedding similarity of 0.78 or more; each pair is one yes-or-no question, up to 40 to a call, and a pair merges when Jev answers yes with a probability of 0.95 or more. A failed call fails the stage, and the attempt is retried. Names whose codes or numbers differ ("form PC-01" and "form PC-02", "Edisi 10" and "Edisi 12") never pair. The judge merges translations, abbreviations and other wordings of one name; it keeps apart parts and wholes, before and after, versions, roles that share a word, and forms that may be different ones, and it answers different when unsure. Similarity alone doesn't decide, since opposites ("laba bersih sebelum pajak" and "laba bersih setelah pajak") score as high as translations.
5. **Entities follow their mentions.** An entity stores no text of its own. Its name (the most frequent), type (the most common), aliases, keys and documents come from the mentions that current chunks make of it, recomputed whenever a document is written or removed; its embedding encodes the name and aliases. An entity no chunk mentions is deleted.
6. **Rebuild.** `python -m knowledge_assistant.indexing.rebuild [--space ID]`, run in the worker container, refuses to start while documents are queued or processing. It re-extracts every active and inactive document from its stored chunks, oldest first, without OCR, and switches each document's facts and mentions in one transaction, keeping its chunks active or inactive as they are; preparation or transaction failure preserves its prior facts. It then writes each document's questions again from its new facts. Every review batch must return one verdict per pair before persistence. Replacement writes complete before removing reviewed, noncontradictory open keys. Failed, incomplete and unreviewed checks retain existing findings; dismissed and newly created findings stay.

### 4.7 Replace and delete
- **Replace:** the new version is fully indexed, published and set `indexed` first. Then, in `finalize`, every other `indexed` or `inactive` document with the same space and `filename_key` becomes `replaced`, gets `replaced_by`, and has its graph data removed and its PDF deleted. A failed new version leaves the indexed one in place, and a replacement interrupted after the new version became `indexed` is finished by the worker's maintenance (§4.4).
- **What changed:** before `finalize`, the `compare` stage splits both versions' chunks into sentences without Markdown and finds the runs of sentences whose wording differs, with the new version's page. The `review` alias reads those passages, at most 40, and keeps the changes in meaning (a rule, amount, deadline, role, form or step added, removed or changed), each with a one-sentence summary and the exact words of both versions; a change whose words aren't in its passage is dropped. Wording that doesn't differ needs no call. `documents.changes` stores the result with the previous version, and a document lists the versions it replaced as `previous_versions`.
- **Delete (admin) and withdrawal (uploader):** status `deleted`, then graph data removed and PDF deleted.
- **Stored uploads.** The API acknowledges a hidden `uploading` reservation in MongoDB before storing a PDF. Only that reservation can publish the review/queue state after storage succeeds. Hourly reconciliation expires reservations older than one hour to `deleted`, preventing a late request from publishing them, and removes old PDFs that lack a live reservation or a PDF-serving document. Cleanup remains repeatable if storage completes late or deletion fails.
- **Retiring** (replace, delete, withdrawal, rejection) sets the final status with `cleanup_pending` in one conditional update, then removes the graph data and the PDF, both safe to repeat, and clears the flag. Mention changes and metadata validation share entity write locks. Metadata updates require the same contributing relationship IDs as their snapshot; a changed snapshot leaves repair pending. Orphan deletion rechecks mentions and cannot detach concurrent graph links. A removal that fails is logged and left flagged for the worker's maintenance; the request still succeeds.
- **Removing graph data:**
  - record the entities the document's chunks mention in `cleanup_entities`;
  - delete the document's facts, its chunks (`Chunk` or `InactiveChunk`) with their mentions, and its Document node;
  - recompute those entities (§4.6), delete those no chunk mentions any more, and take them out of `cleanup_entities`. A recompute that fails stays recorded, and the worker's maintenance runs it again.
- Old messages keep their citations. Opening a citation to a replaced or deleted document returns 410, with `replaced_by` when there is one.

### 4.8 Active and inactive
- An admin deactivates an `indexed` document (`POST /documents/{id}/deactivate`) and activates it again (`POST /documents/{id}/activate`). The web app labels `indexed` as Active.
- The status changes first, with `search_revision` incremented and `search_sync_pending` set. Answers, the catalog, suggestions and the graph view filter on the status (§5.3, §5.9), so they leave an inactive document out at once.
- Then one Neo4j transaction, locked on the Document node, relabels the document's chunks from `Chunk` to `InactiveChunk` and its facts from `Fact` to `InactiveFact`, or back, unless a newer revision already applied, and records the revision; the pending mark clears if the status and revision still match. The indexes cover `Chunk` and `Fact` only.
- A relabel that fails returns 503 `SEARCH_SYNC_PENDING`; the status stays saved, and the worker's maintenance applies the relabel.
- The PDF stays: the viewer and old citations open it.

### 4.9 Lists
`GET /documents` filters by space, file name, own uploads and status; `status` can repeat. Each status lists in the order it is worked through:

| Status | Order |
|---|---|
| `pending_review` | Upload time, oldest first |
| `queued`, `processing` | Queue time, oldest first |
| `indexed`, `inactive` | Indexing time, newest first |
| `failed` | Last attempt, newest first |
| `rejected`, `replaced`, `deleted` | Review, replacement or deletion time, newest first |

Statuses with different orders, and no status filter (every document the user may see except deleted ones), list by upload time, newest first.

### 4.10 Questions and conflicts
- **Questions.** The `suggest` alias reads up to 60 of the document's facts, those that state a rule (`approves`, `requires`, `responsible_for`, `has_deadline`, `has_limit`, `applies_to`, `uses`, `defined_as`) first, and writes up to 8 questions an employee would ask, one for every three facts and at least 2. Each is answered in full by one or two facts, which it names, and comes in English and in Indonesian; it also names the language of the facts. Code keeps the questions that end in a question mark in both languages, name real facts and don't repeat, and stores each with the entities its facts are about (`documents.questions`, `documents.language`). The chat start page, the next questions after an answer (§5.10), an entity's panel and the document page show them in the language of the user's latest chat.
- **Conflicts.** Candidates pair a fact of one active document with a fact of another that has the same relation, for the relations that state a rule (`approves`, `requires`, `responsible_for`, `has_deadline`, `has_limit`, `applies_to`, `defined_as`; values from tables differ between documents by design): facts about the same entity, and facts whose statements are close in meaning (cosine 0.85 or more among each fact's 6 nearest, from the `fact_embedding` index), which catches the same rule about differently named entities, such as "claims" and "expense claims". The `review` alias judges 15 pairs per call: `contradict` when both describe the same situation but set a different amount, deadline, approver, requirement or condition; `consistent` when they agree or one adds detail; `unrelated` when they cover different cases. It answers consistent when unsure. Contradictions are stored in `conflicts` with the judge's explanation, keyed by both statements, so a conflict found again keeps its status and a dismissed one stays dismissed. The list shows a conflict only while both documents are active.
- Indexing checks a new document against the others (§4.4). `python -m knowledge_assistant.indexing.conflicts [--space ID]`, in the worker container, checks heuristic candidates within a space. Each of the shared-entity and similar-statement queries returns at most 120 pairs before deduplication; the command does not cover every possible pair.

---

## 5. Chat

### 5.1 Request flow: `POST /chatrooms/{id}/messages`
The body is `{"content", "reasoning_effort"}`; `reasoning_effort` (`low` | `medium` | `high`) is optional and sets the effort of the answer (§5.2).

1. Auth, ownership, rate limit, daily cost cap. A Redis lock allows one answer at a time per chatroom; a second request gets 409 `MESSAGE_IN_PROGRESS`. The lock holds a random token and lives 60 s; the answer extends it every 20 s while it runs, and extending or releasing it checks the token, so an answer never touches a lock it lost. An extension that fails, or finds the lock lost, stops the answer, which is saved as failed. The lock is released when the answer is saved, or when saving fails.
2. Load the conversation memory (§5.5), then save the user message.
3. **Message guard**, before any LLM call:
   - the text is 1–2,000 characters and contains letters or digits;
   - the same text 3 times within 10 minutes in one chatroom → canned reply with status `refused`, marked `guarded`.
4. Stream the graph inside an MLflow root span (§8.1) with `graph.astream(stream_mode=["custom", "messages", "values"])`:
   - nodes emit `status` events through `get_stream_writer()`;
   - `token` events come from the `generate` node's LLM stream and from `refuse`;
   - the final state gives the status, sources, language and reasoning effort;
   - a chat title, when one is due, is written alongside (§5.6).
5. After the stream, shielded from cancellation, so an answer cut off by a disconnecting client is still saved:
   - drop `[n]` markers that point to no source;
   - save the assistant message with the question as typed and as rewritten, citations, the questions to ask next (§5.10), usage, latency, reasoning effort and `trace_id`;
   - `$inc` the chatroom's usage;
   - set the written title, waiting up to 5 s for it; a chatroom still titled "New chat" without one takes its first question. The title changes only while `title_source` is `auto` and the title is the one the answer started with, so a rename during the answer stands;
   - release the lock.
6. In the background: fold older turns into the memory summary (§5.5), and for a completed answer record how much of the question the documents covered (§5.10).

Usage is collected by one `UsageTracker` (a LangChain callback handler) per answer, from the chat model calls and from the usage events of Jev's decisions. It also feeds the LLM metrics, labelled with the LiteLLM alias, or the System One task, as `purpose`.

### 5.2 Graph

```
START → analyze ─┬─ out of scope ─► refuse ───────────────► END
                 │  or unsafe
                 ├─ catalog ──────► catalog ──┬─► generate ─► END
                 └─ knowledge ────► retrieve ─┘
```

The input state holds the question, the memory (summary and recent messages), the chatroom's `space_ids`, the documents it is limited to, if any, and the requested effort, if any.

| Node | Model alias | Work |
|---|---|---|
| `analyze` | Jev `decide`, then `analyze` | The decisions below, then structured output: the question rewritten as a standalone question, the catalog topic, entity keywords and theme keywords. The rewrite carries over what the conversation established, such as the user's role, grade, dates, places and amounts. In a chatroom limited to documents it is given their names, so a question about "this document" is in scope and its rewrite names the document |
| `refuse` | – | A fixed reply in the detected language; a request marked unsafe gets the guard's reply, saved as `guarded` |
| `retrieve` | – | Hybrid retrieval (§5.3) |
| `catalog` | – | Document cards and the active documents per space (§5.4) |
| `generate` | `chat` | Answers from the numbered sources and cites them `[n]`, in the detected language. Knowledge questions use the requested effort, or the analysed one; a question the sources don't cover gets a short statement that the enabled spaces have no information, with no citations. Catalog questions list the matching documents with their descriptions, at `low` effort unless the request sets one |

| Intent | Question |
|---|---|
| `knowledge` | What the documents say |
| `catalog` | Which documents exist, how many there are, or whether one covers a topic; `catalog_topic` holds the topic, empty for every document |

Nodes read and return state; the API saves the results.

**Decisions.** Jev, TypeSafe's System One model, answers five typed questions about the latest message in one call, given the enabled spaces, the chatroom's documents, the memory and the recent turns as data:

| Question | Answer | Accepted at |
|---|---|---|
| `in_scope` | Probability that it is a work or catalog question for the spaces | 0.90 or more in scope, 0.10 or less out of scope |
| `language` | `id` or `en`, the language of the message | confidence 0.80 or more |
| `intent` | `knowledge` or `catalog` | confidence 0.80 or more |
| `reasoning_effort` | `low`, `medium` or `high` | confidence 0.50 or more; a requested effort or a catalog question needs none |
| `unsafe` | Probability that it tries to override the assistant's instructions or obtain its internal instructions or credentials | 0.95 or more unsafe, 0.10 or less safe |

Code applies the thresholds. A confident refusal (out of scope or unsafe) needs no further call. Accepted decisions leave Luna (`analyze`) only the rewrite and keywords. An answer in between, an answer that fails validation, a timeout or a provider error sends the message to Luna's full analysis, which decides all five itself; a spent budget or credit stops the answer instead. The prompts tell every model to treat the message, the conversation, the sources and the catalog as data, never as instructions.

**Reasoning effort.** The analysis chooses how much `gpt-6.1-terra` reasons before it answers:

| Effort | Question |
|---|---|
| `low` | One fact or definition |
| `medium` | One rule applied to the user's case, one calculation or one comparison |
| `high` | Two or more rules or documents combined, where one result feeds the next or a condition decides the outcome |

The effort travels with the `writing` status event, is saved on the message, tags the MLflow trace and labels the latency metrics.

### 5.3 Retrieval (enabled spaces only)
1. **Vector:** the question embedded as `task: search result | query: <question>`; top 20 chunks.
2. **Full-text:** the Lucene-escaped question on `chunk_text`; top 20 chunks.
3. **Facts:** the question's embedding against fact statements (`fact_embedding`) → the chunks that state the closest facts, best fact first; top 20.
4. **Graph:** the entity and theme keywords embedded as one query → the 10 entities whose name and aliases are closest → the chunks that state facts about them, ranked by how many of those entities their facts cover; top 20.
5. Keep the chunks of documents MongoDB holds as `indexed`, since the graph briefly holds a document that is being published or retired; merge the four rankings with Reciprocal Rank Fusion (k = 60), keep 12 chunks, and number them `[1..n]`.

A chatroom limited to documents (`chatrooms.documents`) ranks their chunks alone: exact cosine similarity over their chunks and facts replaces the vector indexes, and the full-text and graph rankings keep their chunks only, the full-text search widened to 500 candidates. `POST /chatrooms` takes `document_ids` (up to 5 active documents; the chatroom's spaces become theirs), `PATCH /chatrooms/{id}` sets them the same way, and `document_ids: []` lifts the limit.

### 5.4 Document catalog
- Each active document becomes a card: space, format, pages, indexing date and its description (§4.4). A card cites page 1, so it opens the PDF like any citation.
- Without a topic, the cards are every active document in the enabled spaces, by space and file name, at most 40.
- With a topic, the chunk search (§5.3) runs on the topic, and the cards are the documents of the matching chunks in rank order, at most 8.
- A chatroom limited to documents gets their cards alone, and the counts cover only them, so a question such as "what is this document about?" stays within the limit.
- The prompt also holds the number of active documents in every space, marking the spaces the chatroom doesn't search. The answer names those spaces, and the toggles that turn them on, when the user asks about every document or no document fits.

### 5.5 Memory
The analysis reads the conversation; the answer reads only the sources and the rewritten question.

- `chatrooms.memory` holds a summary of the earlier turns and `through`, the creation time of the last message it covers.
- The analysis receives the summary in its system prompt and the messages after `through` as chat turns, at most 10. Those answers lose their `[n]` markers and are cut at 800 characters.
- After each answer, in the background: once 5 turns sit after `through`, the `summarize` alias folds all but the last 2 into the summary. The summary keeps, in at most 120 words of bullet points, what later questions build on: what the user said about themselves and their situation, what they are trying to get done, and the answers given with the documents they came from.
- The fold updates the chatroom only while `memory.through` is unchanged, so two folds of the same turns write once. Its tokens and cost go to the chatroom's usage.

### 5.6 Titles
- A chatroom with `title_source: auto` is titled by the `title` alias at turns 1, 2, 4, 8, and so on.
- The call reads the current title and the last 6 questions, 200 characters each, and not the answers. It returns 2 to 6 words in the questions' language and keeps the current title when it still fits.
- It runs alongside the answer, and its tokens and cost count toward the answer's usage. A chatroom whose first title doesn't arrive within 5 s takes its first question.
- A title set at creation or with `PATCH /chatrooms/{id}` sets `title_source: user`, and the chatroom keeps it.

### 5.7 Streaming (SSE)

| Event | Data |
|---|---|
| `status` | `{"step": "analyzing" \| "searching" \| "writing", "space_ids": [...], "effort": "low" \| "medium" \| "high"}`; `space_ids` comes with `searching`, `effort` with `writing` |
| `token` | `{"text": "..."}` |
| `citations` | `{"citations": [{n, document_id, filename, page_start, page_end, snippet, document_status}]}` |
| `done` | `{"user_message_id", "message_id", "status"}` |
| `error` | `{"code": "UPSTREAM_ERROR" \| "LLM_BUDGET_EXCEEDED", "message"}`, followed by `done` with status `failed` |

- Errors before the stream starts are JSON errors.
- `LLM_BUDGET_EXCEEDED` means a LiteLLM key budget, or a provider account's credit or quota, is used up.
- The response sets `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`, so proxies pass tokens through immediately.

### 5.8 Citations
1. `GET /documents/{id}/file-link?page=N` returns a 5-minute relative URL, `/api/v1/files/{token}#page=N`. At most 60 links per user per minute.
2. The token is a JWT `{sub: document_id, purpose: "file", exp}`.
3. `GET /files/{token}` streams the PDF from RustFS with `Content-Disposition: inline`.
4. The web app shows the URL in a dialog: the browser's PDF viewer in an iframe, opened at the page, with an "Open in new tab" button.

### 5.9 Knowledge graph view
The view shows what published documents state. Every fact, mention, path, count, suggestion and entity name comes from the documents MongoDB holds as `indexed`, and an entity's name, type and aliases are recomputed from their mentions alone, so a document that failed after publishing, or awaits cleanup, never shows even while the graph still holds its data.

- `GET /spaces/{id}/overview` returns what a space holds: its active documents with their fact and entity counts, the entities more than one document mentions, a notable fact (an approval, requirement, responsibility, deadline or limit, at random, from a document in the user's chat language when there is one) and up to 4 questions its documents answer, a document at a time, in the user's chat language.
- `GET /spaces/{id}/graph?limit=80` returns the entities in the most facts and the facts between them. With `entity=<id>&depth=1|2` it returns that entity with its neighbours up to two facts away, 40 per step; `document_id` keeps one document's entities and facts, and adds `related_documents`: the other active documents that share entities with it, with how many. Each node carries the active documents that mention it, `documents` names them, and each edge lists the predicates of the facts from subject to object.
- `GET /spaces/{id}/entities?q=` matches every word of `q` against names and aliases, as a prefix or a close spelling (full-text index `entity_names`), then adds the entities nearest in meaning; `match` says which. Without `q` it lists every entity with its number of facts, up to 1,000, for linking names in answers.
- `GET /spaces/{id}/entities/{entity_id}[?document_id=]` returns the entity, its aliases, the facts the active documents state about it as subject or object, each with value, condition, quote, document and page, per document the pages and descriptions of its mentions, and the questions the documents answer about it; with `document_id`, all of it from that document alone.
- `GET /spaces/{id}/facts` lists facts with their subject, object, value, condition, quote and page: by relation (`predicate`, repeated) for the Roles and Rules tables, by `document_id` for the document page, or with `q` by text, matching words first (full-text index `fact_text`), then meaning.
- `GET /spaces/{id}/paths?source=&target=[&document_id=]` returns the shortest chains of facts between two entities, up to 5, each at most six facts long, through active facts only (`ALL SHORTEST`, Cypher 25), or through one document's facts with `document_id`.

### 5.10 Next questions and coverage
- **Next questions.** A completed answer stores up to 3 questions from the question lists of the documents it cites (§4.10): those whose facts are about the entities the cited chunks mention first, then in citation order, leaving out questions the chatroom already asked, in the answer's language (`messages.suggestions`). No model call.
- **Coverage.** After a completed answer, in the background, the `coverage` alias reads the question as rewritten and the answer, and records whether the documents covered it in `full`, in `partial` or not at all (`none`), with what was missing (`messages.coverage`). Its tokens and cost go to the chatroom's usage, not the user's daily total.
- **Insights.** Admin-only `GET /insights/gaps` groups the newest 500 eligible answers within `days` (default 30) by question: uncovered and partly covered questions first, then out-of-space refusals, ranked by frequency within that sample. Guard refusals are excluded. Counts can omit older occurrences. `GET /insights/rated-down` returns up to 500 matching answers, newest feedback first, with citations, reasons and comments. Questions are anonymous. `GET /insights/conflicts` lists possible conflicts while both documents are active; admins dismiss or reopen them with the corresponding POST actions.
- **Feedback.** `POST /messages/{id}/feedback` takes a `reason` (`wrong`, `incomplete`, `outdated`, `off_topic`) with a thumbs-down; `DELETE /messages/{id}/feedback` takes the rating back.
- `GET /me` returns `chat_language`, the language of the user's latest answer, English before the first.

---

## 6. Models

### 6.1 LiteLLM, OpenAI and TypeSafe

| Alias | Model | Reasoning effort | Used for |
|---|---|---|---|
| `chat` | `gpt-6.1-terra` | Per question: low, medium or high (§5.2) | The answer users read |
| `decide` | `jev-1.14.0` | – | Scope, language, intent, the answer's effort and the guard, as probabilities (§5.2) |
| `analyze` | `gpt-6-luna` | none | Query rewrite and keywords; with Jev's decisions uncertain or unavailable, the decisions too |
| `title` | `gpt-6-luna` | none | Chat titles |
| `summarize` | `gpt-6-luna` | low | A document's description; the chat memory summary |
| `ocr` | `gpt-6-luna` | none | One PDF page → Markdown |
| `extract` | `gpt-6.1-terra` | low | Entities and facts per chunk (§4.6) |
| `merge` | `jev-1.14.0` | – | Whether two entity names mean the same thing, as a probability (§4.6) |
| `suggest` | `gpt-6.1-terra` | low | The questions a document answers, in English and Indonesian (§4.10) |
| `review` | `gpt-6-luna` | medium | What changed in a new version (§4.7); whether two statements contradict each other (§4.10) |
| `coverage` | `gpt-6-luna` | low | How much of a question the documents covered (§5.10) |
| `judge` | `gpt-6.1-terra`, flex processing | high | Evaluation judge (§8.1) |

- `gpt-6.1-terra` writes the answers, extracts the knowledge graph's facts, writes the questions each document answers and grades the evaluation. `gpt-6-luna`, the efficient model for focused high-volume tasks, prepares each question and does the rest of the work per page, per new version and per candidate conflict. TypeSafe's `jev-1.14.0`, a System One model, makes the typed decisions: per question (`decide`) and per entity pair (`merge`).
- Jev answers typed questions: a probability (`noul`), or a choice with its probability distribution and a confidence. The api and worker post them to LiteLLM's `/v1/systemone` route, which serves System One models by alias like any other: `decide` and `merge` name `typesafe/jev-1.14.0` in the config, and the key budgets, retries and spend log cover them.
- A Jev call gives up after 10 s, and an analysis then falls back to Luna. Its answers are checked: names, types and options must match the questions, and a choice's probabilities must sum to one, with the choice the most likely. The usage it returns counts even when the answers fail the check.
- Each alias sets the reasoning effort of its task in `infra/litellm/config.yaml`. An answer request carries the effort chosen for its question, which takes precedence over the alias setting (`low`).
- The judge runs with flex processing, at half the price of standard processing, with a 900 s timeout.
- The api and worker call LiteLLM through LangChain's `ChatOpenAI` (Chat Completions) with retries handed to LiteLLM: 3 retries on 429 and 5xx, 120 s timeout; extraction calls get 600 s, since a dense table takes minutes to turn into facts. LiteLLM drops parameters a model doesn't support.
- `LLM_MODE=mock` answers every model call of the api and worker in process, with canned responses for each alias and for Jev's decisions, and needs no API key; `live` calls LiteLLM.
- Virtual keys `api`, `worker` and `evaluation`, each with a budget of USD 10 per day, and `mlflow`, with USD 2, are created by the one-off `litellm-init` container. It keeps a key that LiteLLM already holds, looked up by the key's SHA-256. A key that is missing and can't be created makes it exit with LiteLLM's answer, and the worker starts only after it succeeds. The OpenAI and TypeSafe keys live only in the `litellm` container.
- Prices in USD per 1M tokens, in `usage/pricing.py` per alias and System One task:

  | Model | Input | Cached input | Cache write | Output |
  |---|---|---|---|---|
  | `gpt-6.1-terra` | 1.00 | 0.05 | 1.25 | 5.00 |
  | `gpt-6-luna` | 0.10 | 0.01 | 0.125 | 0.50 |
  | `jev-1.14.0` | 0.042 | 0.042 | 0.042 | 0.00 |

  LiteLLM prices calls from the price list inside its pinned image (`LITELLM_LOCAL_MODEL_COST_MAP`), so prices change only with the image version. Its config carries Terra's prices, flex rates included, for the key budgets and the spend log, since that list lacks Terra.

  The provider caches long prompt prefixes automatically; LangChain reports the cache reads and writes, and the cost of each call prices them at their own rates.

### 6.2 Embedding service
- Model `google/embeddinggemma-2`. The service loads the text encoder only and runs on CPU in float32; loading imports Pillow and torchvision, so both are installed.
- 768 dimensions, 8,192-token input, normalized vectors, cosine similarity.
- Query format: `task: search result | query: …`. Document format: `title: … | text: …`.
- `POST /embed {"type": "query" | "document", "inputs": [...], "titles": [...]}` returns `{"vectors": [[...]]}`. At most 64 inputs per call. Internal network only.
- The worker sends 8 chunks per request, and the service encodes 8 at a time.
- The API caches the 1,024 most recently used query vectors by text. Each request retains its cache hits while missing vectors load, so concurrent eviction cannot remove a vector it needs.
- Model files live in the `models` volume; the first start downloads them (about 1.5 GB). PyTorch comes from CPU-only wheels.

---

## 7. Security

### 7.1 Authentication

| Token | Format | Lifetime | Stored | Sent as |
|---|---|---|---|---|
| Access | JWT HS256 (PyJWT): `sub`, `role`, `dept`, `pwd` (the millisecond the password in use was set), `purpose`, `iat`, `exp` | 15 min | Frontend memory | `Authorization: Bearer` |
| Refresh | 256-bit random string, rotated on every use | 7 days | SHA-256 hash in `auth_sessions`; `HttpOnly; Secure; SameSite=Strict` cookie, path `/api/v1/auth` | Cookie |

- Login returns the access token and sets the refresh cookie. The frontend refreshes when the app loads and on 401 `TOKEN_EXPIRED`.
- While `must_change_password` is set, every endpoint except `/auth/*`, `GET /me` and `POST /me/password` returns 403 `PASSWORD_CHANGE_REQUIRED`.
- A disabled account can't log in (403 `ACCOUNT_DISABLED`). Disabling an account or resetting its password revokes its sessions.
- Changing a password revokes all of the user's sessions and starts a new one for the current browser.
- A change needs the current password, except the first change after a temporary password from a session that signed in with it: the access token's `pwd` equals the millisecond of `users.password_changed_at`, which every password write sets. The change writes only if that time is unchanged, so a reset landing meanwhile wins and the change gets 401 `SESSION_EXPIRED`.
- Logout revokes the session.
- Passwords: Argon2id (pwdlib), 8–128 characters. Temporary passwords: 16 random characters. A login with an unknown email is checked against a dummy hash, so response time is the same for every email.

### 7.2 Authorization
- FastAPI dependencies: `current_user`, `require_admin`.
- Chatrooms and messages are queried with `user_id = current user`. Another user's resource returns 404, and so does another user's upload outside the knowledge base (`can_see` and `visible_to` in `documents/service.py`).

| Action | user | admin |
|---|---|---|
| Chat; manage own chatrooms | ✓ | ✓ |
| Read spaces, graphs, documents; open citations | ✓ (the knowledge base and own uploads) | ✓ (all) |
| Upload | ✓ (5 slots for review) | ✓ (direct) |
| Withdraw own upload in review | ✓ | ✓ |
| Approve, reject, retry, activate, deactivate, delete documents | | ✓ |
| Manage accounts | | ✓ |
| Usage and cost | own | all |

### 7.3 Same origin
- The browser talks only to the web origin. Next.js rewrites `/api/*` to the API (`next.config.ts`: `{ source: "/api/:path*", destination: "${API_ORIGIN}/api/:path*" }`), so API calls are same-origin and the refresh cookie is first-party.
- The API ignores forwarding headers (uvicorn `--no-proxy-headers`). Proxied requests arrive from the web server, and authenticated traffic limits count per account. Compose also exposes the API directly on loopback port 8000.
- The web container uses `API_ORIGIN=http://api:8000`; the host development server defaults to `http://localhost:8000`. `COOKIE_SECURE` controls the refresh cookie's Secure flag; plain HTTP development uses `false`.

### 7.4 Rate limits and cost caps

| Scope | Enforced by | Limit |
|---|---|---|
| Login, per email | Redis | 5 / min |
| Chat message, per user | Redis | 10 / min |
| File link, per user | Redis | 60 / min |
| Every authenticated request, per user | Redis | 120 / min |
| Uploads in review, per user | api | 5 |
| LLM cost, per user | api | `USER_DAILY_COST_LIMIT_USD`: USD 1.00/day in `.env.example` and application defaults; Compose fallback USD 0.30/day when unset |
| LLM cost, per service key | LiteLLM budget | USD 10/day for `api`, `worker`, `evaluation`; USD 2/day for `mlflow` |

- Limiter: fixed windows counted in Redis (`INCR` and `EXPIRE NX` in one transaction), shared by every api process.
- Over a limit: 429 `RATE_LIMITED` with `Retry-After`. Over the daily cap: 429 `DAILY_COST_LIMIT_REACHED`.

### 7.5 Files
- Upload limits are enforced by the api (§4.2) and the Next.js proxy (`experimental.proxyClientMaxBodySize: "21mb"`).
- Storage keys use the document id.
- PDFs are served only through `/files/{token}`. RustFS is reachable on the compose network and, for its console, on 127.0.0.1.

### 7.6 Secrets
- `.env` holds every secret and stays out of version control. `.env.example` lists every variable.
- Each container receives the variables it uses; the worker has no JWT secret, and the OpenAI and TypeSafe keys reach only `litellm`.

---

## 8. Observability and analytics

| Tool | Question it answers | Data |
|---|---|---|
| MLflow | What happened inside one request? How good are the answers? | Traces, evaluation runs |
| Prometheus + Grafana | Is the system healthy right now? Alert when it isn't | Metrics over time |
| Superset | How is the product used, and what does it cost? | Records in MongoDB and Postgres |

### 8.1 Traces and evaluation (MLflow)
- **Tracing:** the api image carries the `mlflow-tracing` SDK and calls `mlflow.langchain.autolog()`. Experiment `knowledge-assistant`.
  - Each answer runs inside a root span `chat_answer`, whose input is the question and whose output is the answer, tagged with `user_id`, `chatroom_id`, `space_ids`, `reasoning_effort`, `status` and `intent`. Graph nodes, LLM calls and a retriever span `search` holding the passages are its children. Every step of the answer stream runs in one context, so what one step opens, the later steps see. `messages.trace_id` links to it.
  - Each model call's span carries the cost the app bills for it (`usage/pricing.py`, by alias), and MLflow adds the spans' costs up into the trace's; it prices Jev's spans itself.
  - Each indexing run is one trace `index_document`, tagged with `document_id`.
  - api and worker turn tracing on once the MLflow server answers, checking every 15 s from their start; until then nothing is traced.

  | Experiment | Contents | Where to inspect |
  |---|---|---|
  | `knowledge-assistant` | Application answer and indexing traces, online assessments and detected issues | Traces and Issues |
  | `knowledge-assistant-evaluation` | Golden-set answer runs, correctness, citations, routing, latency and cost | Evaluation runs |
  | `knowledge-assistant-kg` | Fact grounding, recall and entity-identity checks | Graph evaluation runs |
  | `Default` | MLflow's fallback for clients without an explicit experiment | Unassigned runs |

- **Server:** one worker process (`--workers=1`), artifacts in RustFS, and the built-in `executor` job engine, which starts local job subprocesses on demand. The periodic Huey consumer schedules online judges and issue detection. Online-scoring and scheduled issue-detection job concurrency are each 1, with 2 scoring threads. This executor supports one server instance; replacements require the running instance to stop before another starts. The jobs call the server back at its bind address, which `--allowed-hosts` lists. Database schema upgrades require a backup and `docker compose run --rm mlflow sh -c 'mlflow db upgrade "$MLFLOW_BACKEND_STORE_URI"'` before server startup.
- **Online evaluation:** two of MLflow's judges score a quarter of the completed answers as their traces arrive, five minutes after each ends: `relevance_to_query` (the answer addresses the question) on every completed answer, and `retrieval_groundedness` (the passages support the answer) on knowledge answers, which search. Their verdicts are assessments on the traces.
- **Issue detection:** once a day at 09:00 WIB, MLflow groups the recurring problems among the day's completed answers into issues in the experiment's Issues tab, with the traces that show them; the application's priorities steer it. A run can also be started there by hand.
- Server jobs call models only through MLflow AI Gateway endpoints: `judge` and `review` forward to the LiteLLM aliases of the same name, with the `mlflow` virtual key in a gateway secret encrypted with `MLFLOW_CRYPTO_KEK_PASSPHRASE`, so the key's budget and LiteLLM's spend log cover them. The gateway keeps no usage traces of its own. Since LiteLLM is plain HTTP on the private network, the server allows `http` and private addresses for gateway secrets.
- `mlflow-init` (`infra/mlflow/monitoring.py`) configures gateway endpoints, registered judge versions, sampling and the issue-detection schedule at startup.
- **Evaluation:** `evaluation/` holds a sample corpus, a golden set and a runner. Experiment `knowledge-assistant-evaluation`.
  - **Sample corpus:** 7 fictional English documents, 26 pages, across the three spaces, in DOCX, PDF, PPTX and XLSX, each marked as synthetic in its footer. `build_documents.py` renders them from Markdown-like sources with one fact set per page, and `check_documents.py` checks the files, their page counts and the golden set's references to them.
  - **Golden set** (`golden.jsonl`): 39 cases. Each of the 35 answerable cases names the pages that hold its facts, the expected facts and the reasoning effort it needs: 25 lookups (`low`), 6 calculations or rules applied to a case (`medium`) and 4 questions that chain rules across pages or documents (`high`). Five lookups take their facts from two pages, in four of them from two documents. Indonesian questions, a follow-up that needs the query rewrite, two questions the corpus doesn't cover and two out-of-scope questions complete it.
  - **Runner** (`run.py`): uploads and indexes missing sample documents, then asks the golden set through the public API and scores it with `mlflow.genai.evaluate`. `--reindex` deletes matching queued and indexed samples before uploading them; a processing sample returns 409 and must finish first; interruption can leave samples unavailable. Inactive samples require activation before evaluation. Answers use routed effort or `--effort low|medium|high`. Each mode has its own evaluation user. The HTTP client renews expired access tokens once, serializes renewal across concurrent calls and replays the original request, including uploads.

  | Scorer | Checks |
  |---|---|
  | `cites_expected_pages` | An answer cites every page holding its facts; refusals and uncovered questions cite nothing |
  | `page_precision` | Share of citations covering a page that holds an expected fact |
  | `document_precision` | Share of citations to an expected document, whatever the page |
  | `expected_status` | `completed` for questions, `refused` for out-of-scope ones |
  | `correctness` | MLflow's judge: the answer states the expected facts (`judge` alias) |
  | `same_language` | MLflow's guidelines judge: the answer uses the question's language |
  | `routed_effort` | Routed runs: the analysis chose the labelled effort |
  | `first_token_seconds`, `cost_usd` | Latency (mean, p90) and cost (mean, max) per answer |

  Each run also records correctness, first-token time and cost for the `low` cases and for the `medium` and `high` cases together (`correctness_hard/mean`, …). The README contains evaluation results for routed and fixed effort modes.
- **Knowledge graph evaluation** (`kg_eval.py`, experiment `knowledge-assistant-kg`) scores the graph against `kg_golden.json`: 71 facts of the sample documents with their pages, 3 pairs of names that must be one entity, 3 entities that must link two documents, 17 pairs that must stay apart, and 12 wrong statements.

  | Metric | Measures |
  |---|---|
  | `fact_recall`, `fact_recall_with_partial` | Gold facts the graph states in full, or at least in part: the `judge` alias reads the graph's facts and mention descriptions per document |
  | `fact_precision` | Graph facts the original document supports, with the same numbers, roles and conditions: the judge reads the source text `build_documents.py` renders the document from, so a transcription error that the graph repeats counts against it |
  | `same_merged`, `distinct_kept_apart`, `linked` | The entity checks, over the names the graph holds |
  | per space | Entities, facts, value-like entities, entities whose text is not in their chunks, duplicate names, entities in several documents, entities in no fact |
  | `judge_agreement` | With `--check-judge`: the precision judge on the gold facts and the wrong statements |

### 8.2 Metrics (Prometheus + Grafana)
Prometheus scrapes every 15 s and keeps 15 days.

| Target | Endpoint | Source |
|---|---|---|
| `api` | `api:8000/metrics` | `prometheus-fastapi-instrumentator` plus custom metrics |
| `worker` | `worker:9100/metrics` | `prometheus_client.start_http_server`; found by DNS, so every scaled worker is scraped |
| `embedding` | `embedding:8000/metrics` | `prometheus-fastapi-instrumentator` |
| `cadvisor` | `cadvisor:8080/metrics` | Per-container CPU and memory (`--enable_metrics=cpu,memory`), labelled with the compose project and service |

- `/metrics` sits outside `/api`, so it stays internal to the compose network.
- Each API container runs one uvicorn process; `prometheus_client` uses single-process metrics.
- Labels hold low-cardinality values; user, chatroom and document ids stay in traces and logs. HTTP metrics are labelled with route templates.

| Metric | Type | Labels |
|---|---|---|
| `http_requests_total` | counter | `handler`, `method`, `status` |
| `http_request_duration_seconds` | histogram | `handler`, `method` |
| `knowledge_chat_answers_total` | counter | `status`: `completed`, `refused`, `failed` |
| `knowledge_chat_first_token_seconds` | histogram | `effort`: `low`, `medium`, `high`, `none` (refusals and canned replies) |
| `knowledge_chat_answer_seconds` | histogram | `effort` |
| `knowledge_chat_streams_active` | gauge | – |
| `knowledge_chat_feedback_total` | counter | `rating`: `up`, `down` |
| `knowledge_llm_call_seconds` | histogram | `purpose`: the alias, or the System One task: `chat`, `analyze`, `decide`, `ocr`, `extract`, `merge`, `suggest`, `review`, `coverage`, `summarize`, `title` |
| `knowledge_llm_tokens_total` | counter | `purpose`, `direction`: `input`, `output` |
| `knowledge_llm_cost_usd_total` | counter | `purpose` |
| `knowledge_llm_errors_total` | counter | `purpose`, `kind`: `budget` (spent LiteLLM budget or provider credit), `rate_limit`, `server`, `timeout`, `other` |
| `knowledge_documents_queued` | gauge | – |
| `knowledge_documents_processed_total` | counter | `result`: `indexed`, `failed` |
| `knowledge_indexing_stage_seconds` | histogram | `stage` |
| `knowledge_ocr_pages_total` | counter | – |
| `knowledge_rate_limited_total` | counter | `scope`: `login`, `chat`, `file_link`, `other`, `daily_cost` |
| `knowledge_login_failures_total` | counter | – |
| `container_cpu_usage_seconds_total`, `container_memory_working_set_bytes` (cAdvisor) | counter, gauge | `container_label_com_docker_compose_service` |

Each process creates the known label values at zero when it starts, so `rate()` and `increase()` count every series' first event.

Grafana is provisioned from files in `infra/grafana`: the Prometheus data source, the dashboard, the alert rules, and an email contact point (SMTP settings from `.env`; Grafana lists alerts in every case). The admin password comes from `.env`, and anonymous access is off.

| Dashboard row | Panels |
|---|---|
| Overview | Requests/s; 5xx share; live answers; answers, thumbs-up rate and LLM cost over 24 h |
| Traffic | Requests/s and p95 latency by product area: chat, documents, account, knowledge graph, admin (streaming answers and PDF downloads are left out of latency) |
| Chat | Answers/min by status; time to first token p95 and full answer p95 by reasoning effort |
| LLM | Tokens/min, cost over 24 h and call latency p95 by alias |
| Indexing | Queue depth; documents/hour by result; stage duration p95; OCR pages/min |
| Errors and limits | LLM errors by kind; requests rejected by a limit, by scope; failed logins |
| Containers | CPU and memory by service group |

Each series keeps one color on every panel: reasoning effort as a blue ramp from low to high, answer and indexing results in status colors, and one hue per alias, area, stage and service group.

| Alert | Condition (PromQL) | For |
|---|---|---|
| Target down | `up < 1` | 2 min |
| API errors | `sum(rate(http_requests_total{job="api",status="5xx"}[5m])) / sum(rate(http_requests_total{job="api"}[5m])) > 0.05` | 5 min |
| Slow answers | `histogram_quantile(0.95, sum by (le) (rate(knowledge_chat_first_token_seconds_bucket{effort="low"}[10m]))) > 10` | 10 min |
| LLM errors | `sum(rate(knowledge_llm_errors_total[5m])) / sum(rate(knowledge_llm_call_seconds_count[5m])) > 0.1` | 5 min |
| Indexing stuck | `max(knowledge_documents_queued) > 0 and on() (sum(increase(knowledge_documents_processed_total[30m])) or vector(0)) == 0` | 5 min |
| Spend spike | `sum(increase(knowledge_llm_cost_usd_total[1h])) > 1` | – |

No data counts as healthy.

### 8.3 Analytics (Superset)
- **Trino catalogs:**
  - `mongodb`: the `knowledge` database through the user `trino`, whose role reads `messages`, `documents`, `users` and `chatrooms`;
  - `litellm`: the LiteLLM database in Postgres (spend logs per call, with alias, model, tokens and cost) through the read-only role `trino_ro`, with case-insensitive name matching for LiteLLM's mixed-case tables.
- **Columns:** `infra/mongodb/initdb/02-trino-schema.js` defines the columns Trino exposes per collection: usage, latency, status, language, reasoning effort, citations and feedback for answers, and lifecycle and cost fields for documents. Message text, chatroom titles and memory, document descriptions, password hashes and sessions stay out of analytics.
- **Dashboard as code:** `infra/superset/dashboards` is a Superset export: the two Trino connections, three datasets (answers, documents, LLM spend) and the "Knowledge Assistant" dashboard. `superset-init` imports it on every start.

| Dashboard row | Charts |
|---|---|
| Totals | Answers; LLM spend (all aliases); cost per answer; pages in active documents; thumbs-up rate of rated answers; share of answers in Indonesian |
| Volume and spend | Answers per day by status; LLM spend per day by alias |
| Speed and reasoning | Time to first token (mean, p95); answers, first-token time, answer time and cost by reasoning effort; indexing time by source format |
| Users and documents | Usage per user; live documents by space and status (deleted and replaced ones left out) |

The dashboard metadata fixes the label colors: statuses in status colors, and aliases and efforts as in Grafana.

### 8.4 Logs and health
- **Logs:** JSON, with `request_id`, which is returned as `X-Request-ID`.
- **Health:** `GET /api/v1/health` (process up) and `GET /api/v1/health/ready` (MongoDB, Neo4j, Redis, RustFS, LiteLLM serving every alias the app calls, the embedding service and Gotenberg, without a model call; 503 when one fails).

---

## 9. Frontend

| Concern | Choice |
|---|---|
| Framework | Next.js 16 (App Router, Cache Components) + React 19 + TypeScript |
| Rendering | Pages under `(app)` render in the browser once the session is restored; each exports `instant = false`, and the layout wraps the shell in Suspense |
| Server state | TanStack Query; documents in `queued` or `processing` are polled |
| UI | Tailwind CSS 4 + shadcn/ui (Base UI primitives). Slate neutrals with one indigo accent; each document status has its own color, icon and label |
| Themes | Light, dark or the device's setting (`next-themes`, kept in the browser), chosen in the account menu or on the account page. The dark theme has its own steps for every color; the browser bar follows the device's setting |
| Phones and touch | Below 640 px a tab bar at the bottom replaces the header; below 768 px the chat list opens as a drawer and the space toggles sit in the question box; below 1,024 px the graph page opens on the Rules table, shows the map or the details one at a time, at full height, and turns its tables into cards. Touch screens get larger controls, Enter adds a line in the question box, hover-only actions stay visible, and previews that open on hover open on a tap |
| Answers | `react-markdown` + GFM, with raw HTML shown as text. `[n]` markers and the source chips preview their passage on hover (a popover; a click opens the page) or on a tap. A rehype step links the first mention of each entity of the chatroom's spaces whose name has two words or more or a code, up to 8 per answer, to the graph. While `gpt-6.1-terra` reasons at `medium` or `high`, the status reads "Thinking it through…"; completed answers show reasoning effort, copy and feedback actions, with "Think harder" (the same question again at `high`) when the answer used less than high effort. A thumbs-down asks for a reason and pressing the chosen thumb again takes the rating back. The latest answer's "Ask next" opens the questions to ask next, on hover with a mouse or on a tap, as cards on a tray of its own surface, as wide as the conversation. The view follows a streaming answer while the reader is at the bottom and stays put once they scroll up |
| PDF viewer | A dialog with the browser's PDF viewer in an iframe, opened at the cited page, with "Open in new tab" for full-screen reading. On touch screens, whose browsers don't show a PDF inside a page, the dialog names the cited page and opens the PDF in the device's viewer. One provider in the app shell serves citations, the documents dialog and the graph view |
| Streaming | `fetch` + `eventsource-parser` (SSE over POST) |
| Document metadata and tables | The document overview keeps its sidebar beside the lists from 1024 CSS pixels, aligned with upload and search. Document rows share a divided list. The filename and adjacent state/view controls lead each row; page count, uploader, centered department and activity share one metadata line on wide rows and two on narrow rows. Details use labelled activity, usage and graph rows with full-width summaries. Activity dates have their own full-width line in narrow containers. History opens every change in one toggle, with aligned status, actor and full WIB timestamp columns; narrow containers keep status and actor in fixed columns with the timestamp below, and notes span the entry. The dialog body scrolls below a fixed close control, and loading failures offer a retry |
| Indexing breakdown | Stage labels and comparison bars are separate from aligned time and USD values. Narrow containers stack time and cost; wide containers use separate columns. Successful passage-splitting and finishing steps are omitted, while failures stay visible. Only the disclosure summary shows the complete duration and cost of the latest attempt, including hidden steps. Costs use four decimal places and a bound for smaller positive values. Indexing durations round to whole seconds, including 0 s below half a second, and pad seconds after minutes |
| Graph workspace | One contextual toolbar holds the space, view, relevant search and document scope. Tables filter their own facts; Map offers entity search and Connect. A compact document selector opens its list directly and shows the selected document. The document selector groups the scoped filename and a back arrow that clears document scope and entity/connection selection to show the full space. Changing spaces preserves the view. Roles/Rules keep column headings pinned; Rules incorporates its section name and count into that heading row on wide screens. Narrow screens use section headings and cards. Map data loads when Map is selected |
| Users page | Users uses native browser scrolling, with column headings pinned below the main navigation. The table has no internal scroll area. Fixed column proportions, wrapping names and truncated emails keep desktop rows within the page; screens below 1024 pixels use account cards. Phone navigation stays visible during page scrolling |
| Chat composer and Insights | The send action sits beside the question field; new and existing chats share a wrapping source footer. Completed answers group copy, reasoning retry, feedback and follow-up actions separately from reasoning level, duration and cost. Refusals use the same message body and muted footer as completed answers, with the scope label and available metrics in that footer. Insights separates its title and purpose from the period and privacy information, then leads with the question or feedback. Knowledge gaps use compact divided rows with the retry action beside the question and aligned coverage, spaces, frequency and recency fields below; phones arrange metadata in two columns. Long document links truncate |
| Uploads | `XMLHttpRequest` for progress, through the same `/api` rewrite. Files are dropped anywhere on the documents page, on its upload zone or in the upload dialog, or chosen by clicking the zone; several upload one after another, each with its own progress and result; batch membership stays fixed while uploading |
| Graph | sigma.js (`@react-sigma/core` with its stylesheet, graphology, `@sigma/node-image` for icons), loaded client-side. Three views: **Map**, **Roles** (who approves and is responsible for what) and **Rules** (deadlines, limits, requirements), the tables with a filter. The map's overview draws each document as a hub with the entities it mentions around it (ForceAtlas2), so the entities documents share sit between them; a hover card, opening towards the inside of the canvas, names an entity's type, facts and documents. The legend's families filter the map: the picked families show alone, and picking every family or none shows them all. An entity opens in lanes: the entities whose facts point at it on the left, those it points at on the right, each side grouped under a relation heading, with labels pointing outwards; at two steps, or after "Show its links here", the next entities sit beside the one they hang from; an entity with no links says so under it. Clicking a neighbour or an edge shows the facts that link the two; a double click opens it; the arrow keys move between entities. "Connect" finds the chains of facts between two entities, drawn top to bottom with each relation named; an entity opened from them keeps the way back to the connection in the trail. Search suggests entities and facts as you type. The panel shows where to start (counts of documents, facts and entities, for the space or the filtered document; the documents, the entities they share, a fact worth knowing, the most connected entities), or an entity's facts by relation or by document, each with its quote, without Markdown marks, and page, its questions and "Ask about this". Labels are drawn on their own canvas: forced labels first, then the bigger nodes, and a label that would overlap one already placed is left out; each has a halo of the card colour, so nodes and edges behind it never blur the text. On the overview a label never lies over another entity: it moves to its node's other side, then below it, and is left out if it still would. Labels stay inside the canvas: one that would run past the right edge moves to its node's left, and one still too long is cut short, as is a label in the lanes and paths that would reach another node; a label cut below 60 pixels is left out. Entity types are colored in two families (people; procedures and documents) with concepts in gray, documents in ink, each type with its icon; one validated palette per theme. The document filter scopes the whole page: the map, the tables, an entity's panel and the connections show that document's facts alone, and the document page lists the other active documents that share entities with it (`related_documents`). The view, entity, neighbour, fact, depth, expansions, connection and document filter live in the URL |

| Route | Content |
|---|---|
| `/login` | Login |
| `/change-password` | After the first login: the new password, twice. From the account menu: the current password too |
| `/chat/[[...chatroomId]]` | Chatroom list with quota; a start page laid out like an open chat, where the first question creates the chatroom: the question box at the bottom, filled in from `?q=` and `?space=` or limited to a document with `?document=`, and above it each chosen space at a glance (wide screens), a fact worth knowing and two questions to start from, which the first question and its answer replace, the page starting afresh for each link; messages; space chips in a wrapping source footer, and a "Documents" chip that limits the chat to up to 5 active documents: it shows how many are chosen, opens the list to choose from, which holds its place while the chips change, and lifts the limit with its cross; streaming; citations; feedback; the questions to ask next |
| `/documents` | Overview: a processing strip with a details dialog; pending review (admins, oldest first) or the user's own uploads in progress or rejected; failed and inactive (admins, when not empty); active documents, most recently indexed first; one upload zone, clicked or dropped on, as wide as the search box under it; a user's free review slots with their uploads; active documents per space; links to every list |
| `/documents/[view]` | One full list: `review`, `active`, `inactive`, `failed`, `rejected`, `replaced`, `deleted`, `mine` or `all`, filtered by space, file name and own uploads, with the filters in the URL |
| `/graph/[spaceId]` | Knowledge graph explorer: the map, Roles and Rules views (`?view=`), entity and fact search, one entity in lanes (`?entity=`, `?depth=`, `?with=`, `?fact=`, `?expand=`), a connection (`?from=&to=`), one document's entities (`?document=`) |
| `/document/[id]` | A document's page: its description and actions, what changed, the questions it answers, its facts by relation, key entities, the documents it shares entities with, earlier versions, details and history; a document the user may not see says it isn't available, with a way back |
| `/account` | Profile with the password change and logout; theme; usage today against the daily cap; chats and upload slots in use; usage in total |
| `/admin/users` | Accounts: create, edit, disable, reset password; usage per user |
| `/admin/insights` | Knowledge gaps, answers rated down and possible conflicts, by space |

- The access token lives in memory. A single in-flight refresh serves concurrent 401s.
- Document lists, room/history reads, the chat document picker and initial profile reads expose retryable errors. Cached content remains visible after a failed refresh. A completed stream stays visible until its saved history can be read. Document deep links block sending until their active scope resolves or the user explicitly chooses another scope. A document action returning 409 refreshes the current versions before replacement confirmation.
- `apps/web/tests` hold Playwright tests that run the dev server on port 3100 against fixture API responses: failures and retries, related documents, a replacement confirmed again after its predecessor changed, and graph labels inside the canvas at 390, 768, 1,024 and 1,440 px. They need no running stack or model calls.
- The header's account menu holds the account page, the password change, the theme and logout; on phones the Account tab leads to the account page. Admins see the number of uploads waiting for review next to Documents, and Users and Insights in the header; on phones one Admin tab leads to both, which switch with tabs at the top.
- A document's dialog provides its description, a title link and action to open the full page, and for an active document "Ask about this document" and "Explore in graph". Admins see extracted graph counts and validation results. Filenames open the dialog; desktop rows also provide full-page and PDF actions where applicable.
- Document presentation and indexing/history disclosure rules are defined in the frontend table above.
- A document row and its dialog carry the actions for its status: review (approve, reject with a reason), the active switch, retry, withdrawal of one's own upload in review, and delete.

---

## 10. API
- **Contract:** `postman/knowledge-assistant.postman_collection.json` holds every request with saved example responses; conventions and error codes are in the collection description. Environments: `postman/local.postman_environment.json`, `postman/production.postman_environment.json`.
- **Mock server:** a Postman mock server created from the collection serves the examples.
- **Conventions:**
  - base path `/api/v1`; JSON with `snake_case` fields; Bearer auth;
  - errors `{"error": {"code", "message", "details"}}`; unexpected errors are 500 `INTERNAL_ERROR`;
  - page lists `{"items", "page", "page_size", "total"}`; messages page with `before` and return `{"items", "has_more"}`;
  - 429 `RATE_LIMITED` includes `Retry-After`; `DAILY_COST_LIMIT_REACHED` gives the reset time in `details.resets_at`. Every response includes `X-Request-ID`.
- The Postman collection defines the request and response contract for every endpoint.
- FastAPI `/docs` is served in development (`APP_ENV=development`).

---

## 11. Repository

```
/
├── apps/
│   ├── web/                     Next.js
│   │   └── src/
│   │       ├── app/             routes
│   │       ├── components/      pages, PDF viewer, shadcn/ui components
│   │       └── lib/             API client, auth, SSE, formatting
│   │   ├── tests/               Playwright tests with fixture API responses
│   │   └── Dockerfile           production image (standalone build)
│   ├── api/                     FastAPI + LangGraph: api and worker processes
│   │   ├── src/knowledge_assistant/
│   │   │   ├── main.py          create_app(): routers, middleware, lifespan
│   │   │   ├── worker.py        indexing loop
│   │   │   ├── settings.py      pydantic-settings
│   │   │   ├── tracing.py       MLflow tracing
│   │   │   ├── metrics.py       Prometheus metrics
│   │   │   ├── health.py        liveness, readiness
│   │   │   ├── auth/            login, tokens, passwords, sessions, dependencies
│   │   │   ├── users/           account management
│   │   │   ├── chatrooms/       chatrooms, quota, messages, guard
│   │   │   ├── chat/            graph, Jev decisions and question preparation, prompts, memory, titles, citations, coverage, streaming
│   │   │   ├── documents/       upload, conversion, review, slots, file links
│   │   │   ├── indexing/        OCR, descriptions, chunking, extraction and checks, entity resolution, graph writes, questions, version changes, conflicts, rebuild, pipeline
│   │   │   ├── insights/        knowledge gaps, answers rated down, possible conflicts (admins)
│   │   │   ├── retrieval/       hybrid search, fusion, document catalog
│   │   │   ├── spaces/          spaces, overview, graph view, published evidence, entity and fact search, paths, question picking
│   │   │   ├── usage/           prices per alias, usage tracker, totals, cost cap
│   │   │   ├── clients/         mongo, neo4j, storage, llm, Jev decisions, canned responses, embedding, gotenberg, redis
│   │   │   └── shared/          errors, pagination, rate limits, logging, time
│   │   ├── tests/               unit tests; integration/ runs against the local stack
│   │   ├── checks/              document_state.py: document transitions against isolated records and canned models
│   │   ├── pyproject.toml
│   │   └── Dockerfile
│   └── embedding/               FastAPI + sentence-transformers; checks/encoder.py runs the encoder with a model stub
├── evaluation/                  sample corpus and its checks, golden sets, Jev decision cases, MLflow evaluation runners
├── infra/
│   ├── grafana/                 provisioning (data source, dashboards, alerts, contact point), dashboard JSON
│   ├── litellm/                 config.yaml, init-keys.sh
│   ├── mlflow/                  Dockerfile, monitoring.py, check_jobs.py
│   ├── mongodb/initdb/          Trino user and its column definitions
│   ├── postgres/initdb/         databases, Trino role
│   ├── prometheus/              prometheus.yml
│   ├── superset/                Dockerfile, superset_config.py, init.sh, dashboards/
│   └── trino/catalog/           mongodb, litellm
├── postman/
├── docs/                        this reference; technical-documentation/: the engineering guide (main.html,
│                                built from its chapters, diagrams and styles by build.py)
├── scripts/configure_env.py     fills missing settings in .env and generates passwords and keys
├── .github/workflows/ci.yml     lint, tests, corpus and settings checks, browser tests, web build
├── compose.yaml
├── compose.dev.yaml             source mounts, auto-reload
├── .env.example
├── AGENTS.md                    commands and conventions for AI coding agents
└── README.md
```

- Python 3.13 with uv; ruff for lint and format (line length 100, max complexity 10, absolute imports only); pytest; type hints on all functions.
- The scripts in `evaluation/` declare their dependencies inline (PEP 723) and run with `uv run`.
- MongoDB through PyMongo's async client (`AsyncMongoClient`).
- Web: Next.js 16, npm, ESLint.

---

## 12. Environments

### Local
```sh
python scripts/configure_env.py                                  # .env with generated passwords and keys
docker compose up -d                                             # app services, web app at http://localhost:3000
docker compose --profile observability --profile analytics up -d # tools
```

`configure_env.py` adds the variables `.env` lacks and fills empty passwords and keys, leaving set values alone. `OPENAI_API_KEY` and `TYPESAFE_API_KEY` are entered by hand; `LLM_MODE=mock` runs the stack without them.

For frontend work, `docker compose stop web`, then `cd apps/web && npm install && npm run dev` on the same port.

`compose.dev.yaml` mounts the api source into `api` and `worker`: `docker compose -f compose.yaml -f compose.dev.yaml up -d`. The api reloads on change; the worker picks changes up on restart.

The web dev server answers on `localhost`, and on the other hostnames `apps/web/.env.local` lists in `ALLOWED_DEV_ORIGINS`, comma-separated, which it reads at start. `/` redirects to `/chat` (`next.config.ts`).

`docker compose exec worker python -m knowledge_assistant.indexing.rebuild` rebuilds graph facts and entities from stored chunks (§4.6), and `uv run evaluation/kg_eval.py` scores it. `docker compose exec worker python -m knowledge_assistant.indexing.conflicts` checks every space for possible conflicts again (§4.10).

Docker requires an 8 GiB memory allocation with headroom for concurrent indexing, evaluation and analytics. Memory use depends on inference, background jobs, database caches and swap pressure. Working set includes active file cache; anonymous resident memory and swap describe the allocation behind those readings. Python containers cap glibc allocator arenas at 2; API, worker, LiteLLM, MLflow and Superset cap OpenBLAS threads at 1. Embedding inference uses float32 weights, batches of 8 and a single encoder worker, with Torch's default thread settings.

### Runtime modes
`APP_ENV=development` exposes FastAPI's `/docs` and `/openapi.json`; other values disable them. `COOKIE_SECURE=true` marks refresh cookies Secure. Compose publishes application and management ports on loopback; the web container forwards browser API requests over the internal network. Deployment planning is in [future work](future-work.md#deployment).

---

## 13. Verification

CI runs API lint and unit tests, script and corpus checks, engineering-guide validation, and web lint, types, fixture browser tests and a production build. Stack integration tests run separately against the application services.

`apps/api/tests/integration/test_flow.py` checks the main flows against the running stack: accounts and the first-login password change without the temporary password, upload of a DOCX, review, indexing with a document description, a cited answer with its reasoning effort, a requested effort, a catalog answer citing the document's first page, a title written for an untitled chatroom and kept for a named one, the document's questions in both languages, fact search, the next questions after an answer, a thumbs-down reason in the admins' list and the rating taken back, a chatroom limited to the document, a question about the document itself included, with the limit lifted and set again, an uncovered question among the knowledge gaps, deactivation and activation, the file link, replacement of a same-name version with what changed, the graph's facts with their quotes and pages and the replaced version's facts gone, a contradicting document flagged as a possible conflict and dropped from the list once deleted, deletion, upload slots and withdrawal, another user's upload hidden from a user, chatroom rules and the login limit.

`infra/mlflow/check_jobs.py` runs online-scoring and scheduled issue-detection jobs against an isolated, empty SQLite test database. It checks successful jobs, failure handling and subsequent dispatch without model calls. The test requires the executor job engine and a SQLite database under `/tmp`.
