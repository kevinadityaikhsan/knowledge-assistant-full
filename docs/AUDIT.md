# Codebase Audit Report

## 1. Executive Summary and Scope

This report presents a codebase audit of the Knowledge Assistant repository (`apps/api`, `apps/embedding`, `apps/web`, `infra/`, `scripts/`, `evaluation/`, `compose.yaml`, `compose.dev.yaml`, and CI configuration) focused on implementation bugs, inter-process and intra-process race conditions, cross-store consistency gaps (MongoDB, Neo4j, RustFS/S3, Redis, PostgreSQL, Qdrant, SQLite), security and isolation flaws, resource leaks, and operational failure points.

After the initial static audit, findings were empirically validated against the running 22-service Docker Compose stack (`LLM_MODE=live`, `web` rebuilt at `11:52 UTC` with current post-audit frontend changes, `api`/`worker`/`mem0` running current source mounts) without modifying repository code and without triggering destructive outages or paid bulk LLM evaluations. Post-audit code updates fixed several originally reported bugs while introducing new regressions and exposing inaccuracies in static assumptions.

Each active finding is tagged with its verification basis:
- **Confirmed live:** Triggered directly against live HTTP endpoints, containers, Playwright browser sessions, or databases/message brokers.
- **Partially confirmed live:** Core mechanism or subset of claims verified live; remaining branches verified statically (or trigger conditions refined from live observation).
- **Code-verified:** Confirmed present in current live container/repository source where triggering requires destructive fault injection or paid LLM runs.

### Intentional Exclusions

Items explicitly documented as known shortcuts or pending architecture work in `docs/future-work.md` or inline `# shortcut:` comments were excluded as primary findings unless the code violates its own documented contract:
- Multi-worker indexing claim ownership tokens / fenced indexing writes (`worker.py:84`, `docs/future-work.md:52`).
- Concurrent upload-slot reservation before PDF conversion (`documents/router.py:138`).
- Progress watchdog for stalled indexing calls (`worker.py:73`).
- Full-history normalized question lookup (`docs/future-work.md:17`).
- Multi-replica CopilotKit active-run coordination and multi-replica Mem0 writer locking (`docs/future-work.md:49-53`).
- Regular-user visibility of `inactive` documents (`documents/service.py:25`).

### Severity Summary

| Severity | Active Count | Refuted / Fixed Since Static Audit | Focus |
|---|---:|---:|---|
| Critical | 4 | 1 (`C-04`) | Silent graph corruption, billing/cap bypass, prompt-guard bypass, auth logout resurrection |
| High | 27 | 3 (`H-09`, `H-10`, `H-19`) + 1 downgraded (`H-01` -> `L-17`) | Cross-store races, security/least-privilege gaps, crash paths, memory/queue exhaustion, operational blind spots |
| Medium | 36 | 0 removed (2 new added: `M-35`, `M-36`; several narrowed/adjusted) | State desynchronization, partial cleanup failures, table/graph regressions, UI/analytics defects |
| Low | 16 | 1 (`L-02`) + 3 added (`L-15`, `L-16`, `L-17`) | Minor UX defects, hidden-sheet PDF leakage, unshielded cleanup, redundant work, broken standalone checks |
| **Total Active** | **83** | **5 retired** | |

---

## 2. Critical Findings

### [C-01] Terminal indexing failures and post-write rollbacks permanently orphan active/inactive Neo4j graph data and uninitialized Entity nodes
- **Verification:** Partially confirmed live (live Neo4j rolled-back transaction confirmed `graph_store.MENTIONED` aggregates `:InactiveChunk` descriptions; worker-kill fault injection not executed).
- **Category:** Cross-Store Consistency / Failure Point
- **Files:**
  - `apps/api/src/knowledge_assistant/indexing/pipeline.py:111-129, 182-259`
  - `apps/api/src/knowledge_assistant/worker.py:82-110, 192-228`
  - `apps/api/src/knowledge_assistant/indexing/graph_store.py:200-209, 250-260`
  - `apps/api/src/knowledge_assistant/indexing/conflicts.py:56-83`
  - `apps/api/src/knowledge_assistant/indexing/resolve.py:37-45, 144-169`
- **Trace and Trigger:**
  1. `_finalize()` (`pipeline.py:114-129`) calls `set_searchable(str(document["_id"]), True)` in Neo4j (relabeling `:InactiveChunk`/`:InactiveFact` to active `:Chunk`/`:Fact`) before `change_status(document, ("processing",), "indexed", ...)` in MongoDB.
  2. If `change_status()` fails on a transient MongoDB error or the worker dies between lines 114 and 117 on attempt 3 (`MAX_ATTEMPTS = 3`), `handle_failure()` or `requeue_abandoned()` marks the document `"failed"` in MongoDB without removing or deactivating its Neo4j nodes or setting `cleanup_pending: True`.
  3. Similarly, any failure after `write_stage` (`pipeline.py:228`) on attempt 3 — or inside `write_knowledge()` (`graph_store.py:206-208`) after `execute_write(work)` creates stub `:Entity` nodes (`id`, `space_id`, `name`, `type` only, with `keys`, `aliases`, `embedding`, `document_ids` null) and before `refresh_entities()` completes — leaves orphaned graph data with no `cleanup_entities` repair marker.
  4. If `confirmed_versions()` at `pipeline.py:243` raises `REPLACE_CONFIRMATION_REQUIRED` after `write_stage`, `handle_failure()` (`worker.py:194-211`) moves the document back to `"pending_review"` while leaving its `:InactiveChunk`, `:InactiveFact`, `[:MENTIONS]`, and `:Entity` nodes in Neo4j.
- **Impact:**
  - Failed documents left with active `:Chunk`/`:Fact` labels permanently occupy top-K vector/fulltext slots in `retrieval/search.py` before MongoDB eligibility filtering (`search.py:127`), starving real indexed documents, and enter `indexing/conflicts.py` (`CANDIDATES` / `SIMILAR_STATEMENTS` never verify MongoDB status).
  - Orphaned `:InactiveChunk` mentions are still aggregated by `graph_store.py:MENTIONED` (`line 70`) into shared `:Entity` metadata, polluting entity resolution (`resolve.py`), `GRAPH_QUERY`, and space entity search.
- **Why Existing Safeguards Fail:** `pipeline.py:187` (`remove_document`) runs only at the start of a retry attempt; terminal `"failed"` and `"pending_review"` records never retry automatically, `finish_cleanup()` only handles `cleanup_pending: True`, and `write_knowledge()` never persists `cleanup_entities`.

### [C-02] Deleting a chatroom while a visualization answer is in-flight crashes `AnswerRun.save()` with 404 before persisting or billing usage (daily cost cap bypass)
- **Verification:** Confirmed live (running `AnswerRun.save()` with a completed visualization inside the live `api` container against a soft-deleted room raised `ApiError(404, "NOT_FOUND")` inside `visual_fields()`, inserting `0` messages and leaving room `usage` at `0.0`).
- **Category:** Race Condition / Billing and Quota Bypass
- **Files:**
  - `apps/api/src/knowledge_assistant/chat/stream.py:259-272, 274-330, 433`
  - `apps/api/src/knowledge_assistant/chatrooms/service.py:29-38, 64-69`
  - `apps/api/src/knowledge_assistant/usage/totals.py:15-51`
- **Trace and Trigger:**
  1. A user sends a high-effort visualization request (`reasoning_effort: "high"`, `visualization_requested: true`, up to 16,000 completion tokens).
  2. While the answer streams, the user calls `DELETE /api/v1/chatrooms/{id}`. `delete_chatroom` sets `deleted_at = now()` without acquiring the chatroom's Redis answer lock.
  3. The model completes with `run.status = "completed"` and `run.visualization` populated.
  4. In `finally:`, `answer_data` calls `run.save(title)` (`stream.py:433`). `save()` calls `await self.visual_fields()` (`line 285`) before `messages.insert_one(...)` (`line 289`) and `chatrooms.update_one(..., {"$inc": usage})` (`line 324`).
  5. `visual_fields()` calls `visuals.get_owned_chatroom(...)` (`line 262`), which requires `"deleted_at": None` and raises `ApiError(404, "NOT_FOUND")`.
- **Impact:** `run.save()` aborts before writing the assistant message or incrementing room usage. Because `check_daily_cap()` (`usage/totals.py:17-44`) aggregates `messages.usage.cost_usd`, the turn's entire LLM spend is unrecorded, allowing repeated daily-cap bypass at `$0` recorded spend.
- **Why Existing Safeguards Fail:** Soft deletion intentionally preserves usage history, but `visual_fields()` enforces active-room lookup inside `save()` ahead of persistence with no exception handling.

### [C-03] `POST /api/v1/agent/run` injects up to 60 KB of untrusted client-supplied `tools` and `context` directly into `generate`, bypassing `guard` limits and `analyze`'s `unsafe` classifier
- **Verification:** Confirmed live (adjusted): live `POST /api/v1/agent/run` accepted 15 KB `tools` + 30 KB `context` returning HTTP 200 SSE `RUN_STARTED`; `analysis.decision_context()` omits both (`decision_has_injected: false`), while `generation.py:84` prefixes `Frontend design context (untrusted):` before injecting up to 40 KB raw JSON into the system prompt and binding the client `tools` schema verbatim at `generation.py:98`.
- **Category:** Security / Prompt Injection and Token Amplification
- **Files:**
  - `apps/api/src/knowledge_assistant/chatrooms/router.py:301-308`
  - `apps/api/src/knowledge_assistant/chat/stream.py:184-185`
  - `apps/api/src/knowledge_assistant/chat/analysis.py:152-170, 299-319`
  - `apps/api/src/knowledge_assistant/chat/generation.py:84-86, 97-98`
- **Trace and Trigger:**
  1. A client submits `POST /api/v1/agent/run` with a benign `messages[-1].content`, `forwardedProps.visualization_requested = true`, a 20 KB `tools[0]` (`name: "generateSandboxedUi"`) carrying adversarial instructions in `description`/`parameters`, and up to 40 KB of adversarial entries in `context`.
  2. `guard.format_problem` (2,000-char limit) and `guard.repeat_problem` inspect only `messages[-1].content`.
  3. `decision_context()` (`analysis.py:299-319`) and `analyze_question()` never receive `frontend_tools` or `frontend_context`, so Jev's `unsafe` guard evaluates to `False`.
  4. `authoring_context()` (`generation.py:84-86`) appends raw serialized `frontend_context` (with only a plain-text `(untrusted)` header) straight into the system prompt, and `respond()` (`line 98`) binds the client-supplied `tools` schema verbatim via `model.bind_tools(tools, ...)` with no schema verification against the server's fixed `UiCode` contract (`visualizations/models.py:10-25`).
- **Impact:** Bypass of the `unsafe` prompt-injection classifier via tool descriptions and system-prompt context JSON, ~30x input-token amplification on the `chat` reasoning model beyond the 2,000-character guard, and client-induced upstream 400 errors via malformed tool schemas.
- **Why Existing Safeguards Fail:** `run_agent` validates only tool name and raw byte sizes; `analyze` never inspects `tools`/`context`; `generation.py` relies on a passive `(untrusted)` label for `frontend_context` and trusts the client's tool schema instead of binding a server-owned definition.

### [C-05] Logout races with in-flight `/auth/refresh` rotation, leaving sessions unrevoked in MongoDB and potentially resurrecting the refresh cookie
- **Verification:** Confirmed live (against live API with 2 ms stagger: `POST /api/v1/auth/refresh` returned `200` issuing `R2`, `POST /api/v1/auth/logout` with `R1` returned `204`, and replaying `R2` against `POST /api/v1/auth/refresh` afterwards still returned `200`).
- **Category:** Race Condition / Authentication and Session Management
- **Files:**
  - `apps/api/src/knowledge_assistant/auth/router.py:47-96`
  - `apps/web/src/lib/auth.tsx:54-59`
  - `apps/web/src/lib/api.ts:27-30, 52-69`
- **Trace and Trigger:**
  1. `refreshAccessToken()` (`api.ts:52-69`) holds Web Lock `"knowledge-refresh"` while calling `POST /api/v1/auth/refresh`, which rotates the session's `token_hash` in MongoDB from `hash(R1)` to `hash(R2)` and sends `Set-Cookie: refresh_token=R2` (`auth/router.py:62-79`).
  2. `logout()` (`auth.tsx:54-59`) calls `POST /api/v1/auth/logout` without acquiring `"knowledge-refresh"` or awaiting `refreshing`.
  3. On the backend, `logout()` (`auth/router.py:87-96`) revokes solely by `{"token_hash": hash_refresh_token(raw)}`.
  4. When a background refetch initiates `/auth/refresh` with `R1` and logout fires before it finishes, both requests carry `R1`. If `/auth/refresh` writes `hash(R2)` first, `/auth/logout` matches 0 documents and leaves the rotated session active for 7 days; if `/auth/refresh` completes last in the browser, `Set-Cookie` restores `R2`.
- **Impact:** Server-side session revocation fails silently (`204`), and reloading or opening a new tab automatically signs the logged-out user back in.
- **Why Existing Safeguards Fail:** `oneTabAtATime` only wraps `refreshAccessToken()`, not `logout()`, and `api.ts:57` only guards the in-memory JS access token, not browser cookie updates or MongoDB revocation.

---

## 3. High Findings

### [H-02] `PATCH /chatrooms/{chatroom_id}` allows changing `space_ids` without clearing `documents` scope, leaking out-of-space documents and breaking hybrid retrieval/tables/visualizations
- **Verification:** Confirmed live (`PATCH /chatrooms/{id}` changing `space_ids` to `School operations` returned `200` while retaining `documents` from `Public financial reports`; live `ret_search.search()` returned 2 chunks from the out-of-space document, `ret_catalog.catalog_sources()` returned it, and `visualizations.service.active_sources()` returned `[]`).
- **Category:** Authorization / Scope Invariant Violation
- **Files:**
  - `apps/api/src/knowledge_assistant/chatrooms/router.py:166-207`
  - `apps/api/src/knowledge_assistant/retrieval/search.py:31-36, 54-59, 114-117`
  - `apps/api/src/knowledge_assistant/retrieval/catalog.py:52-54`
- **Trace and Trigger:** Calling `PATCH /api/v1/chatrooms/{id}` with `{"space_ids": [SpaceB]}` on a room scoped to `[D1]` in `SpaceA` updates `space_ids` while leaving `documents = [D1]`. Scoped vector/fact/catalog queries filter solely by `$document_ids`, returning `SpaceA` content while `FULLTEXT_QUERY`, `GRAPH_QUERY`, `tables.enrich()`, and `active_sources()` filter by `space_id`, returning empty results or failing visualizations.
- **Impact:** Violates space isolation while silently breaking full-text/graph retrieval, spreadsheet reasoning, and visualizations.
- **Why Existing Safeguards Fail:** Only the web UI hides `SpaceChips` when documents are selected; the API neither clears `documents` nor enforces `space_id` on document-scoped queries.

### [H-03] Neo4j `FULLTEXT_QUERY` crashes the entire retrieval pipeline on unescaped Lucene boolean operators (`AND`, `OR`, `NOT`) and whitespace-only `catalog_topic`
- **Verification:** Confirmed live (live Neo4j raised `ClientError: Neo.ClientError.Procedure.ProcedureCallFailed` / Lucene `ParseException` on `rankings("WHY NOT", ...)`, `rankings("A AND OR B", ...)`, and `catalog_sources(" ", ...)`).
- **Category:** Logic Bug / Availability
- **Files:**
  - `apps/api/src/knowledge_assistant/retrieval/search.py:38-43, 73-78, 104-111`
  - `apps/api/src/knowledge_assistant/retrieval/catalog.py:55-59`
- **Trace and Trigger:** `LUCENE_SPECIAL` escapes punctuation only, leaving uppercase `AND`, `OR`, `NOT` active in Lucene syntax (`"WHY NOT"`, `"A AND OR B"`), and whitespace-only `" "` passes `if not topic:`.
- **Impact:** `gather_calls()` cancels parallel vector, fact, and graph branches on the exception, failing the entire chat answer with `UPSTREAM_ERROR`.
- **Why Existing Safeguards Fail:** `lucene_escape()` omits keyword escaping/casefolding, and `FULLTEXT_QUERY` errors are unhandled.

### [H-04] `saved_response` breaks idempotent `run_id` replay with `409 RUN_CHANGED` on identical retries
- **Verification:** Confirmed live (`POST /api/v1/agent/run` with identical `runId` and `visualization_id=None` against a saved turn whose `visualization_parent_id` was populated returned HTTP `409 RUN_CHANGED`).
- **Category:** Logic Bug / Protocol Idempotency
- **Files:**
  - `apps/api/src/knowledge_assistant/chatrooms/router.py:430-451`
  - `apps/api/src/knowledge_assistant/chat/graph.py:133-155`
  - `apps/api/src/knowledge_assistant/chat/evidence.py:161-166`
  - `apps/api/src/knowledge_assistant/chat/stream.py:234, 259-272, 291-322`
- **Trace and Trigger:** `saved_response()` compares request `body.visualization_id` / `visualization_activity_id` against post-execution `saved.get("visualization_parent_id")` / `visualization_parent_activity_id`, which mutate on implicit visual edits, topic switches to prose, failed turns, or cleared targets.
- **Impact:** Retrying an identical `/api/v1/agent/run` request with the same `run_id` fails with `409 RUN_CHANGED` instead of replaying.
- **Why Existing Safeguards Fail:** Request-idempotency fields are conflated with post-graph mutated visualization lineage fields.

### [H-05] Single-threaded Argon2id `_password_worker` with unbounded `LoginBody` fields enables unauthenticated login DoS; mutual admin demotion enables last-admin lockout
- **Verification:** Confirmed live (50 KB email/password login wrote a 50,047-byte key `rl:login:...` to Redis; 3 concurrent unknown-email logins serialized from `0.066s` single to `0.226s` total; 8 consecutive wrong `/api/v1/me/password` requests all returned `401` with no 429; two concurrent `PATCH /users/{other}` requests returned `[200, 200]`, demoting both temp admins to `"user"`).
- **Category:** Security / Availability / Race Condition
- **Files:**
  - `apps/api/src/knowledge_assistant/auth/passwords.py:14, 23-28`
  - `apps/api/src/knowledge_assistant/auth/router.py:28-44`
  - `apps/api/src/knowledge_assistant/users/router.py:34-36, 101-125, 164-181`
- **Trace and Trigger:** `LoginBody` lacks `max_length`, `/auth/login` rate-limits solely by `email` (5/min) with no IP/global throttle while running dummy Argon2id on `max_workers=1`, `/me/password` lacks credential-specific throttling, and `update_user` only blocks self-demotion (`user["_id"] == admin["_id"]`).
- **Impact:** Unauthenticated global authentication DoS and permanent administrative lockout under concurrent admin updates.
- **Why Existing Safeguards Fail:** Per-email rate limiting ignores distinct emails and multi-MB strings, and admin demotion performs no last-active-admin invariant check.

### [H-06] Stale TanStack Query cache can leak User A's private data to User B across logout/login on the same browser
- **Verification:** Code-verified (`auth.tsx`, `providers.tsx`, `chat-page.tsx`, `chatroom-view.tsx`; exact post-logout in-flight mutation race not triggered live).
- **Category:** Security / Privacy Race Condition
- **Files:**
  - `apps/web/src/lib/auth.tsx:31-36, 47-59`
  - `apps/web/src/components/providers.tsx:13`
  - `apps/web/src/components/chat/chat-page.tsx:159, 192, 197`
  - `apps/web/src/components/chat/chat-runtime.tsx:104, 110`
  - `apps/web/src/components/chat/chatroom-view.tsx:29, 289`
- **Trace and Trigger:** An in-flight mutation completing after `logout()`'s `queryClient.clear()` writes directly into non-user-scoped keys (e.g. `["chat-sections"]`). `login()` never clears `queryClient` or module-global `firstQuestions`.
- **Impact:** Cross-account UI leakage within `staleTime` (10s) or on matching room IDs on shared browsers.
- **Why Existing Safeguards Fail:** Cache clearing runs only on `logout()`/`onSessionEnded()`.

### [H-07] PostgreSQL superuser shared across all four services and incomplete privilege isolation on analytics roles
- **Verification:** Confirmed live (live Postgres `pg_roles` reports `knowledge` with `rolsuper=true, rolbypassrls=true` and `trino_ro` with `noinherit=false`; `PUBLIC` leaves `CONNECT` on `postgres` and `TEMP` on `superset` enabled for both `trino_ro` and `superset_ro`; `SET ROLE superset_ro; RESET default_transaction_read_only; CREATE TEMP TABLE audit_verify_tmp(x int)` succeeded; `superset` container env exposes 7 secret/URI variable names including `POSTGRES_TRINO_PASSWORD`, `POSTGRES_SUPERSET_PASSWORD`, `SUPERSET_ADMIN_PASSWORD`, `SUPERSET_SECRET_KEY`).
- **Category:** Security / Least-Privilege Violation
- **Files:**
  - `compose.yaml:37-38, 42-52, 239, 335, 376, 504-511`
  - `infra/postgres/initdb/01-databases.sh:5-10`
  - `infra/superset/configure_postgres.py:56-107`
- **Impact:** Compromise of any Postgres-backed service escalates to cluster superuser; analytics read-only roles can connect across databases and create temporary tables.
- **Why Existing Safeguards Fail:** `check_postgres.py` does not test superuser isolation, cross-database `CONNECT`, or `CREATE TEMP TABLE`.

### [H-08] Concurrent admin deletion of a predecessor races with `_finalize()`, crashing after publication and leaving remaining predecessors live
- **Verification:** Code-verified (`indexing/pipeline.py`, `documents/router.py`, `documents/service.py`, `worker.py`; in-flight indexing vs deletion race not run).
- **Category:** Race Condition / Document Lifecycle
- **Files:**
  - `apps/api/src/knowledge_assistant/indexing/pipeline.py:111-137, 240-259`
  - `apps/api/src/knowledge_assistant/documents/router.py:357-373`
  - `apps/api/src/knowledge_assistant/documents/service.py:151-181, 196-212`
  - `apps/api/src/knowledge_assistant/worker.py:257-262`
- **Trace and Trigger:** Deleting an `"indexed"` predecessor `V1a` while `V2` runs causes `retire(V1a, KNOWLEDGE_STATUSES, ...)` inside `_finalize()` to raise `ApiError(409, "INVALID_STATE")` after `V2` is already published, aborting retirement of `V1b` and skipping `DOCUMENTS_PROCESSED`.
- **Impact:** Superseded versions remain searchable alongside `V2`; pre-compare deletions corrupt change summaries.
- **Why Existing Safeguards Fail:** `delete()` permits deleting predecessors during replacement indexing, and `_finalize()` does not ignore already-deleted versions.

### [H-11] Remaining spreadsheet parser and upload flaws: ZIP bomb `file_size` bypass, untruncated `sheet.merged`, >200-char filename rejection, and 0-page PDF acceptance
- **Verification:** Partially confirmed live / partially fixed in current code. Five original sub-items are fixed in current `spreadsheets.py` (see Section 6); four issues remain confirmed live:
  1. `clean_filename()` (`conversion.py:44`) still slices `name[:200]` before extension check (live 220-char `.pdf` upload returned `415 UNSUPPORTED_FILE_TYPE`).
  2. `upload()` (`documents/router.py:165`) still accepts 0-page PDFs (live 0-page PDF upload returned `201` with `page_count: 0`, auto-queued).
  3. `sheet_context()` still omits any bound on `sheet.merged` (live workbook with 2,198 merged spans generated a `26,511`-char `sheet_context`, exceeding the 24,000-char chunk budget).
  4. `_xlsx_metadata()` (`spreadsheets.py:142`) checks `sum(info.file_size for info in archive.infolist()) > MAX_EXPANDED_BYTES` trusting spoofed ZIP central-directory headers, while `table_definitions()` (`112, 121`) and `openpyxl.load_workbook()` (`218, 221`) decompress archive members without a runtime decompressed-byte stream counter. (For the new leading-`/` path check in `table_definitions()`, see `[L-15]`.)
- **Category:** Security / Resource Limits / Upload Validation
- **Files:**
  - `apps/api/src/knowledge_assistant/documents/spreadsheets.py:104-143, 218-221, 388-404`
  - `apps/api/src/knowledge_assistant/documents/conversion.py:41-44`
  - `apps/api/src/knowledge_assistant/documents/router.py:164-166`
- **Impact:** Worker memory exhaustion on ZIP-spoofed workbooks, chunk-size budget overrun on heavily merged sheets, rejection of long filenames, and 0-page PDF uploads entering the queue.

### [H-12] Article and punctuation entity aliases generate empty identity key `""`, poisoning Neo4j `e.keys` and silently merging unrelated entities
- **Verification:** Code-verified in live container (`extract.py:225-229` unchanged in `/app/src`; `names[canonical(alias)] = key` runs unconditionally for `item.aliases` with no `if not canonical(alias): continue` guard; `extract._mentions` / Neo4j tx verification was blocked by a test argument mismatch and did not complete cleanly).
- **Category:** Logic Bug / Silent Graph Corruption
- **Files:**
  - `apps/api/src/knowledge_assistant/indexing/extract.py:208, 225-229, 302-304`
  - `apps/api/src/knowledge_assistant/indexing/graph_store.py:145-156`
  - `apps/api/src/knowledge_assistant/indexing/resolve.py:37-39, 158-169`
- **Trace and Trigger:** `_mentions()` guards `if not key:` on `item.name` (`line 208`), never on `item.aliases`. Aliases like `"A"`, `"The"`, or `"---"` produce `""` in `names` and `e.keys`, matching `KNOWN` across unrelated entities and types.
- **Impact:** Cross-document, cross-type entity merge corruption.
- **Why Existing Safeguards Fail:** Exact key matches in `_known()` bypass type checks and the merge judge.

### [H-13] Worker silently loses heartbeats on transient MongoDB errors, crashes on transient errors in `maintain()`/`claim()`/`handle_failure()`, and never retries `suggest_missing()` after startup
- **Verification:** Code-verified (`worker.py:71-79, 159-190, 231-265`; DB outage fault injection not performed).
- **Category:** Reliability / Failure Point
- **Files:** `apps/api/src/knowledge_assistant/worker.py:71-79, 159-190, 231-265`
- **Impact:** Uncaught transient MongoDB errors kill heartbeats, crash the worker leaving docs stuck in `"processing"`, and leave `questions: None` until process restart.

### [H-14] `rebuild.py` resolves rebuilt entities against the old un-rebuilt graph and aborts on any concurrent document deletion
- **Verification:** Code-verified (`indexing/rebuild.py:34-73`, `graph_store.py:218-248`; paid rebuild script not executed).
- **Category:** Logic Bug / Race Condition
- **Files:**
  - `apps/api/src/knowledge_assistant/indexing/rebuild.py:34-73`
  - `apps/api/src/knowledge_assistant/indexing/graph_store.py:218-248`
- **Impact:** Entity resolution matches against pre-rebuild nodes before `replace_knowledge()` runs, and concurrent deletes raise `409 INVALID_STATE` mid-run, skipping remaining docs and conflict scans.

### [H-15] `find_conflicts(..., replace_open=True)` fails to remove obsolete open conflicts after rebuild whenever fact wording changes or a fact disappears
- **Verification:** Code-verified (`indexing/conflicts.py:104-112, 154-214`, `rebuild.py:69-72`).
- **Category:** Logic Bug / Stale Data
- **Files:**
  - `apps/api/src/knowledge_assistant/indexing/conflicts.py:104-112, 154-214`
  - `apps/api/src/knowledge_assistant/indexing/rebuild.py:69-72`
- **Impact:** Obsolete open conflicts whose re-extracted statement key changed persist permanently after rebuilds.

### [H-16] Neo4j entity lifecycle races: concurrent deletion aborts active `write_knowledge` indexing, and `DROP_ENTITIES` deletes without `_metadata_lock`
- **Verification:** Confirmed (live Cypher + code): `graph_store.DROP_ENTITIES` inside live `api` container executes `DELETE e` with no `_metadata_lock` acquisition, and `write_knowledge()` has no `cleanup_entities` fallback on mention drift.
- **Category:** Race Condition / Cross-Process Concurrency
- **Files:** `apps/api/src/knowledge_assistant/indexing/graph_store.py:37-42, 74-92, 162-188, 200-209`
- **Impact:** Routine admin deletes during another document's `refresh_entities()` fail indexing attempts, and concurrent `DROP_ENTITIES` vs `_write_knowledge` can fail with Neo4j constraint errors.

### [H-17] `PersonalMemory.set_enabled(False)` acquires `self.serial` before updating MongoDB, allowing in-flight learning jobs to commit memories after opt-out
- **Verification:** Confirmed in live `mem0` container source (`inspect.getsource(PersonalMemory.set_enabled)` waits on `async with self.serial:` ahead of `users.update_one`).
- **Category:** Race Condition / Privacy
- **Files:**
  - `apps/api/src/knowledge_assistant/personal_memory/runtime.py:158-160, 166-174, 199-204, 258-286`
  - `apps/api/src/knowledge_assistant/personal_memory/service.py:39`
- **Impact:** In-flight learning jobs see unchanged `memory_revision` and commit opted-out memories; queued toggles risk hitting `service.py:39`'s 40s timeout (`503`).

### [H-18] Unshielded post-claim and post-extraction awaits in `PersonalMemory.learn()` cause lost LLM billing, resurrected cleared memories, double-billing, or burned attempts on shutdown
- **Verification:** Confirmed in live `mem0` container source (`inspect.getsource(PersonalMemory.learn)` shields only `await asyncio.shield(future)`).
- **Category:** Concurrency / Shutdown Data Integrity
- **Files:** `apps/api/src/knowledge_assistant/personal_memory/runtime.py:39-48, 250-308`
- **Impact:** `stop()` cancellation outside `asyncio.shield(future)` burns attempts, skips `_discard()`, double-extracts on restart, or desynchronizes `messages.usage` and `chatrooms.usage`.

### [H-20] Incomplete rollback and provenance corruption in `PersonalMemory` (`add`, `_deduplicate`, `_discard`)
- **Verification:** Confirmed in live `mem0` container source (`inspect.getsource(PersonalMemory._deduplicate)` reads only singular `source_chatroom_id` from `record`, ignoring `source_chatroom_ids`; `_discard` cannot roll back metadata mutations on `previous` or run on retry after revision mismatch).
- **Category:** Data Consistency / Failure Recovery
- **Files:** `apps/api/src/knowledge_assistant/personal_memory/runtime.py:116-149, 162-164, 175-195, 237-241, 281-290, 310-313`

### [H-21] Passing unique per-message `run_id=source` to `mem0ai==2.2.1` `Memory.add()` breaks Mem0 semantic/MD5/entity deduplication and defeats SQLite message eviction
- **Verification:** Code-verified (live stack currently holds `0` Qdrant `personal_memories` points and `0` SQLite `history.db` `messages`, so runtime bloat is not yet observable in baseline data; `engine.py`/`runtime.py` `run_id=source` wiring remains active).
- **Category:** Logic Bug / Unbounded Growth
- **Files:**
  - `apps/api/src/knowledge_assistant/personal_memory/engine.py:114-129`
  - `apps/api/src/knowledge_assistant/personal_memory/runtime.py:156, 271`

### [H-22] Global `self.serial` lock held across 30s+ LLM calls plus uncancelled shielded `recall()` tasks cause global recall blackouts and 503 CRUD timeouts
- **Verification:** Confirmed in live `mem0` container source (`recall` returns `[]` whenever `self.serial.locked()` and shields queued tasks; `learn` holds `self.serial` across `self.add` LLM/embed/Qdrant calls).
- **Category:** Concurrency / Performance / Failure Point
- **Files:**
  - `apps/api/src/knowledge_assistant/personal_memory/runtime.py:31-33, 48, 56-64, 94-105, 206-222, 258-285`
  - `apps/api/src/knowledge_assistant/personal_memory/engine.py:29, 46, 89`
  - `apps/api/src/knowledge_assistant/personal_memory/service.py:39, 71-81`

### [H-23] `self._entity_store = None` after Mem0 restart permanently orphans deleted/forgotten entities in Qdrant and breaks BM25 cache volume isolation
- **Verification:** Partially confirmed live (`engine.py:108` still sets `_entity_store = None`; in live `mem0`, Qdrant `personal_memories_entities` returned `404` and `/tmp/fastembed_cache` does not yet exist while `/data/memory/bm25` holds 3 entries because no `infer=True` entity extraction has occurred).
- **Category:** Privacy / Data Cleanup Bug
- **Files:**
  - `apps/api/src/knowledge_assistant/personal_memory/engine.py:100-108`
  - `infra/mem0/server.py:157-161`

### [H-24] `copilotkit.runAgent()` silently swallows all `/api/copilotkit` HTTP, auth, and network errors (dead `catch` block and broken 401 session expiry)
- **Verification:** Confirmed live in Playwright (intercepting `POST /api/copilotkit` with `404` on live `/chat/[id]` logged 5 `console.error` entries from `@copilotkit/core` while displaying `0` error toasts).
- **Category:** Frontend Error Handling / Broken Flow
- **Files:**
  - `apps/web/src/components/chat/chatroom-view.tsx:260-292`
  - `apps/web/src/components/chat/chat-runtime.tsx:148-151`
  - `apps/web/src/app/api/copilotkit/route.ts:26-49`
  - `apps/web/src/lib/api.ts:37-48`

### [H-25] Navigating away, switching chatrooms, or reloading mid-stream leaves `InMemoryAgentRunner` runs detached and uncancelled, locking the room with `"Thread already running"`
- **Verification:** Confirmed live (authenticated `POST /api/copilotkit` with `method: "agent/connect"` returned HTTP `404` `{"error":{"code":"BAD_REQUEST","message":"The operation is unavailable."}}`; `route.ts` and `chatroom-view.tsx` unmount handlers still omit `runner.stop()` / `abortRun()`).
- **Category:** Concurrency / Resource Leak / Broken Flow
- **Files:**
  - `apps/web/src/app/api/copilotkit/route.ts:5, 42, 50-59`
  - `apps/web/src/components/chat/chatroom-view.tsx:100-102, 248-313`
  - `apps/web/src/components/chat/chat-page.tsx:251`

### [H-26] Uncaught `NotFoundGraphError` crash and stale `hovered`/missing `scene` dependency in `KnowledgeGraph`
- **Verification:** Partially confirmed live (Playwright on `/graph/6af9e2670f71556446114128` showed `ArrowDown -> Enter -> Enter` keeps the focused root node inside its neighbour subgraph so that sequence does not crash; however, `knowledge-graph.tsx:548` still calls `graph.getNodeAttributes(cursor)` without `graph.hasNode(cursor)` if `cursor` leaves `scene.graph` via Legend filtering or external focus change, and `Interaction`/`HoverCard` still omit `scene` dependencies).
- **Category:** Frontend Crash / State Desynchronization
- **Files:** `apps/web/src/components/graph/knowledge-graph.tsx:346, 367-403, 448-455, 515, 538-555, 569`

### [H-27] Cancelled/timed-out `/embed` callers stay lodged in `apps/embedding`'s bounded `pending` queue (`QUEUE_CAPACITY=8`), causing zombie queue exhaustion and `503 ENCODER_BUSY`
- **Verification:** Confirmed live (inside live `embedding` container, `asyncio.Queue(maxsize=8)` hits `QueueFull` with 8 cancelled futures queued, and `encode_requests` only skips cancelled futures after dequeuing behind the active synchronous `model.encode` batch).
- **Category:** Resource Exhaustion / Availability
- **Files:**
  - `apps/embedding/main.py:51-74, 114-131`
  - `apps/api/src/knowledge_assistant/personal_memory/engine.py:29, 38-39`

### [H-28] Indexing worker outage creates a total Grafana alerting blind spot while legitimate >30 min jobs trigger false alerts
- **Verification:** Confirmed live (live Prometheus `/targets` scrapes `worker` via `dns_sd_configs` resolving `172.26.0.21:9100`, and querying `knowledge_documents_queued` returns `0` series from all three jobs `api`, `mem0`, and `worker`).
- **Category:** Observability / Silent Outage
- **Files:**
  - `infra/prometheus/prometheus.yml:14-19`
  - `infra/grafana/provisioning/alerting/rules.yaml:10-31, 107-131`
  - `apps/api/src/knowledge_assistant/metrics.py:32`
  - `apps/api/src/knowledge_assistant/worker.py:250-258`

### [H-29] `infra/litellm/init-keys.sh` bricks startup on key rotation, silently succeeds on empty keys, ignores budget changes, and interpolates unescaped JSON
- **Verification:** Code-verified (`infra/litellm/init-keys.sh:3, 11-28`; key rotation outage not destructively executed on running stack).
- **Category:** Operations / Initialization Failure
- **Files:**
  - `infra/litellm/init-keys.sh:3, 11-28`
  - `compose.yaml:259-271`

### [H-30] LiteLLM `request_timeout: 120` aborts `chat` streams before API's 180s timeout and retries timed-out calls up to 3x
- **Verification:** Confirmed live (live LiteLLM `GET /model/info` reports `"chat": {"timeout": null}` — inheriting global `request_timeout: 120` and `num_retries: 3` — vs `"extract": {"timeout": 600.0}` and `"judge": {"timeout": 900.0}`).
- **Category:** Configuration / Availability and Cost Amplification
- **Files:**
  - `infra/litellm/config.yaml:23-25, 31, 47, 55-56`
  - `apps/api/src/knowledge_assistant/chat/generation.py:96-98`

### [H-31] Unescaped password interpolation in Postgres initdb SQL and database URIs breaks startup or allows SQL injection; first-boot healthcheck race stalls one-shot init containers; MLflow `online-scoring.patch` deadlocks on any permanently missing trace
- **Verification:** Partially confirmed live (verified `01-databases.sh:9` unescaped interpolation, Compose URIs, healthchecks, and inside live `mlflow` container verified `OnlineTraceLoader.fetch_traces` skips missing traces while `online-scoring.patch` raises `RuntimeError` without advancing checkpoint; destructive empty-volume cold boot not executed).
- **Category:** Operations / Initialization Races / Security
- **Files:**
  - `infra/postgres/initdb/01-databases.sh:5-10`, `compose.yaml:9, 50, 172-177, 239, 285-287, 343-345, 376, 489-503`, `infra/trino/catalog/mongodb.properties:3`
  - `infra/mlflow/online-scoring.patch:100-105`

---

## 4. Medium Findings

### Backend Core, Auth, Usage, and Clients

#### [M-01] `UsageTracker` crashes with `KeyError("unknown")` on missing `ls_model_name`, and negative `uncached` tokens crash Prometheus `Counter.inc()`
- **Verification:** Confirmed live (`UsageTracker.on_llm_end` with `usage_metadata` and no `on_chat_model_start` metadata raised `KeyError: 'unknown'`; `cost_usd("chat", 10, 0, cache_read=100)` returned `-8.5e-05`, causing `LLM_COST.labels("chat").inc(-8.5e-05)` to raise `ValueError: Counters can only be incremented by non-negative amounts.`).
- **Files:** `apps/api/src/knowledge_assistant/usage/tracker.py:29, 38-44, 76`, `usage/pricing.py:45-54`, `tracing.py:40-48`

#### [M-02] `clients/decisions.py` excludes schema/validation failures from `LLM_ERRORS`
- **Verification:** Confirmed live (`decisions.decide` receiving HTTP 200 malformed JSON raised `KeyError: 'usage'` while `LLM_ERRORS.labels("decide", "bad_response")` remained `0.0 -> 0.0`).
- **Files:** `apps/api/src/knowledge_assistant/clients/decisions.py:94-124`

#### [M-03] `/health/ready` botocore `head_bucket` thread leaks can exhaust the default `asyncio.to_thread` pool when RustFS hangs
- **Verification:** Confirmed live (live `storage.s3.meta.config` reports `connect_timeout=60`, `read_timeout=60`, `retries={'mode': 'legacy'}`).
- **Files:** `apps/api/src/knowledge_assistant/health.py:45, 52-57`, `clients/storage.py:16-23`

#### [M-04] `tracing.py` monkey-patches LangChain globally from a background thread during live traffic; `seed_first_admin` lacks empty-password guard and multi-replica `DuplicateKeyError` handling; `change_password` races `reset_password`
- **Verification:** Code-verified.
- **Files:** `apps/api/src/knowledge_assistant/tracing.py:65-90`, `users/service.py:49-62`, `users/router.py:110-125, 184-200`, `auth/router.py:38-44`, `main.py:41-44`

### Documents, Spaces, and Indexing

#### [M-05] Deactivated/failed document aliases leak through entity search; global fulltext limits starve smaller spaces; `/spaces/{space_id}/facts` drops `predicate` and starves `document_id` when `q` is set
- **Verification:** Confirmed live (live `GET /api/v1/spaces/6af9e2670f71556446114128/facts?q=school&predicate=defined_as` returned the exact same 10 facts as omitting `predicate`; rolled-back Neo4j tx confirmed `MENTIONED` returns `:InactiveChunk`).
- **Files:** `apps/api/src/knowledge_assistant/spaces/router.py:80-92, 102-107`, `spaces/facts.py:41-58, 77-120`, `indexing/graph_store.py:68-72`

#### [M-06] `DocumentFileResponse` returns unhandled 500 `ClientError` on concurrent artifact deletion/retirement, and `GET /files/{token}` lacks rate limiting
- **Verification:** Confirmed live (65 consecutive `GET /api/v1/files/{token}` requests all returned `200`; after deleting the S3 object in RustFS, `GET /api/v1/files/{token}` returned HTTP `500 INTERNAL_ERROR`).
- **Files:** `apps/api/src/knowledge_assistant/documents/router.py:398-445`, `clients/storage.py:68-88`

#### [M-07] `graph_store.CHUNKS` lacks intra-page chunk ordering, corrupting version diffs for spreadsheets and multi-chunk PDF pages
- **Verification:** Confirmed live (`graph_store.CHUNKS` inside live container sorts solely by `ORDER BY c.page_start` without an intra-page sequence index).
- **Files:** `apps/api/src/knowledge_assistant/indexing/graph_store.py:24-35, 114-122`, `indexing/changes.py:46-75, 122-137`

#### [M-08] `indexing/conflicts.py` starves `SIMILAR_STATEMENTS` (`LIMIT 6`) with self/excluded-version hits and wastes `CANDIDATES` (`LIMIT 120`) on duplicate subject+object pairs
- **Verification:** Confirmed live (`conflicts.CANDIDATES` inside live container contains no `DISTINCT`).
- **Files:** `apps/api/src/knowledge_assistant/indexing/conflicts.py:29, 33, 56-83`

### Chat, Retrieval, Tables, and Visualizations

#### [M-09] Redis answer lock leaks for 60 seconds if a client disconnects before `answer_data` begins iterating
- **Verification:** Code-verified (verified in `chatrooms/router.py` & `chat/stream.py`).
- **Files:** `apps/api/src/knowledge_assistant/chatrooms/router.py:381-427`, `chat/stream.py:352-437`

#### [M-10] Race between `DELETE /chatrooms/{id}` and in-flight answers persists memories from deleted rooms and writes to deleted rooms; stale room snapshot read before lock
- **Verification:** Code-verified (verified in `chatrooms/router.py`, `chat/graph.py`, `chat/stream.py`, `personal_memory/runtime.py`).
- **Files:** `apps/api/src/knowledge_assistant/chatrooms/router.py:210-217, 370-393`, `chat/graph.py:156-188`, `chat/stream.py:380-391, 445-454`, `personal_memory/runtime.py:151-156, 229-308`

#### [M-11] `chat/tables.py:_matches()` aborts all table operations when `gt`/`lt` filters hit non-numeric/blank rows
- **Verification:** Partially confirmed live (adjusted): post-audit `tables.enrich()` now catches `BotoCoreError, ClientError` and returns early if `found` is empty without evicting excerpts unnecessarily when `_solve` fails; however live `tables._matches()` still invokes `_number(cell, "raw")` on `gt`/`lt` filters (`chat/tables.py`), aborting planned operations on blank or text cells.
- **Files:** `apps/api/src/knowledge_assistant/chat/tables.py:68-120`

#### [M-12] `AnswerRun.save()` expands citations before `visual_fields()` eligibility validation, leaves invalid `[n]` markers in `message.parts`, and omits visual citations from live SSE `citations`
- **Verification:** Code-verified (verified in live container `stream.py`).
- **Files:** `apps/api/src/knowledge_assistant/chat/stream.py:274-312, 406-411`, `chatrooms/router.py:459-461`

#### [M-13] Global `asyncio.Lock` in `visualizations/apps.py:guidance()` serializes 15-30s MCP timeouts across all users with no failure backoff
- **Verification:** Confirmed live (`inspect.getsource(visualizations.apps.guidance)` holds `async with _lock:` across 15s `httpx.Timeout` + 15s `read_timeout_seconds` leaving `_guidance = None` on failure).
- **Files:** `apps/api/src/knowledge_assistant/visualizations/apps.py:16-17, 103-137`, `chat/generation.py:61-64`

#### [M-14] Deferred validation of mismatched `visualization_activity_id` and stale `visualization_id` sources turns 404/409 client errors into HTTP 200 SSE `UPSTREAM_ERROR` + failed turns
- **Verification:** Partially confirmed live (adjusted): omitting `visualization_id` while sending `visualization_activity_id` is rejected synchronously with HTTP `422 BAD_REQUEST`; however when `visualization_id` points to a message with `visualization.activities` present and `visualization_activity_id` does not match (or evidence changed), `visuals.context()` executes inside the stream and returns HTTP `200` SSE `RUN_ERROR`/`UPSTREAM_ERROR` and saves a `"failed"` assistant turn.
- **Files:** `apps/api/src/knowledge_assistant/chatrooms/router.py:371-376`, `chat/stream.py:187-191, 380-422`, `visualizations/service.py:43-78`

#### [M-15] Daily cost cap TOCTOU allows up to 10 concurrent high-effort turns across separate chatrooms to exceed `user_daily_cost_limit_usd`
- **Verification:** Code-verified (`chatrooms/router.py`, `usage/totals.py`).
- **Files:** `apps/api/src/knowledge_assistant/chatrooms/router.py:379-385`, `usage/totals.py:15-51`

#### [M-35] *(New)* Native spreadsheet `_number()` creates a 100x scale discrepancy on percentage strings (`"raw"` vs `"displayed"`)
- **Verification:** Confirmed live (inside live `api` container on post-audit `chat/tables.py`, `_number(Cell("A1", "12.5%", "12.5%", ...), "raw")` returned `Decimal("0.125")` whereas `_number(..., "displayed")` returned `Decimal("12.5")`).
- **Files:** `apps/api/src/knowledge_assistant/chat/tables.py:68-90`
- **Trace and Impact:** `_number()` shifts the decimal exponent by `-2` for text values ending in `%` only when `precision == "raw"`. Any CSV percentage column or text percentage evaluated under `"displayed"` precision (or compared against numeric `0.125` Excel cells) diverges by 100x.

#### [M-36] *(New)* Chat graph unconditionally runs `table_reasoning` and `Analyze` Discovery LLM planner on every prose/visual retrieval turn when any spreadsheet is indexed in active spaces
- **Verification:** Confirmed live (live `chat_graph.graph.get_graph().edges` unconditionally connects `retrieve -> table_reasoning -> review_evidence`, and `tables.enrich()` queries MongoDB for all `original_available` spreadsheets in `state["space_ids"]` rather than inspecting retrieved `sources`, invoking `_plan(Discovery)` LLM whenever any exists).
- **Files:** `apps/api/src/knowledge_assistant/chat/graph.py:335-336`, `apps/api/src/knowledge_assistant/chat/tables.py:372-405`
- **Trace and Impact:** Pure prose PDF questions or layout-only visual requests in any space containing an `.xlsx`/`.csv` incur an unconditional Discovery planner LLM round-trip and latency penalty on every `retrieve` pass.

### Personal Memory and Mem0

#### [M-16] `serialized()` in `infra/mem0/server.py` masks exceptions on wrapped `READS` routes as `503 MEMORY_UNAVAILABLE`
- **Verification:** Partially confirmed live (adjusted): live probes on custom `REPLACED` routes (`GET`/`PUT`/`DELETE /memories/{id}`) returned `404 NOT_FOUND` (refuting the claim that all `/memories` client errors are masked); however all 5 `READS` routes (`get_all_memories`, `memory_history`, `search_memories`, `list_entities`, `get_config`) are re-registered through `serialized()`, which passes execution through `personal_memory.call()` (`runtime.py:62-71`) converting any non-`ApiError` exception into `503 MEMORY_UNAVAILABLE`.
- **Files:** `infra/mem0/server.py:39-44, 52, 68-76`, `apps/api/src/knowledge_assistant/personal_memory/runtime.py:62-71`

#### [M-17] TOCTOU memory write bypasses for deactivated accounts (`is_active=False`) and disabled memory (`memory_enabled=False`)
- **Verification:** Code-verified in live `mem0`/`api` source (`runtime.py`, `users/router.py`, `personal_memory/internal.py`).
- **Files:** `apps/api/src/knowledge_assistant/personal_memory/runtime.py:151-156, 236, 259, 281`, `users/router.py:175-177`, `personal_memory/internal.py:25-31`

#### [M-18] `DELETE /entities/{entity_type}/{entity_id}` and `POST /reset` in `infra/mem0/server.py` have silent 1,000-record truncation, mid-loop aborts on concurrent deletes, and incomplete resets
- **Verification:** Partially confirmed (adjusted): live `DELETE /entities/user/not-an-object-id` returned `200 {"message":"Entity deleted"}` (refuting the non-ObjectId crash claim for `entity_type=user`); 1,000-record `top_k` truncation on `agent`/`run`, per-delete lock release races, and incomplete `POST /reset` remain in `infra/mem0/server.py` / `runtime.py`.
- **Files:** `infra/mem0/server.py:142-161`, `apps/api/src/knowledge_assistant/personal_memory/runtime.py:84-92`

#### [M-19] Mem0 dashboard `rotateSession()` 5-second cache returns revoked access tokens after logout/password reset, and FIFO eviction can drop active in-flight rotations
- **Verification:** Partially confirmed live (live `DELETE http://localhost:3002/api/auth/refresh` returns `200`, and `refresh-session.ts` retains 5s dual-key caching and unconditional capacity eviction without cache clearing on `DELETE`).
- **Files:** `infra/mem0/dashboard/src/lib/refresh-session.ts:13-39`, `infra/mem0/dashboard/src/app/api/auth/refresh/route.ts:13-38`

#### [M-20] Truthiness checks turn empty-string `memory_id=""` or `room_id=""` into a full-account memory wipe
- **Verification:** Confirmed live (added 2 temp memories with `infer=false` (`count=2`), called `DELETE /internal/users/{uid}/memories?memory_id=""` receiving `204`, leaving `0` memories; `service.forget()` also drops falsy strings in `params`).
- **Files:** `apps/api/src/knowledge_assistant/personal_memory/service.py:95-103`, `personal_memory/internal.py:61-63`, `personal_memory/runtime.py:175-185`

### Web Frontend (Chat, Generative UI, Documents, Graph, Admin)

#### [M-21] Prompt-injected Markdown image exfiltration in `AnswerMarkdown`
- **Verification:** Confirmed live in Playwright (live `/login` & `/chat` headers emit only `Content-Security-Policy: frame-src 'self' blob:` with no `img-src` and `Referrer-Policy: null`; `AnswerMarkdown` rendered `img[alt="audit-verify-img"]` in the DOM).
- **Files:** `apps/web/src/components/chat/answer.tsx:37-63`, `apps/web/next.config.ts:34-39`

#### [M-22] Preview sandbox listener/DOM leak when visualization streaming stops, errors, or unmounts before `htmlComplete`
- **Verification:** Code-verified (`sandbox.ts:70-81, 113-114`, `native-visualization.tsx:59`, `chatroom-view.tsx:79`).
- **Files:** `apps/web/src/lib/generative-ui/sandbox.ts:70-81, 113-114`, `apps/web/src/components/chat/native-visualization.tsx:59`, `chatroom-view.tsx:79`

#### [M-23] Visualization control-state concurrency defects defeat optimistic locking and block sending unrelated chat messages
- **Verification:** Code-verified (`chat-runtime.tsx:91-130`, `visualization.tsx:27-35`, `chatroom-view.tsx:271-284`).
- **Files:** `apps/web/src/components/chat/chat-runtime.tsx:91-130`, `visualization.tsx:27-35`, `chatroom-view.tsx:271-284`

#### [M-24] Stale `agent.messages` flashes the previous turn's answer/visualization during `await controls.flush()` and corrupts `ViewCache`
- **Verification:** Code-verified (`chatroom-view.tsx:257-274, 372-375`, `chat-runtime.tsx:36-64`).
- **Files:** `apps/web/src/components/chat/chatroom-view.tsx:257-274, 372-375`, `chat-runtime.tsx:36-64`

#### [M-25] `LoginPage` `useEffect` overrides `must_change_password` redirect to `/change-password` with `/chat`, firing unauthorized 403 queries; active chatroom deletion triggers 404 refetch flash; missing synchronous send mutex permits double-submission
- **Verification:** Confirmed live for `must_change_password` bounce (Playwright recorded navigation chain `/login -> /chat -> /change-password` firing `GET /api/v1/spaces` returning `403`); active room deletion 404 & async mutex guard verified in `chat-page.tsx` / `chatroom-view.tsx`.
- **Files:** `apps/web/src/app/login/page.tsx:21-32`, `components/app-shell.tsx:115-127`, `components/chat/chat-page.tsx:69-78, 146-152, 165-175, 248`, `components/chat/chatroom-view.tsx:248-259`

#### [M-26] Web Documents UI defects: unmounted `UploadDialog` continues background XHR batch; review toasts dropped on unmount; `ProcessingStrip` stale `open` & missing invalidations; `slotsLeft === 0` negative-slot bug; `ItemRow` double-submit; `DocumentListPage` stale search/empty page; `DocumentPage` missing polling; `invalidateDocuments` missing `["insights"]`
- **Verification:** Confirmed live for `/document/[id]` missing polling (Playwright recorded 1 fetch and 0 polls over 5s on a `status="processing"` document) and verified in current source (`document-dialog.tsx:101-139` still awaits `invalidateDocuments` ahead of per-call `onSuccess` toast; `processing.tsx`, `upload-dialog.tsx`, `document-list-page.tsx`, `document-page.tsx` retain all listed issues).
- **Files:** `apps/web/src/lib/api.ts:118-149`, `components/documents/upload-dialog.tsx:114-129, 153-155, 177, 186-205, 249`, `document-dialog.tsx:101-108, 132-151, 246-247`, `processing.tsx:60-68, 94-112`, `document-list-page.tsx:32-36, 96-104`, `document-page.tsx:116-128`, `document-row.tsx:43-50`

#### [M-27] Web Knowledge Graph UI defects: `PairView` dead-end on 2nd-hop nodes; cross-space stale state causing 404 breadcrumbs; repeated Sigma WebGL recreation; orphaned path captions & hardcoded `"0 facts"`; `RuleFilter` count mismatch & 200-fact truncation; swallowed `EntitySearch` errors
- **Verification:** Code-verified (`entity-panel.tsx`, `graph-page.tsx`, `knowledge-graph.tsx`, `layouts.ts`, `path-finder.tsx`, `rule-tables.tsx`, `entity-search.tsx`).
- **Files:** `apps/web/src/components/graph/entity-panel.tsx:90-121`, `graph-page.tsx:84-100, 206-212, 263-268, 318, 343, 406-407`, `knowledge-graph.tsx:137-138, 480, 504, 518-536`, `layouts.ts:148-168`, `path-finder.tsx:52-58`, `rule-tables.tsx:58, 162-196`, `entity-search.tsx:42-77, 160-168`

#### [M-28] Web Admin UI defects: `InsightsPage` falls back to `"all"` when `useSpaces()` fails or is unloaded; `UsersPage` password reset omits invalidation and allows unconfirmed admin self-reset; 100-user truncation & missing client admin guards
- **Verification:** Partially confirmed live (adjusted): Playwright confirmed `/admin/users` requests `/api/v1/users?page_size=100` and renders a live `Reset` button on the admin's own row, and non-admin navigation to `/admin/insights` renders the Insights UI and fires 2 unguarded `/api/v1/insights/gaps?` -> `403` calls. On normal cold reload of `/admin/insights?space=<id>`, `<AppShell>` resolves `/spaces` before mounting children, so unfiltered `"all"` requests occur only when `useSpaces()` fails or is absent from cache.
- **Files:** `apps/web/src/components/admin/insights-page.tsx:186-225`, `users-page.tsx:143-153, 176-205, 222-273`

### Embedding Service, OpenIntelligentUI MCP, Infrastructure, Analytics, and Evaluation

#### [M-29] Embedding service batch uninterruptibility, uncancelled shutdown futures, unbounded string sizes, and raw 500 / unconditional `/health`
- **Verification:** Confirmed live (live `/health` returns static `200`, `EmbedRequest.inputs` enforces list length `1..64` with no per-string length cap, and `encode_requests` executes the entire `model.encode(..., batch_size=1)` call before checking cancellation).
- **Files:** `apps/embedding/main.py:30-33, 56-74, 88-96, 104-131`

#### [M-30] OpenIntelligentUI MCP server closes `GET /mcp` SSE streams with 200 EOF instead of 405, leaks `McpServer`/sockets on cancelled JSON-RPC batches, and omits build/health checks
- **Verification:** Confirmed live (live `GET http://open-intelligent-ui:3100/mcp` returned HTTP `200 text/event-stream` with `0` bytes; batch containing `tools/list` + `notifications/cancelled` timed out `ReadTimeout(3.0s)`; container `/app` lacks `scripts/` and `check_resources.mjs`).
- **Files:** `infra/open-intelligent-ui/src/index.ts:29-40`, `Dockerfile:1-24`, `fetch_source.py:21-38`, `check_resources.mjs:1-11`

#### [M-31] `mem0-init` and `mlflow-init` omit `build:` on local-only image tags; `superset-init` breaks on profile ordering and password rotation, and `superset` starts before Trino is ready
- **Verification:** Code-verified (`compose.yaml:172-184, 355-406, 473-511`, `infra/superset/init.sh`, `configure_postgres.py`, `configure_charts.py`).
- **Files:** `compose.yaml:172-184, 355-406, 473-511`, `infra/superset/init.sh:6-9`, `infra/superset/configure_postgres.py:60-127`, `configure_charts.py:12-22`

#### [M-32] Grafana PromQL misclassifies `/api/v1/agent/run`, pollutes and clamps HTTP p95 latency at 1.0s, omits `open-intelligent-ui` grouping, and drops first spreadsheet `"parse"` metric; Superset chart SQL divides by zero (`NaN`) and embeds stale `query_context` IDs
- **Verification:** Confirmed live (live Prometheus `http_request_duration_seconds_bucket` exposes only `le` in `{"0.1", "0.5", "1.0", "+Inf"}`; cAdvisor exposes `container_label_com_docker_compose_service="open-intelligent-ui"`; live Superset `slices` has `id=36` while `query_context.form_data.slice_id=24`; live Trino empty division on `mongodb.knowledge.analytics_messages` returned `[["NaN"]]`).
- **Files:** `infra/grafana/dashboards/knowledge-assistant.json:367, 512, 636, 2283, 2443`, `apps/api/src/knowledge_assistant/main.py:59`, `metrics.py:77-90`, `infra/superset/dashboards/charts/In_Indonesian_42.yaml:16`, `Usage_per_user_10.yaml:28-45`

#### [M-33] `evaluation/check_decisions.py --live`, `run.py`, `kg_eval.py`, and `client.py` contain unconditional crashes, 15-minute hangs, tainted KG queries, and thread-unsafe header mutation
- **Verification:** Confirmed live for `check_decisions.py` case 4 (`analysis.decision_context()` raised `KeyError: 'visualization'` in live `api` container); `run.py`, `kg_eval.py`, and `client.py` defects verified in source.
- **Files:** `evaluation/check_decisions.py:27-46, 91`, `decision_cases.json:60-63, 95-105`, `evaluation/run.py:39-41, 52-97, 139, 158, 297, 316`, `evaluation/kg_eval.py:56-75, 289-292`, `evaluation/client.py:28-47`

#### [M-34] `scripts/configure_env.py` writes `.env` with default inherited permissions instead of restricting to owner-only (`0600`)
- **Verification:** Confirmed live (`scripts/configure_env.py:58-60` calls `path.write_text(...)` with no `chmod(0o600)`, and `icacls .env` shows inherited broad ACLs).
- **Files:** `scripts/configure_env.py:58-60`

---

## 5. Low Findings and Broken Checks/Tests

- **[L-01] Broken standalone state-check script (`AttributeError`):** *(Confirmed live)* `apps/api/checks/document_state.py:320-321` patches `storage.pdf_ids_before` and `storage.delete_pdf`, while live `clients/storage.py` defines `artifact_ids_before` and `delete_artifacts` (`hasattr(..., 'pdf_ids_before') == False`).
- **[L-03] `visualization_action` can remain `"edit"` without `visualization_target`/`visualization_context`:** *(Code-verified)* `chat/graph.py:135-155` and `chat/evidence.py:136-148` check `updates.get("visualization_action") == "edit"` instead of the merged `updated.visualization_action`.
- **[L-04] Feedback endpoints allow mutating soft-deleted rooms and non-completed answers:** *(Confirmed live)* `POST /api/v1/messages/{failed_msg_id}/feedback` on a `"failed"` message inside a soft-deleted room returned `200 OK`.
- **[L-05] Duplicate-question guard penalizes failed turns and distinct retry options with canned 200 SSE refusals:** *(Confirmed live, adjusted)* Calling `guard.repeat_problem()` 3 times returns `REPEATED_REPLY` on the 3rd attempt regardless of prior upstream failures or retry flags, delivered inside the `200 text/event-stream` response (unless `format_problem` rejects the text earlier); `guard.py` does not return HTTP 429.
- **[L-06] `ToolStream.append` missing-`index` collision and whole-second ISO sort inversion:** *(Confirmed live for ISO format)* `shared/time.py:17` `iso()` outputs `"2026-01-01T00:00:00Z" > "2026-01-01T00:00:00.999000Z"` (`'Z' > '.'`).
- **[L-07] Unpruned `conflicts` records from retired documents cause unbounded unindexed sorts:** *(Code-verified)* `documents/service.py:246-250` and `insights/router.py:173-174`.
- **[L-08] `list_users` lacks `_id` sort tie-breaker:** *(Code-verified)* `users/router.py:139` sorts solely by `created_at: -1`.
- **[L-09] Mem0 `/mem0-api/:path*` proxy surface, `analytics.requests` user-ID logging, `initialize.py` email normalization, and whitespace length drift:** *(Confirmed live)* `http://localhost:3002/mem0-api/{metrics,health/ready,openapi.json}` all return `200` unauthenticated; Postgres `request_logs` currently holds 138/250 rows containing `/internal/users/{user_id}/...` paths.
- **[L-10] `NativeVisualization` "Adjust" button fails silently in expanded fullscreen mode:** *(Code-verified)* `apps/web/src/components/chat/native-visualization.tsx:37-52, 63-65`.
- **[L-11] `openView` pagination ignores cancellation on view switch:** *(Code-verified)* `apps/web/src/components/chat/chatroom-view.tsx:171-195`.
- **[L-12] `DocumentViewer` silent popup-blocker failure and missing retry/expiry handling:** *(Code-verified)* `apps/web/src/components/document-viewer.tsx:44-53, 59-69, 86-103`.
- **[L-13] Staggered 401 refresh bursts, `DropZone` empty drop, `useViewport` idle re-renders, and `PasswordDialog` clipboard error:** *(Code-verified)* `apps/web/src/lib/api.ts:84-98`, `upload-dialog.tsx:64-68`, `knowledge-graph.tsx:409-425`, `users-page.tsx:70-73, 97, 112`.
- **[L-14] NGINX `/api/copilotkit` >21 MiB returns HTML 413:** *(Confirmed live)* `POST http://localhost:3000/api/copilotkit` with a 22 MiB payload returned HTTP `413`, `Content-Type: text/html` (`176` bytes), bypassing `@body_too_large` JSON error formatting.
- **[L-15] *(New)* `spreadsheets.table_definitions()` skips path normalization when `target.startswith("/")`:** *(Confirmed live)* Passing `Target="/xl/tables/../../xl/workbook.xml"` bypasses `if not path.startswith("xl/tables/"): raise invalid(...)` and enters `archive.read(path)`. Mitigated in practice because Python `zipfile.ZipFile.read()` matches literal archive member names rather than resolving `..` segments (`KeyError` unless an archive explicitly contains a `..`-named member).
- **[L-16] *(New — replacing refuted H-09)* Hidden Excel worksheets are converted to PDF and indexed:** *(Confirmed live)* Under `conversion.to_pdf(..., one_page_per_sheet=True)`, Gotenberg exports `sheet_state="hidden"` and empty worksheets to PDF pages (`page_count=2` vs 2 parsed sheets), and `spreadsheets.read()` / the indexing worker index hidden worksheet text into document chunks even though hidden tabs are not normally displayed in Excel.
- **[L-17] *(Downgraded from H-01)* `with_heartbeat()` omits `CancelScope(shield=True)` around cleanup, though disconnect crash was not reproduced under live Starlette/AnyIO:** *(Unreproduced live)* `with_heartbeat` (`chat/stream.py:89-104`) cancels `pending` and awaits `asyncio.gather(pending, return_exceptions=True)` unshielded; however, an ASGI `StreamingResponse` disconnect harness on Python 3.13 + Starlette + AnyIO returned `NO_ERROR` cleanly (`inner_exc:CancelledError -> finally_start`), and live `api` container logs showed `0` `aclose()` `RuntimeError`s.

---

## 6. Refuted or Resolved Since Initial Static Audit

The following items from the initial static audit were refuted or resolved upon live testing and post-audit code inspection:

1. **`[C-04]` (Fixed in current `chat/tables.py`, 1 bug split to `[M-35]`):** Live tests against updated `tables._number()` confirmed `"(1,234.56)"`, `"123.45-"`, `"Room A-101"`, and `"123.45 million"` now raise `ValueError` instead of corrupting signs/magnitudes, and `"-$100.00"` now parses accurately as `-100.00`. (Remaining raw-vs-displayed 100x percentage mismatch moved to `[M-35]`.)
2. **`[H-09]` (Refuted live on Gotenberg + `conversion.to_pdf`):** Uploading both visible+hidden (`sheet_state="hidden"`) and visible+empty `.xlsx` workbooks through live `POST /api/v1/documents` (`to_pdf` with `one_page_per_sheet=True`) produced `page_count: 2` from Gotenberg matching `len(spreadsheets.read(...)) == 2`, and the live worker indexed the hidden-sheet workbook to `status="indexed"` with zero `SPREADSHEET_INVALID` failure. (Only calling low-level `convert_to_pdf(..., one_page_per_sheet=False)` produced 1 page; hidden-tab data leakage is tracked in `[L-16]`.)
3. **`[H-10]` (Fixed in current `indexing/pipeline.py`):** Live `pipeline._read_document()` (`164-168`) now deduplicates `openings` per worksheet (`openings.setdefault(chunk["worksheet"], chunk["text"])`) instead of passing all repeated chunk headers to `describe()`.
4. **`[H-19]` (Refuted live against running MongoDB):** Running `messages.update_one({"_id": oid}, {"$inc": {}, "$set": {"memory_job.status": "failed"}})` directly against the live MongoDB container executed with `NO_ERROR` rather than raising `OperationFailure` code 9.
5. **`[L-02]` (Fixed in current `apps/api/tests/test_pdf_stream.py`):** Lines 76-78 now assert `b"application/octet-stream" if original else b"application/pdf"`.
6. **Resolved sub-items inside partially active findings:**
   - Inside `[H-11]`: `spreadsheets.display(5, '0.0"%"')` now outputs `'5 [format: 0.0"%"]'`, `_xlsx` (`137-140, 178-193, 199-202, 256-261`) now rejects non-STORED/DEFLATED compression, computes fallback coordinates when `r` is absent, handles empty-string formula caches, and reads `ArrayFormula.text`.
   - Inside `[M-11]`: `tables.enrich()` (`382-430`) now returns early when no `original_available` spreadsheets exist and catches `BotoCoreError, ClientError`.
   - Inside `[M-18]`: live `DELETE /entities/user/not-an-object-id` returns `200 {"message":"Entity deleted"}` rather than crashing.

---

## 7. Highest-Priority Remediation Order

1. **Data, Billing, and Graph Integrity:** Guard `AnswerRun.save()`/`visual_fields()` when a room is soft-deleted (`[C-02]`), enforce non-empty canonical entity alias keys (`[H-12]`), and protect Neo4j publication/failure cleanup (`[C-01]`, `[H-08]`, `[H-16]`).
2. **Security and Isolation:** Stop binding client-supplied `tools` schemas and pass `frontend_context` through safety/size controls (`[C-03]`); serialize logout with the refresh lock and revoke by session ID (`[C-05]`); clear `queryClient` on login (`[H-06]`); bound `LoginBody` fields, throttle login globally/by IP, and protect last active admin (`[H-05]`); block Markdown `<img>` exfiltration (`[M-21]`); separate PostgreSQL roles (`[H-07]`).
3. **Runtime Stability and Concurrency:** Fix CopilotKit `onError` handling and abort `InMemoryAgentRunner` runs on disconnect/unmount (`[H-24]`, `[H-25]`); escape Lucene boolean operators in `FULLTEXT_QUERY` (`[H-03]`); enforce `space_id` on document-scoped rooms (`[H-02]`); fix `saved_response` idempotency keys (`[H-04]`); fix `PersonalMemory` `set_enabled`, shutdown shielding, `run_id` scoping, `_deduplicate`, and `_entity_store` startup (`[H-17]`, `[H-18]`, `[H-20]`–`[H-23]`); fix spreadsheet percentage scaling discrepancy and unconditional `table_reasoning` LLM invocation (`[M-35]`, `[M-36]`); reclaim cancelled items from `apps/embedding`'s queue (`[H-27]`).
4. **Operations and Observability:** Fix worker alerting blind spot (`[H-28]`), `litellm/init-keys.sh` rotation/empty-key handling (`[H-29]`), LiteLLM `chat` timeout (`[H-30]`), Postgres/Mongo healthchecks and password escaping (`[H-31]`), and MLflow poison-pill checkpoint handling (`[H-31]`).

---

## 8. Verified Sound Defenses

The following areas were audited and confirmed sound:
- **Websandbox iframe isolation (`apps/web/src/lib/generative-ui/sandbox.ts`, `apps/web/next.config.ts`):** Uses opaque-origin `srcdoc` (`sandbox="allow-scripts"` only), strict inner CSP (`default-src 'none'; connect-src 'none'; frame-src 'none'; form-action 'none'`), parent `frame-src 'self' blob:`, `event.source` + `origin === "null"` checks, `Object.hasOwn` RPC allowlisting, and host-enforced `activityId` overwrite preventing cross-activity tampering.
- **Redis answer lock ownership (`chatrooms/service.py:23-26`):** Atomic Lua `EXTEND_LOCK` and `RELEASE_LOCK` scripts verify the 64-bit token before modifying/deleting keys.
- **Per-user data isolation on chatrooms, messages, visualizations, and personal memory routes:** All room/message/section/visualization/memory endpoints verify ownership (`user_id == user["_id"]`), validate UUIDs/ObjectIds before lookups, use `secrets.compare_digest` for `MEM0_API_KEY`, and pass `identifyUser` into `InMemoryAgentRunner`.
- **Compaction termination and CAS (`chat/memory.py`):** Terminates even on single oversized turns, bounds summary length, and advances `(memory.through, memory.through_id)` with compare-and-swap.
- **MongoDB analytics views (`infra/mongodb/initdb/01-trino-user.js`, `02-trino-schema.js`):** Properly project non-PII analytics fields and deny `trinoReader` access to raw collections.
- **NGINX streaming and log redaction (`infra/nginx/nginx.conf`):** Properly disables proxy/request buffering, handles `X-Forwarded-*`/`X-Request-ID`, runs under `read_only: true`, and redacts `/api/v1/files/[token]` and query strings from access logs.
- **LiteLLM vs application pricing parity (`infra/litellm/config.yaml`, `usage/pricing.py`):** All 12 API/worker/mem0 aliases and token rates match.
- **Embedding query cache deduplication (`clients/embedding.py`):** Shares concurrent in-flight misses safely via `asyncio.shield` without cancelling shared inference when one waiter disconnects.
