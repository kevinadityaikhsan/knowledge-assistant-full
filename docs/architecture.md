# Knowledge Assistant architecture

Knowledge Assistant answers work questions from documents organized in shared knowledge spaces. MongoDB controls ownership and document eligibility; Neo4j supplies searchable evidence with page citations.

The [engineering guide](technical-documentation/main.html) explains execution paths. The [Postman collection](../postman/knowledge-assistant.postman_collection.json) defines the API contract, and [Compose](../compose.yaml) defines service versions and runtime configuration.

## 1. Product

Admins manage accounts, user groups, knowledge spaces and document availability. Fresh installations include a Default group and a Default space. Admins delete an empty space or group; Default stays. New accounts join Default unless an admin assigns another group; new chats initially search the Default space. Groups organize accounts independently of document spaces and do not grant access. Every account can read shared knowledge; chats and upload proposals remain owner-scoped. Catalog identifiers remain stable when names change.

Chat supports document questions, catalog questions and personal-memory controls in English and Indonesian. Answers link to evidence and the knowledge graph. Admin insights show usage by day, the documents answers rest on, and a list of what would improve answers: information the documents lack, answers rated not helpful, possible policy conflicts, and documents waiting for review.

One sidebar holds the pages, the search of chat titles, the chats and the account menu. It narrows to icons between 1024 and 1280 px and opens from a menu button below that. Explore opens on a search of every space with documents: `GET /search` returns documents whose name or summary hold the words, and the topics and facts matching them by words before those close in meaning, each space taking turns. Without a search it shows each space's documents, the topics several of them share and questions they answer, and links each topic to its view on the space's map. The map's space selector lists the spaces with documents and shows their counts; empty maps link to populated spaces. Direct graph links retain their selected scope. The map shows documents and entities, and an opened entity shows its neighbours in the same layout. The Facts view lists what the documents state under each subject, by kind, by words or for one document.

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

For PDF, Word, presentations and images, the worker performs OCR, description, page-bound chunking, embeddings, entity/fact extraction, entity resolution, graph writes, starter questions and version/conflict review. OCR uses high-detail PDF input with reasoning effort `none`; its prompt requires literal wording, diagram paths, branch conditions, only the values a chart prints, each with its category or period, and markers for unreadable text. Embedding transport failures and explicit overload responses retry within the request deadline. Facts retain their quote and source page; quote validation checks the OCR transcript, which can contain errors, rather than the PDF. Optional enrichment failures do not discard otherwise valid document evidence. Quote checks, the edition comparison and policy matrices share one markup rule (`unmarked()` in `knowledge/identity.py`): table pipes, emphasis, code marks and rules are dropped, a `>` opening a line is a blockquote marker unless a number, a currency amount or `=` follows it, and every other `>` stays a comparison.

Page-bound chunks target 3,000 characters with 400-character overlap; Markdown table continuations retain column headers. Native CSV/XLS/XLSX uses standard-library CSV, xlrd and openpyxl readers. Row evidence retains worksheets, cell ranges, headers, source values, display formats and formula/cache/error state. Formulas are read without execution. Parsing and evidence sizes are bounded, and worksheet/page counts must agree. A workbook's evidence follows the shape of each worksheet. A worksheet with a data table is queried with SQL, and search holds one passage of its titles, headers and footnotes, where definitions and caveats are written. A label column whose distinct values average 40 characters or more holds text, so search reads each of its distinct values once, in the row where it first appears; those rows form passages of consecutive rows under the table's title and headers, each citing one cell range. A worksheet region without a table adds its rows to search in groups. Fact extraction reads the table passages and worksheet text and leaves data rows to SQL, so a workbook joins the graph through its titles, headers and notes without per-cell facts.

Graph data is prepared as inactive before publication. Retrieval checks current MongoDB status as well as graph labels. A replacement requires the confirmed predecessor IDs and publishes before retiring those versions. Version comparison reviews changed passages with the model, leaving table rows to the table comparison, and compares every table of a workbook in code: both originals are laid out again, tables matched by worksheet, rows by their labels and values by column header.

Activation uses monotonic search revisions. Failed graph synchronization leaves a repair marker, and an indexing attempt that fails or returns to review removes its graph data and conflicts under one. Retirement records the final status before graph/file cleanup; failures remain marked for worker maintenance. Unfinished upload reservations and orphan document artifacts are reconciled after one hour.

The worker retries indexing up to three attempts, failing a client error such as an invalid workbook at once, and recovers claims whose heartbeat expires. A failed loop pass or heartbeat write is logged and retried on the next poll or beat. Container init forwards stop signals and reaps child processes. It runs as one indexing worker; multiple workers require fenced claim ownership. Rebuilds require an empty indexing queue and prepare replacement knowledge before switching facts in one transaction.

Execution details: [document lifecycle](technical-documentation/main.html#documents), [indexing](technical-documentation/main.html#indexing), [consistency](technical-documentation/main.html#consistency).

## 5. Chat

[Prompt quality](prompt-quality.md) defines the review standard for model instructions, decision criteria and imported guidance.

Users organize private conversations into ordered sections or Recent, with no per-account cap on saved chats. Chats appear newest first within each section. Moving a chat preserves its activity time; deleting a section returns its chats to Recent. Each conversation searches selected knowledge spaces or up to five active documents, whose spaces it then uses. Room and message operations check ownership, and lists load in pages.

An answer request acquires the room's renewable Redis lease, saves the user message, prepares conversation context and analyzes intent. Jev decides eight typed questions in one call: scope, safety, language, intent (`knowledge`, `catalog`, `memory`), reasoning effort, whether the message follows the chat's latest visual, whether a visual answers it better than sentences and whether it can be searched as written. The language is the one a message asks for, else the one it is written in, and it sets the answer prompt's language, the fixed refusal and memory replies, and the notation of numbers in query results and visuals. Every suggested question a reader is shown, those offered after an answer included, is in the language set on the Account page (`suggestion_language`, `en` or `id`). The latest visual reaches analysis as its saved state. A message that follows it keeps it as the visual to change, links the new answer to it as a version and gets its tables again under the same aliases; any other message carries nothing of it over. When the chat has a visual, an uncertain answer to that question falls back to full analysis. A knowledge question that can be searched as written needs no rewriting; for the others, rewriting resolves genuine references without carrying unrelated restrictions into a new topic. Knowledge questions combine passage vectors, full-text hits and fact vectors through reciprocal rank fusion while ranking up to six candidate spreadsheet table schemas in scope without loading database files. MongoDB eligibility filters the candidates, and Jev judges each remaining passage on its own for whether it states something the answer needs. Passages it judges relevant become the sources, most relevant first, up to 28,000 characters, and the subjects of a question about several take turns. An answer is written from evidence that was searched and judged completely: a call that still fails after its retries fails the answer. When no passage is judged at least 0.5 relevant and no spreadsheet table fits, one catalog-guided query refinement and retrieval follow within the same scope. Explicit effort overrides take precedence. Catalog questions use document descriptions, and memory commands use owner-scoped operations.

Indexing normalizes each worksheet's tables into a DuckDB file stored with the document. A worksheet holds one table per named Excel table range, and its other cells split into stacked tables where a blank row is followed by a row of words over the numbers below, directly or under a title or upper header, after a table above; an unnamed Excel table takes its number; each table keeps its region through passages, cards and version comparison. Header rows, label and value columns, carried-down headings, labels merged down several rows and notes are read from the layout, off the event loop; cells holding errors are not numbers. The analysis model confirms, once per table, each column's SQL name, its type from a closed set (`percent`, `count`, `amount`, `measure` or `mixed` for measures; `period`, `ordinal`, `category` or `text` for labels), a short label for people, the unit of an amount or measure and the period its header names, along with header rows written as numbers such as years, and group, subtotal and total rows. For a table with a `mixed` column it names the label or heading that gives each row's measure, and every stored row, totals included, takes that measure's type as `row_unit`; rows left without one get one correction request. Header-derived names stand when it cannot confirm a table or the table is wider than 200 columns. Displayed text is stored only for formats the reader understands, such as multi-section, quoted, locale-tagged Rupiah and scaled formats. Rows record whether the sheet's author hid them, which a filter or a closed group does not, and cards mark hidden columns. Each table has an embedded schema card in MongoDB, and a workbook's cards are trimmed of row labels, then samples, to fit 12 MiB of its document record, or refused. During retrieval, `tables/discovery.py::discover()` ranks up to six in-scope schema cards: those whose worksheet or title the question names as a whole, then those with a row label named word for word, then those Jev judges most relevant, enforcing a 100-spreadsheet scope cap. Inside the unified answering loop (`chat/generation.py`), `TableSession` serves `DescribeTable` from card metadata and lazily opens a locked in-memory read-only DuckDB `Workspace` on the first `RunSql` call (one thread, 256 MB, five seconds, 100 rows, 500 characters per text value), detaching and removing temporary files before querying and interrupting/closing through `shared/tasks.finish()`. Markdown tables in the retrieved passages (`tables/passages.py`) join the same workspace as read-only tables `p1`, `p2` and so on: the header row names the columns, a `%` makes `percent`, a currency makes `amount` and year headers name periods; numbers read with the separators the table uses consistently, and a table that mixes them stays text; parentheses mean negative and a lone dash means missing; a row labelled Total, Jumlah or All is a total. Briefs list passage tables beside workbook tables with each column's type, label, unit and period, and the two best workbook tables and every passage table list up to 30 rows by label. A single-table projection selecting `_row` registers as a `stored` result whose columns keep their type, worksheet cell letters and displayed text, with each row's kind, visibility and unit. Other queries register as `computed` results, in which `SUM`, `AVG`, `MIN` and `MAX` of one column keep its type (a `mixed` column's become `measure`), `COUNT` is a count, and other expressions take the type the call declares or `measure`. Queries over a worksheet cite one numbered source, shared by every query on that worksheet in one answer; queries over passage tables cite their passages. The source keeps the rows its queries return as excerpts the citation shows: the sheet row, column letter and displayed text of a `stored` result's cells, stored columns read without their rows, or a calculated result as worked out. Queries reading the same columns join their rows in one excerpt, and one that found no rows is left out.

The web uses CopilotKit's provider, runtime and activity renderer. Its authenticated `/api/copilotkit` route forwards AG-UI runs to FastAPI's `/api/v1/agent/run`; the named-SSE message endpoint serves prose through the same answer engine. The answer loop in `chat/generation.py` (up to eight tool calls) binds only the tools its scope supports: `DescribeTable` and `RunSql` when tables exist, `Visualize` when the client renders visuals and tables exist, `CompareClauses` when passages exist, and `generateSandboxedUi` (with cached OpenIntelligentUI MCP guidance) when passages exist or the visual to change is a diagram. Its guidance holds the draw rule: draw when Visualize is on, when the question asks in any words for a chart, table, visual or overview, or when Jev judges that a visual answers the message better than sentences; every other answer gets prose. An answer expected to hold a visual is written by the `visualize` alias, any other by `chat`. `Visualize` (`visualizations/charts.py`) takes one view, or two or three for an overview, each with its question, a task (`compare`, `trend`, `share`, `breakdown` or `table`), one SQL query, `x`, `y` and optional `series`, `focus`, `form`, computed column types and `measure`. The server runs each query through `TableSession` and checks the result against the call: missing columns, a focus that names no item, fewer than two items (answered with the parts and peers the table holds), a trend that skips period columns, values of different units, parts that do not make their whole and two items under one label are refused with their reason and options. Total rows, and a count or amount equal to the other items' sum, are drawn as references, labels lose their footnote marks, a chart keeps its largest ten of more than twelve items and a table its first 50 rows. After a second refusal the loop drops `Visualize`, and after a drawn visual the next turn writes the prose and calls no tools, so a single view takes two answer-model turns when the brief suffices. `visualizations/design.py` turns the task, the column types and the result's shape into a render spec: ranked horizontal bars for one value column, grouped bars or a dumbbell for two or three periods, a line for three or more periods (small multiples when one axis would flatten the lines), ranked parts or stacked bars for shares, a table, or a stat tile for one value in an overview. Bars start at zero with their values at the tips, lines fit their range, a focus takes the accent and the rest the neutral, series keep their colors across follow-ups, and line ends are labelled only where they stand apart. The caption reads `{measure} ({unit}) · {scope} · [n] {locator}` with any caveat, such as `10 of 24`. Code computes the facts the prose may use at displayed precision, and the visual saves its state (question, task, query, the tables it read under their aliases, `x`, `y`, `series`, `focus`, form, item labels and series colors) with the prose numbers found in neither the results, the facts, the question nor a cited passage. `CompareClauses` (`visualizations/matrix.py`) keeps each cell's quotation only where it is found under its heading.

MongoDB stores ordered answer parts, verified visual and diagram snapshots, source references, usage and control selections. Once source eligibility is confirmed, `AnswerRun` emits ready `ACTIVITY_SNAPSHOT` events after streamed prose so live runs and saved run-ID replays follow the same protocol sequence. Native visuals render inline via `VisualCard`, which draws the render spec with Apache ECharts SVG and resolved theme tokens (`lib/chart-options.ts`) and makes no design decision of its own. The chart and its caption line show; `Table`/`Chart`, `Copy`, `Download` (PNG, PDF, Word, CSV) and `Expand` appear on hover and keyboard focus and stay visible on touch screens. The card's accessible name is the saved title and its description the facts, and arrow keys read a chart's marks. Overview views sit two to a row when the card is at least 700 pixels wide, all in one row from 1,100 pixels, and stack below 700. `Expand` opens the `VisualizationViewer` with the larger view, cell addresses in the table view, the query, versions and `Adjust`; exports add the saved title and the document name. Dense clause matrices (at least 8 verified points or over 1,200 characters) add `Verbatim`/`Scannable` reading and live keyword filtering. The desktop chat list starts open and toggles by click; the full-height visualization sidebar starts closed and opens on hover, tap or keyboard use. Control updates use revision compare-and-swap checks, and completed run IDs replay saved outcomes without inference.

Generated interfaces run in opaque Websandbox iframes with application and series colors, continuous body measurements for sizing and activity-bound state bridges. Pinned Chart.js and D3 assets support rendering; Dagre computes connected-diagram geometry from measured labels. Authoring selects a readable layout for the viewport, and figure captions attribute diagram evidence without repeating citations in every node. External requests, navigation, nested frames and forms are blocked. Browser isolation supplies no hard CPU/memory quota or factual validation. The web process coordinates active runs; MongoDB restores completed conversations. Active-run recovery and cross-replica coordination are [future work](future-work.md#multi-replica-coordination).

Conversation context combines a persisted summary with recent complete turns. At `CHAT_COMPACTION_TOKENS` (16,000 estimated tokens by default), the graph streams compaction progress and summarizes older turns before analysis. A validated summary advances the stored cursor with compare-and-swap; recent turns and the full transcript remain available. Compaction usage belongs to the current answer. Retrieved evidence and selected UI source have separate size bounds.

Mem0 stores durable user facts and preferences across conversations using the shared embedding service and Qdrant. Saved text is untrusted context: current requests take priority, and company facts require document evidence. The Saved memories page and chat support inspection, explicit saves, edits, forgetting, clearing and enable/disable controls. New writes have a configurable 100-memory limit; recall has a two-second wait budget.

One Mem0 writer serializes SDK and SQLite writes; reads run alongside it, so recall and listings never wait for a write. MongoDB learning jobs resume after interruption, permit two extraction attempts and charge returned usage to the source answer and room. A job keeps what it learned only while the account is active, memory stays on, nothing changed since it was scheduled and its chat still exists; otherwise it removes what it added and restores the memories it merged into. A stopping service finishes the job and writes in progress and closes its engine after the reads in progress; later requests find saved memory unavailable. Extraction sees the account's saved memories and no earlier messages. Repeated facts merge provenance; optional source-memory deletion retains facts also saved elsewhere. Forgetting removes active recall while transcripts and internal history remain stored.

Execution details: [chat](technical-documentation/main.html#chat), [retrieval and evidence](technical-documentation/main.html#evidence).

## 6. Models

[LiteLLM configuration](../infra/litellm/config.yaml) defines task aliases. [Pricing](../apps/api/src/knowledge_assistant/usage/pricing.py) defines application billing for those aliases; missing upstream prices are also configured in LiteLLM. Both sources change together.

| Model | Work |
|---|---|
| TypeSafe `jev-1.14.0` | Probabilistic chat decisions and entity-merge judgments |
| OpenAI `gpt-6-luna` | Cited answers in prose, analysis fallback, table structure and SQL queries, OCR, descriptions, version/conflict review, coverage, titles and memory |
| OpenAI `gpt-6.1-terra` | Cited answers with visuals, graph extraction, document questions and evaluation judging |
| EmbeddingGemma 2 | Shared 768-dimensional document/query embeddings on CPU |

Only LiteLLM holds provider credentials. API, worker, evaluation and MLflow use separate budgeted virtual keys; `litellm-init` keeps each configured key and updates its budget, and a changed key replaces the one under its alias; only a key LiteLLM reports missing is created again. A timed-out model call is not repeated on its tier. OCR, extraction, suggestions, review and answer coverage use OpenAI's Flex tier, at half price, and a failed Flex call falls back to the alias's standard-tier twin (`<alias>-standard`), while calls a person waits on stay on the standard tier. Callbacks record returned token usage, provider cache usage, cost at the tier each response reports and latency. Owners and admins can see usage fields.

The embedding service pins the model revision and uses float32 weights and one encoder worker. It encodes each request in batches of at most 1,024 padded tokens and 32 texts, so short texts such as facts and entity names share an encode while each long passage is encoded alone, which keeps peak memory at one passage's. Questions go before indexing work, which waits between its batches, so a question asked during indexing waits for one batch at most. It admits eight requests that callers still await and refuses more with retry information; a caller that disconnects frees its place at once, and its encode stops after the current batch. The API caches 1,024 query vectors and shares concurrent misses; failures remain retryable and cancelled waiters do not cancel shared inference.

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

Account contains profile, quotas, usage and password changes. `/memories` manages saved personal memory. The account menu at the foot of the sidebar provides page navigation, theme selection and logout. Admin Insights applies one period and one knowledge space to every part of the page and exposes no account identity.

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
