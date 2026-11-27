# Knowledge Assistant architecture

Knowledge Assistant answers work questions from documents organized in shared knowledge spaces. MongoDB controls ownership and document eligibility; Neo4j supplies searchable evidence with page citations.

The [engineering guide](technical-documentation/main.html) explains execution paths. The [Postman collection](../postman/knowledge-assistant.postman_collection.json) defines the API contract, and [Compose](../compose.yaml) defines service versions and runtime configuration.

## 1. Product

Admins manage accounts, user groups, knowledge spaces and document availability. Fresh installations include a Default group and a Default space. Admins delete an empty space or group; Default stays. New accounts join Default unless an admin assigns another group; new chats initially search the Default space. Groups organize accounts independently of document spaces and do not grant access. Every account can read shared knowledge; chats and upload proposals remain owner-scoped. Catalog identifiers remain stable when names change.

Chat supports document questions, catalog questions and personal-memory controls in English and Indonesian. Answers link to evidence and the knowledge graph. Admin insights collect coverage gaps, positive and negative feedback, and possible policy conflicts.

Knowledge graph navigation opens the first space with indexed documents, falling back to Default. The space selector shows active document counts; empty maps link to populated spaces. Direct graph links retain their selected scope.

## 2. System

```text
Browser -> NGINX :3000 -> Next.js pages and CopilotKit /api/copilotkit
Browser -> NGINX :3000 -> FastAPI /api/v1/*
FastAPI -> MongoDB, Neo4j, Redis, RustFS, Gotenberg, embedding, LiteLLM, Mem0
CopilotKit runtime -> owner-scoped FastAPI/LangGraph agent
FastAPI -> OpenIntelligentUI MCP -> pinned design guidance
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
| MongoDB | Accounts, hashed refresh tokens, private rooms/messages, generated app revisions, document lifecycle, background markers, usage and conflicts |
| Neo4j | Documents, chunks, entity mentions and facts; full-text and vector indexes |
| RustFS | Document PDFs, originals and spreadsheet tables files, and MLflow artifacts through S3 |
| Redis | Rate counters, duplicate-question guards and answer leases |
| Postgres | LiteLLM, MLflow, Superset and Mem0 databases, each owned by its tool's role |
| Qdrant | Owner-scoped saved-memory text, vectors and provenance |
| Mem0 `memory-data` volume | SQLite memory history and the BM25 encoder cache |

MongoDB is the document eligibility boundary. Searchable graph labels and PDF storage are separate representations; cross-store changes use durable repair markers. Retired document records and deleted-chat transcripts remain stored.

Backups include the databases, object store and both personal-memory volumes. Database initialization scripts run only on empty volumes; Mem0 metadata initialization applies schema migrations and seeds its first administrator once.

## 4. Documents

Uploads accept PDF, Word, Excel/CSV, PowerPoint and images, with a 20 MiB input limit and 100 pages after conversion. Gotenberg converts supported non-PDF formats. RustFS stores PDF previews and native CSV/XLS/XLSX originals under the same upload reservation, and a spreadsheet's tables as one DuckDB file once indexed; retirement and reconciliation clean all three. CSV cells that plainly write a number (no grouping or leading zero) are numbers; other cells keep their text. Filename normalization identifies versions within a space; stored names keep their extension within 200 characters. A document without pages is refused. A .docx whose body parts, headers, footers, footnotes or endnotes hold tracked insertions, deletions, moves or cell changes is refused with `DOCUMENT_HAS_REVISIONS` before conversion, since its preview would show deleted and inserted text alike; the check bounds the package like the workbook reader, at 128 MiB expanded and stored or deflated parts, and streams the parts through defusedxml, releasing each parsed element; an unreadable or encrypted package is `DOCUMENT_INVALID`. Comments stay out of the converted preview, and the upload page asks for tracked changes to be resolved before upload.

An upload reservation is hidden until storage succeeds. Regular users have five pending-upload slots; admin uploads do not consume slots. Admin uploads queue directly, while ordinary uploads require review. A MongoDB unique index permits one queued or processing version per space/filename.

```text
uploading -> pending_review -> queued -> processing -> indexed <-> inactive
                 |                         |
              rejected                   failed -> queued
indexed/inactive -> replaced or deleted
```

For PDF, Word, presentations and images, the worker performs OCR, description, page-bound chunking, embeddings, entity/fact extraction, entity resolution, graph writes, starter questions and version/conflict review. OCR uses high-detail PDF input with reasoning effort `none`; its prompt requires literal wording, diagram paths, branch conditions, chart values and markers for unreadable text. Embedding transport failures and explicit overload responses retry within the request deadline. Facts retain their quote and source page; quote validation checks the OCR transcript, which can contain errors, rather than the PDF. Optional enrichment failures do not discard otherwise valid document evidence. Quote checks, the edition comparison and policy matrices share one markup rule (`unmarked()` in `knowledge/identity.py`): table pipes, emphasis, code marks and rules are dropped, a `>` opening a line is a blockquote marker unless a number, a currency amount or `=` follows it, and every other `>` stays a comparison.

Page-bound chunks target 3,000 characters with 400-character overlap; Markdown table continuations retain column headers. Native CSV/XLS/XLSX uses standard-library CSV, xlrd and openpyxl readers. Row evidence retains worksheets, cell ranges, headers, source values, display formats and formula/cache/error state. Formulas are read without execution. Parsing and evidence sizes are bounded, and worksheet/page counts must agree. A workbook's evidence follows the shape of each worksheet. A worksheet with a data table is queried with SQL, and search holds one passage of its titles, headers and footnotes, where definitions and caveats are written. A worksheet without a table, or a table whose label column holds running text, adds its rows to search in groups. Spreadsheets appear as document hubs without per-cell graph facts or fact-based questions.

Graph data is prepared as inactive before publication. Retrieval checks current MongoDB status as well as graph labels. A replacement requires the confirmed predecessor IDs and publishes before retiring those versions. Version comparison reviews changed passages with the model and compares a workbook's tables in code: both originals are laid out again, tables matched by worksheet, rows by their labels and values by column header.

Activation uses monotonic search revisions. Failed graph synchronization leaves a repair marker, and an indexing attempt that fails or returns to review removes its graph data and conflicts under one. Retirement records the final status before graph/file cleanup; failures remain marked for worker maintenance. Unfinished upload reservations and orphan document artifacts are reconciled after one hour.

The worker retries indexing up to three attempts, failing a client error such as an invalid workbook at once, and recovers claims whose heartbeat expires. A failed loop pass or heartbeat write is logged and retried on the next poll or beat. Container init forwards stop signals and reaps child processes. It runs as one indexing worker; multiple workers require fenced claim ownership. Rebuilds require an empty indexing queue and prepare replacement knowledge before switching facts in one transaction.

Execution details: [document lifecycle](technical-documentation/main.html#documents), [indexing](technical-documentation/main.html#indexing), [consistency](technical-documentation/main.html#consistency).

## 5. Chat

[Prompt quality](prompt-quality.md) defines the review standard for model instructions, decision criteria and imported guidance.

Users organize private conversations into ordered sections or Recent, with no per-account cap on saved chats. Chats appear newest first within each section. Moving a chat preserves its activity time; deleting a section returns its chats to Recent. Each conversation searches selected knowledge spaces or up to five active documents, whose spaces it then uses. Room and message operations check ownership, and lists load in pages.

An answer request acquires the room's renewable Redis lease, saves the user message, prepares conversation context and analyzes intent. Rewriting resolves genuine references without carrying unrelated restrictions into a new topic. Knowledge questions combine passage vectors, full-text hits, fact vectors and entity-linked passages through reciprocal rank fusion. MongoDB eligibility filters the twelve selected sources. Spreadsheet questions query the documents' tables with SQL, as the next paragraph describes; retrieved worksheet rows repeat their opening rows and footnotes as context. Task-specific decisions assess text reasoning and visual authoring independently. A source-aware review checks query alignment, evidence and presentation, and updates both effort decisions. Uncertain visual effort uses task-specific analysis. Poor evidence fit permits one catalog-guided query refinement and retrieval within the same scope. Explicit effort overrides take precedence. Catalog questions use document descriptions, and memory commands use owner-scoped operations.

Indexing normalizes each worksheet's tables into a DuckDB file stored with the document. A worksheet holds one table per named Excel table range, and its other cells split into stacked tables where a blank row is followed by a row of words over the numbers below, directly or under a title or upper header, after a table above; an unnamed Excel table takes its number; each table keeps its region through passages, cards and version comparison. Header rows, label and value columns, carried-down headings, labels merged down several rows and notes are read from the layout, off the event loop; cells holding errors are not numbers. The analysis model confirms column names, units, header rows written as numbers such as years, and group, subtotal and total rows once per table, and header-derived names stand when it cannot or the table is wider than 200 columns. Displayed text is stored only for formats the reader understands, such as multi-section, quoted, locale-tagged Rupiah and scaled formats. Rows record whether the sheet hides them, and cards mark hidden columns. Each table has an embedded schema card in MongoDB, and a workbook's cards are trimmed of row labels, then samples, to fit 12 MiB of its document record, or refused. The table graph step runs when the routing decision finds that the answer may need the rows of spreadsheet tables, their figures or the names and categories they list (probability 0.30 or more), and on a search retry whose evidence includes a passage of a table in scope, or whose question names an in-scope table's worksheet, title or row label. It offers the model up to six in-scope cards: those whose worksheet or title the question names, then those with a row label it names word for word, then the closest in meaning, independently of passage hits. The model calls `DescribeTable` and `RunSql`, up to eight calls per question however it groups them into turns. The offered tables are copied into an in-memory database whose files are then removed, so a query reaches no other table and no file; each is one read-only SELECT with one thread, 256 MB, five seconds, 100 result rows and 500 characters per text value, and closing the database interrupts a running query and waits for it to end. Query and argument errors return to the model. Each query that ran becomes a source for each table DuckDB's bound plan reads before optimization, citing its worksheet and the range of the table and the notes it quotes; the model returns each reported value with its displayed text, and the answer states only calculations those results support. A question whose every query failed carries that as its table error. A query that selects stored columns of one table, `_row` among them, without grouping, joins, common table expressions, `DISTINCT`, sampling, `OFFSET`, a percentage `LIMIT` or expressions in place of a column, also keeps a run-local typed result, read from DuckDB's parse tree: each output's stored column, kind, header, worksheet column and hidden flag, the rows, the `LIMIT`, and each returned row's kind and visibility read from the stored table. Its source carries the result's key, and the result never enters a prompt or a saved message. A presentation-only edit of a view answers from the view's sources without the table step.

The web uses CopilotKit's provider, runtime and activity renderer. Its authenticated `/api/copilotkit` route forwards AG-UI runs to FastAPI's `/api/v1/agent/run`; the named-SSE message endpoint serves prose through the same answer engine. The answer model streams text and optional `generateSandboxedUi` calls from numbered source excerpts. The API defines that tool from its UI-code validator; a run's client tool list only tells the API that the client renders interactive answers, and client context never reaches a prompt. OpenIntelligentUI supplies accessibility guidance and SVG component examples through the internal MCP service, cached per API process. Application prompts define the supported runtime, while dynamic task data occupies named fields in user messages. Visual intent can come from request analysis or the composer's per-message Visualize option; generation must satisfy scope, safety and evidence checks. A client that declares the `knowledge-figure` renderer in its run options can also receive `showBarFigure` while the run holds typed query results. That call names a numbered query-result source and its columns, and the API binds every label, value, displayed text and cell address from the result, refusing calls the result cannot support. The same run also receives `showLineFigure`, which draws one line per result row across value columns named in period order, binds each point to its cell and displayed text, draws a missing value as a gap, and holds at most five lines and twenty periods; its title joins the labels every row shares with the first and last period. Analysis chooses the presentation as `none`, `table`, `create` or `edit`. A `table` answer lists rows or compares what documents state: it is offered `showTable` while the run holds a typed result with more than a single value, and `showPolicyMatrix` while it holds passages, with no sandbox, no design reference and the answer's own effort. A `none` answer is offered no tools. A `create` answer with typed results is offered the sandbox, the bar and the line when a result has two or more value columns, or the bar and the table otherwise. `showTable` lists up to 8 of a result's label and value columns and 100 rows, each value with its displayed text and cell, under the bar's lineage, totals and hidden-row rules, and a single value is refused so the answer gives it in prose. A refused figure call gets one correction turn after the stream: the model receives the refusal and the source's columns with their kinds as a tool result, with only figure tools bound, a 2,000-token output limit and its text discarded, and a corrected call is drawn under the original placeholder. A figure copies as text with its answer, and a table also as tab-separated rows, and an export widens a table that scrolls sideways so every column is captured. The figure's placeholder snapshot marks its place in the answer when the call starts, and its content snapshot follows only after the answer is saved with the sources the figure and prose use; a failed save refuses the figure and ends the run with an error. The answer's source list includes the figure's source, and each bar shows its cell. The figure follows the result's lineage: a displayed-text column named as a value draws the value it shows, and total, subtotal and hidden rows and hidden columns enter only when the call includes them, with a caveat naming them. The title joins the labels every row shares with the value headers, and caveats state the row count, limit and truncation. A presentation edit of a selected figure is offered only `adjustBarFigure`, which reorders the saved figure or chooses its categories without new evidence, and an edit drawing new evidence takes its new figure's title. A client that draws figures is also offered `showPolicyMatrix` while the run holds a document passage and no typed query result, so a run offers at most three tools. Each cell names a passage, the shortest quotation and the heading it sits under; the server finds the quotation in that passage under that heading (a table cell's column header, joined with its row header in a table of several rows with headers, or the section heading above a paragraph) and shows the cell's whole point, or the paragraph's whole sentence, with its section, heading, source and page. Tables are read with or without outer pipes, and wrapped lines join their paragraph. A cell it cannot find reads "Not verified from the selected passages", a label may carry only numbers its verified clauses state, and a matrix with no verified cell is refused. Labels are non-empty and distinct, and the matrix names the document of each passage its verified cells cite, and the bar edit tool applies only to bar figures. A run offering the sandbox uses the visual effort unless it can also draw a bar or line figure, which keeps the answer's effort. The first visual call to start is the answer's visual, and only a sandbox call that reached the browser is acknowledged.

MongoDB stores ordered answer parts, interactive snapshots, source references, usage and control selections. Source shortcuts follow citations in answer text and rendered previews; document visualizations reserve a source row during loading. Hover previews close when the conversation scrolls. Full evidence bundles remain available for authorized edits. Conversational edits save linked snapshots with the visualization's title, and every snapshot records its family root. Chat and its visualization library show the newest version of each family; the server lists families and their versions. Earlier-version links open the full-screen viewer, where readers can switch versions. Bar figures render natively with theme tokens, the workbook's displayed text and each value's cell, and their sorting and table view save as control selections. The Download menu exports the displayed panel or figure and its current selections as a continuous PDF, PNG image or Word document in the browser. A separate continuation decision keeps related selected-view follow-ups on the same visual; independent topics detach from it. The desktop chat list starts open and toggles by click. The full-height visualization sidebar starts closed for each chat and opens on hover, tap or keyboard use, sharing section and chat order with the left list. Both lists page through metadata. Executable views preload near the viewport and reuse visited frames; distant frames are evicted above a four-view cache target, preserving measured space and saved controls. Control updates use revision checks, and completed run IDs replay saved outcomes without inference.

Generated interfaces run in opaque Websandbox iframes with application colors, continuous body measurements for sizing and activity-bound state bridges. Pinned Chart.js and D3 assets support rendering; Dagre computes connected-diagram geometry from measured labels. Authoring selects a readable layout for the viewport, and figure captions attribute diagram evidence without repeating citations in every node. External requests, navigation, nested frames and forms are blocked. Browser isolation supplies no hard CPU/memory quota or factual validation. The web process coordinates active runs; MongoDB restores completed conversations. Active-run recovery and cross-replica coordination are [future work](future-work.md#multi-replica-coordination).

Conversation context combines a persisted summary with recent complete turns. At `CHAT_COMPACTION_TOKENS` (16,000 estimated tokens by default), the graph streams compaction progress and summarizes older turns before analysis. A validated summary advances the stored cursor with compare-and-swap; recent turns and the full transcript remain available. Compaction usage belongs to the current answer. Retrieved evidence and selected UI source have separate size bounds.

Mem0 stores durable user facts and preferences across conversations using the shared embedding service and Qdrant. Saved text is untrusted context: current requests take priority, and company facts require document evidence. The Saved memories page and chat support inspection, explicit saves, edits, forgetting, clearing and enable/disable controls. New writes have a configurable 100-memory limit; recall has a two-second wait budget.

One Mem0 writer serializes SDK and SQLite writes; reads run alongside it, so recall and listings never wait for a write. MongoDB learning jobs resume after interruption, permit two extraction attempts and charge returned usage to the source answer and room. A job keeps what it learned only while the account is active, memory stays on, nothing changed since it was scheduled and its chat still exists; otherwise it removes what it added and restores the memories it merged into. A stopping service finishes the job and writes in progress and closes its engine after the reads in progress; later requests find saved memory unavailable. Extraction sees the account's saved memories and no earlier messages. Repeated facts merge provenance; optional source-memory deletion retains facts also saved elsewhere. Forgetting removes active recall while transcripts and internal history remain stored.

Execution details: [chat](technical-documentation/main.html#chat), [retrieval and evidence](technical-documentation/main.html#evidence).

## 6. Models

[LiteLLM configuration](../infra/litellm/config.yaml) defines task aliases. [Pricing](../apps/api/src/knowledge_assistant/usage/pricing.py) defines application billing for those aliases; missing upstream prices are also configured in LiteLLM. Both sources change together.

| Model | Work |
|---|---|
| TypeSafe `jev-1.14.0` | Probabilistic chat decisions and entity-merge judgments |
| OpenAI `gpt-6-luna` | Analysis fallback, table structure and SQL queries, OCR, descriptions, version/conflict review, coverage, titles and memory |
| OpenAI `gpt-6.1-terra` | Cited answers with routed effort, document visuals, graph extraction, document questions and evaluation judging |
| EmbeddingGemma 2 | Shared 768-dimensional document/query embeddings on CPU |

Only LiteLLM holds provider credentials. API, worker, evaluation and MLflow use separate budgeted virtual keys; `litellm-init` keeps each configured key and updates its budget, and a changed key replaces the one under its alias; only a key LiteLLM reports missing is created again. Timed-out model calls are not repeated. Callbacks record returned token usage, provider cache usage, cost and latency. Owners and admins can see usage fields.

The embedding service pins the model revision and uses float32 weights and one encoder worker, encoding variable-length texts individually within each request. It admits eight requests that callers still await and refuses more with retry information; a caller that disconnects frees its place at once, and its encode stops before the next text. The API caches 1,024 query vectors and shares concurrent misses; failures remain retryable and cancelled waiters do not cancel shared inference.

Execution details: [models and accounting](technical-documentation/main.html#models).

## 7. Security

API startup requires a signing secret of at least 32 bytes. Access JWTs last 15 minutes; refresh sessions rotate through an HttpOnly, SameSite=Strict cookie with a seven-day rolling expiry. Each session is bound to the password version used at sign-in. Secure cookies require HTTPS. Every authenticated API request reloads the active account, uses its current role and checks the password timestamp. Password changes invalidate older access tokens and revoke renewable sessions. Concurrent refreshes cannot renew a revoked session, and a logout ends its session even when a refresh rotated the cookie meanwhile.

Admin-created accounts must replace their temporary password before ordinary operations. Password changes require the current password except when setting a password from the matching temporary-password session. Conditional writes preserve an overlapping admin reset. Password hashing uses Argon2id on a dedicated executor; unknown accounts undergo dummy verification. Sign-in attempts are limited per client and per account, and password-change attempts per account. At least one active admin account remains: admin demotions and deactivations run one at a time and keep another active admin.

Shared knowledge is readable by every authenticated account. Unshared uploads are visible only to their owner and admins; foreign private records return 404. PDF links are short-lived, purpose-specific JWTs issued after a visibility check, and file serving checks current document state, allows 120 requests per minute per client and returns 410 for a file missing from storage.

NGINX routes pages and API traffic on one origin, streams uploads/answers and permits 21 MiB requests for multipart overhead. Pages may be framed only by the app, every response carries `X-Content-Type-Options: nosniff`, and the Mem0 dashboard keeps the Mem0 server's operational routes private however their path is encoded. Answer Markdown renders no images, and pages load images from their own origin, data and blob URLs only. NGINX access logs omit query strings and signed file tokens. The API emits structured application logs with access logging disabled. Traced graph state carries the user ID without authentication records. Host frontend development uses the Next.js API rewrite.

Redis rate limits and each non-admin account's daily cost limit (its own, or `USER_DAILY_COST_LIMIT_USD`) protect application actions; admins have no daily limit, and their usage is recorded like any other; LiteLLM virtual-key budgets apply independently. Secrets are generated into untracked `.env`; `.env.example` lists configuration fields. Each tool connects to PostgreSQL with the role that owns its database, which admits only that role and the analytics readers granted to it.

Mem0 administration uses an independent account/session secret and an API key. Its internal owner routes require the service key, and admin mutations use the application coordinator. Providers and extraction rules are application-managed: the extraction request carries the application's rules in its system message in place of Mem0's. Management services require private or authenticated access when deployed.

Execution details: [identity](technical-documentation/main.html#identity).

## 8. Observability and analytics

MLflow records application traces, golden-set evaluations and knowledge-graph evaluations in separate experiments. Online judges sample application traces; scheduled issue detection groups findings. The executor supports one active MLflow server with non-overlapping restarts. A sampled trace whose spans have not arrived is retried for 15 minutes, then skipped. Version-pinned checkpoint behavior is tested offline; recovery retains the SDK's one-hour lookback.

Prometheus scrapes API, worker, Mem0, embedding and cAdvisor metrics. Grafana provisions dashboards and alerts from `infra/grafana`, including alerts for a worker that stops reporting metrics and for 30 minutes without worker loop or indexing-stage progress. Request latency covers API routes except health and metrics, measured to the start of streamed responses. Labels use bounded task/service values; user and document IDs belong in protected traces and logs.

Superset queries projected MongoDB analytics views and the PostgreSQL `analytics.spend` view through Trino. Direct PostgreSQL connections expose spend, MLflow experiment/run metrics and Mem0 request activity through the `analytics` schema. The `superset_ro` role can read these views but cannot read source tables or write data; Trino's PostgreSQL role also reads only analytics views. MongoDB grants Trino access only to the projected views and its schema metadata; source collections are inaccessible, including through native queries. Message text, saved memories, credentials and authentication sessions are excluded from analytics. PostgreSQL binds port 5432 to loopback for local administration. Superset initialization sets the admin password from configuration and synchronizes provisioned datasets, charts and dashboards by UUID.

Readiness checks dependencies without model inference. Worker heartbeats identify abandoned document claims. Bounded ASCII request IDs connect gateway and application logs; invalid incoming values receive generated IDs.

Execution details: [operation](technical-documentation/main.html#operation).

## 9. Frontend

Next.js App Router, TanStack Query, shadcn/ui components and shared formatting helpers form the web interface. Routes under `src/app` render features from `src/features`: auth, account, memories, graph, documents, chat and admin, in that dependency order. A feature imports only the features before it, and ESLint enforces the order. Shared components live under `src/components`; transport, authentication, query keys, document requests and domain types live under `src/lib`. Neither imports a feature.

Authentication restores the session before protected reads, and an account with a temporary password reads nothing until it is changed. Requests renew an access token about to expire before sending. Query keys come from `src/lib/query-keys.ts` and start with their resource, so a document change refreshes document lists, the knowledge graph, insights, citations and account data together. Completed answers reconcile recent messages into loaded history. Full conversation refreshes revalidate the loaded range and citation status. Failed initial reads provide retry actions, and failed refreshes retain cached content. A list page past the end moves to the last page. Admin pages show to admins only.

Account contains profile, quotas, usage and password changes. `/memories` manages saved personal memory. The shared desktop/phone account menu provides page navigation, theme selection and logout. Admin Insights filters positive and negative answer feedback by rating time and knowledge space without exposing account identity.

Chat SSE and upload progress remain separate transports with consistent session-error handling. A chat sends one question at a time; refused runs show their reason, and an answer still running after its page closed shows as in progress until it is saved. Closing the upload dialog cancels the upload in progress and the files after it. The graph canvas uses one sigma.js instance per page, with view changes applied as settings, while document/insight views use shared containers and controls. Components support keyboard interaction, narrow layouts and light/dark themes.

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
| `evaluation` | Public source corpus, golden sets, decision cases and evaluation runners |
| `postman` | API collection and environment templates |
| `docs/technical-documentation` | Engineering-guide chapters, diagrams, styles and generated HTML |
| `scripts` | Local settings generation and checks |

Each package under `apps/api/src/knowledge_assistant` owns one domain above the shared `clients`, `shared`, `settings` and `metrics`; `knowledge` holds the graph store and the identity rules that indexing, documents and spaces share. Router modules form the HTTP edge and only `main.py` imports them; the packages below the routers import one another without cycles, and no module imports another package's private names. `tests/test_architecture.py` checks these rules.

Python uses type hints, absolute imports and Ruff with a 100-character line limit and maximum complexity ten; the root `ruff.toml` configures every Python directory. Comments explain important behavior or constraints. Code and documentation describe the current system; pending proposals belong in `docs/future-work.md`.

## 12. Environments

`python scripts/configure_env.py` fills missing `.env` settings and generates secrets without replacing configured values. `LLM_MODE=live` calls providers through LiteLLM; `mock` uses canned responses. Provider keys are entered separately.

`docker compose up -d --build` starts application services. Observability and analytics use their profiles. Named volumes survive `docker compose down`; credentials must remain consistent with persisted data.

`compose.dev.yaml` mounts application sources into API, worker and Mem0. The API reloads; worker and Mem0 load source changes at process startup. Infrastructure adapters require image rebuilds. Stop NGINX and web before running the frontend development server on port 3000.

For an HTTPS tunnel, point it at NGINX, enable secure cookies and sign in through HTTPS. Domain/TLS automation and multi-replica coordination are deployment work in `docs/future-work.md`.

Size hosts from concurrent indexing, evaluation and analytics latency, anonymous memory and swap pressure. Database cache and JVM sizes are configured in `.env`. Containers use the host allocation; allocator/thread settings and shared inference avoid unnecessary per-process work.

## 13. Verification

The [README](../README.md#tests) and `AGENTS.md` list commands. Unit tests and browser fixtures run without paid model calls. Container checks exercise document lifecycle, hybrid memory CRUD, embedding cancellation and gateway routing using isolated data or stubs.

The live integration suite exercises catalog permissions, group assignment and document lifecycle through the API. Each run creates its own space and group and deletes them with their documents afterwards, and reuses two fixed accounts (`flow@example.com`, `flow-other@example.com`), whose chats it deletes and which it leaves disabled. `INTEGRATION_API_URL` selects its target; integration and evaluation share token renewal and SSE parsing. Isolated stacks use matching MongoDB databases across API, worker and Mem0, with separate storage buckets, Redis namespaces and memory storage.

Integration tests, golden-set evaluation, decision checks, graph rebuilds and conflict review can use provider credits. Run these only with explicit authorization. Golden-set accounts disable cross-chat memory to isolate cases; cases distinguish required citation pages from optional supporting context. Spreadsheet answer keys verify worksheet/page mappings and cached source cells offline, with expected answers using displayed precision and explicit missing-data or conflicting-label semantics. MLflow records model configuration and measured scores for each evaluation run.

`node apps/web/scripts/evaluate-visualizations.mjs --live` runs the visualization cases against the Compose stack. It checks document citations, content and layout edits, topic switching, unsupported data and desktop/phone layouts. Results, screenshots and JavaScript heap samples stay in `.work/visualization-evaluation`; test chats are deleted and the evaluation account is disabled after the run.
