# Knowledge Assistant repository audit

**Date:** 25 October 2026, Asia/Jakarta  
**Scope:** Repository source, configuration, tests, evaluation, API contract, and safe checks against the running local application.

**What this repo does:** Knowledge Assistant turns approved department documents into searchable text, a knowledge graph, and chat answers with document/page citations. It includes account administration, document review and replacement, an indexing worker, a Next.js interface, and optional monitoring and analytics services.

**Load assumed:** A small internal pilot, maintained by one builder, with one API instance and one indexing worker on a single Docker host. Several users, browser tabs, uploads, and requests can overlap; internet-scale traffic and high availability are outside this assessment.

My assessment is that this is a substantial, coherent local prototype. The main weakness is recovery when work stops halfway through: MongoDB, Neo4j, object storage, Redis locks, and browser state can disagree after a failure. Repairing those transitions would improve reliability more than adding another architectural layer.

## Constraints respected

The five-chatroom limit, five pending-upload slots, small LLM budgets, upload/page limits, shared access to the three spaces, and optional infrastructure profiles are deliberate product choices. They are not findings. Recommendations below preserve those constraints; several make their enforcement and failure behavior more dependable.

The contract explicitly allows an existing access token to remain valid until its 15-minute expiry after a password change. That behavior is also excluded from the findings. The first-100-documents shortcut in the document picker is documented and was treated as a current-scale decision. Production deployment is a future milestone, so missing production hosting was not treated as an unfinished local feature.

## What is already working well

- Source evidence has a clear path from a document and page to chunks, facts, citations, and the PDF viewer. Extraction checks reject quotes and values that do not appear in the supplied text.
- Account activity and roles are checked against the database. Ownership checks are consistent across chatrooms and feedback; document visibility and owner/admin cost visibility are explicit.
- Refresh tokens are hashed in storage, passwords use Argon2id, and the browser keeps access tokens in memory. Markdown rendering avoids treating model output as arbitrary HTML.
- Conditional document-status updates, per-document graph ownership, Jakarta-based daily accounting, and the existing integration flow are useful foundations.
- The architecture and Postman contract explain many choices clearly. Keeping analytics and observability in optional Compose profiles is sensible for a small host and a solo maintainer.

## Verification and evidence limits

| Check | Result |
|---|---|
| API unit tests, existing environment | **64 passed; 4 integration tests deselected** |
| API Ruff lint and formatting | Passed; 93 files formatted correctly |
| Embedding/evaluation Ruff lint and formatting | Passed; 4 files formatted correctly |
| Web ESLint | Passed |
| TypeScript, `tsc --noEmit --incremental false` | Passed |
| Running Docker services | App services healthy; worker running; monitoring and analytics services also running |
| API liveness and readiness | HTTP 200; MongoDB, Neo4j, Redis, storage, LiteLLM, and embedding checks all `ok` |
| Through the Next.js API proxy | Login, cookie refresh, document lists/details, chat history, space overview, graph, facts, insights, and PDF delivery worked |
| Current document snapshot | 14 records: 9 indexed and 5 replaced |
| Live data consistency | All 9 documents with active graph chunks were `indexed` in MongoDB; no user/chatroom-counter mismatches found |
| Failure-case checks | Isolated checks reproduced password-reset timing, quota drift, lock ownership, refresh rotation, pagination ties, failed-stage accounting, unfinished sibling tasks, frontend auth state, upload hanging, and the citation metric issue |

Failures described below are verified code paths or explicitly identified evaluation blind spots. They are **not claims that the current live data is corrupt**. Isolated reproductions used the actual functions with in-memory substitutes, without injecting failures into the running services.

Live checks used existing documents and messages and routine authentication sessions. No documents, accounts, chatrooms, or messages were created, changed, or deleted, and no paid LLM requests were made. Tests disabled bytecode/cache output, and TypeScript incremental output was disabled. The delivered Markdown report is the only new repository file.

## Must fix

### 1. A password reset can be bypassed by an older token issued in the same second

References: [users/router.py:91](../apps/api/src/knowledge_assistant/users/router.py#L91), [users/router.py:99](../apps/api/src/knowledge_assistant/users/router.py#L99), [auth/deps.py:24](../apps/api/src/knowledge_assistant/auth/deps.py#L24).

- **What this is:** A first password change can skip asking for the temporary password when the token is judged to have been issued after that password was set.
- **Problem:** The comparison truncates the password-change time to whole seconds. An isolated full-flow check showed that a token issued at `.100` seconds passes a reset at `.900` seconds and can choose a new password without knowing the temporary password.
- **Fix:** Include the exact password version or change marker in newly issued tokens and require it to match for this exception. Condition the password write on the same version so a concurrent reset cannot be overwritten.
- **If we skip it:** A reset does not reliably prove that the browser signed in with the new temporary credential. The timing window is narrow, but it crosses a real authentication boundary.

### 2. A quick worker restart can strand a document in `processing` forever

References: [worker.py:52](../apps/api/src/knowledge_assistant/worker.py#L52), [worker.py:114](../apps/api/src/knowledge_assistant/worker.py#L114), [documents/router.py:254](../apps/api/src/knowledge_assistant/documents/router.py#L254).

- **What this is:** Startup recovery requeues processing work older than 30 minutes.
- **Problem:** If the worker crashes during a new document and Docker restarts it seconds later, that document is too young for recovery. Recovery never runs again in the normal loop, and the document cannot be retried or deleted while its status remains `processing`.
- **Fix:** Recheck abandoned work periodically and use a heartbeat or claim ownership to distinguish a dead worker from a slow one. Add a regression check for a crash followed by an immediate restart; the existing MongoDB queue can remain.
- **If we skip it:** A routine container restart can permanently consume a document's processing state until someone repairs the database or restarts the worker again after the threshold.

### 3. Unfinished or failed documents can become searchable before publication

References: [graph_store.py:18](../apps/api/src/knowledge_assistant/indexing/graph_store.py#L18), [graph_store.py:169](../apps/api/src/knowledge_assistant/indexing/graph_store.py#L169), [pipeline.py:164](../apps/api/src/knowledge_assistant/indexing/pipeline.py#L164), [retrieval/search.py:19](../apps/api/src/knowledge_assistant/retrieval/search.py#L19).

- **What this is:** Graph writing creates active `Chunk` and `Fact` nodes before the document's final `indexed` status is committed.
- **Problem:** An embedding failure while refreshing entities after graph writing, or a MongoDB failure recording the completed stage, leaves active graph data behind while the document returns to `queued` or becomes `failed`. Retrieval trusts those graph labels and does not subsequently require MongoDB status `indexed`; a replacement can also appear alongside its old version before finalization.
- **Fix:** As an immediate guard, validate retrieved document IDs against MongoDB before using their evidence. Make graph publication explicit so new chunks/facts remain outside public search until successful completion, including graph views, and clean up failed publication.
- **If we skip it:** Answers can cite incomplete or failed indexing work and mix two versions of a policy. The document list can say a document is unusable while search still uses it.

### 4. Delete and replacement cleanup become difficult to recover after an outage

References: [documents/service.py:127](../apps/api/src/knowledge_assistant/documents/service.py#L127), [pipeline.py:91](../apps/api/src/knowledge_assistant/indexing/pipeline.py#L91), [documents/router.py:293](../apps/api/src/knowledge_assistant/documents/router.py#L293).

- **What this is:** Retirement changes MongoDB to a final status, then removes graph data and the PDF; replacement retires older versions before marking the new one indexed.
- **Problem:** An isolated Neo4j failure occurred after the status became terminal and before PDF deletion; repeating the normal delete then fails status validation. Replacement can similarly retire the usable old version before a later failure prevents the new version from completing.
- **Fix:** Make final cleanup safe to repeat and record enough state for a small reconciliation pass to finish it. Establish a committed publication state for the replacement before irreversible removal of the old copy, with a test for an outage between each store's writes.
- **If we skip it:** Deleted/replaced records can leave searchable graph data or stored PDFs behind, and a failed replacement can remove the previous working version. The search guard in finding 3 reduces exposure but does not finish cleanup or restore availability.

### 5. A slow answer can lose its lock and delete a newer answer's lock

References: [chatrooms/service.py:15](../apps/api/src/knowledge_assistant/chatrooms/service.py#L15), [chatrooms/service.py:86](../apps/api/src/knowledge_assistant/chatrooms/service.py#L86), [chat/stream.py:250](../apps/api/src/knowledge_assistant/chat/stream.py#L250), [clients/embedding.py:9](../apps/api/src/knowledge_assistant/clients/embedding.py#L9).

- **What this is:** A Redis lock permits one answer at a time in a chatroom.
- **Problem:** The lock expires after 180 seconds, while embedding alone can wait 300 seconds. An isolated check reproduced answer A expiring, answer B acquiring the lock, and A blindly deleting B's lock so answer C could also start.
- **Fix:** Give each lock an owner token, renew it during active work, and release it only if that token still owns it. Ensure release has its own `finally` path even if saving the answer fails.
- **If we skip it:** A slow dependency can create overlapping answers, inconsistent conversation history, and repeated model spend in one room.

### 6. Duplicate deletion and failed creation can corrupt the five-chatroom counter

References: [chatrooms/service.py:34](../apps/api/src/knowledge_assistant/chatrooms/service.py#L34), [chatrooms/service.py:58](../apps/api/src/knowledge_assistant/chatrooms/service.py#L58), [chatrooms/service.py:62](../apps/api/src/knowledge_assistant/chatrooms/service.py#L62).

- **What this is:** A saved counter reserves and releases the user's five allowed chatroom slots.
- **Problem:** Two deletion requests that both read the existing room each decrement the counter, because the update checks only the ID and its result is ignored. Creation reserves a slot before insertion and never returns it when insertion definitely fails; both cases were reproduced in isolation.
- **Fix:** Delete conditionally on `deleted_at: None` and decrement only for the request that actually changed it. Compensate definite creation failures and reconcile interrupted writes from the actual active-room count.
- **If we skip it:** Users can lose available slots or exceed the chosen five-room limit. The limit itself is sensible; its counter needs to stay accurate.

### 7. An expired session can leave the interface stuck in a signed-in state

References: [api.ts:29](../apps/web/src/lib/api.ts#L29), [auth.tsx:20](../apps/web/src/lib/auth.tsx#L20), [app-shell.tsx:111](../apps/web/src/components/app-shell.tsx#L111), [login/page.tsx:21](../apps/web/src/app/login/page.tsx#L21).

- **What this is:** The API client owns the access token, while the authentication provider separately owns the interface's sign-in status.
- **Problem:** An isolated check reproduced a successful bootstrap followed by failed refresh: the token became `null` while status stayed `signed-in`. Requests then fail, and the login page redirects the user back to chat; initial refresh network errors can also leave loading unfinished.
- **Fix:** Propagate terminal authentication failures to the provider, clear account/query state, and enter the signed-out flow. Handle rejected bootstrap refreshes with a visible recovery path.
- **If we skip it:** Expired or revoked sessions can require a full page reload to recover, and a brief network outage during startup can leave an indefinite loading screen.

## Should fix

### 8. Concurrent tabs can rotate the refresh cookie into an invalid value

References: [auth/router.py:49](../apps/api/src/knowledge_assistant/auth/router.py#L49), [api.ts:16](../apps/web/src/lib/api.ts#L16).

- **What this is:** Refresh exchanges a browser-wide cookie for a new token, while the frontend shares refresh requests only within one tab.
- **Problem:** Two requests can read the same session and both update it by ID, each returning a different cookie. The isolated handler check confirmed both succeed while one returned cookie is already invalid; if that response arrives last, the browser keeps it.
- **Fix:** Make rotation conditional on the token being exchanged and coordinate refresh between tabs, or support a tightly bounded overlap policy. A conditional database update alone must also handle the losing request gracefully.
- **If we skip it:** Opening or reloading two tabs can unexpectedly break the next refresh and end an otherwise valid session.

### 9. Failed indexing stages omit money already spent

References: [pipeline.py:58](../apps/api/src/knowledge_assistant/indexing/pipeline.py#L58), [indexing/ocr.py:49](../apps/api/src/knowledge_assistant/indexing/ocr.py#L49), [indexing/extract.py:163](../apps/api/src/knowledge_assistant/indexing/extract.py#L163).

- **What this is:** Each indexing stage records its duration, token totals, and cost after its work succeeds.
- **Problem:** If nine paid page calls succeed and the tenth fails, the successful calls' usage is not saved in document totals or stage history. A fake stage that accumulated USD 0.10 before raising reproduced the missing usage increment and missing stage record.
- **Fix:** Persist returned usage and the stage's failure outcome on both success and failure, once outstanding calls have settled. Keep the attempt number and duration so repeated spending is visible.
- **If we skip it:** Document costs understate real spending precisely when retries are consuming limited credit. The provider's bill and application totals become difficult to reconcile.

### 10. Failed parallel work can keep spending into the next retry

References: [indexing/ocr.py:53](../apps/api/src/knowledge_assistant/indexing/ocr.py#L53), [indexing/extract.py:172](../apps/api/src/knowledge_assistant/indexing/extract.py#L172), [indexing/resolve.py:90](../apps/api/src/knowledge_assistant/indexing/resolve.py#L90), [worker.py:122](../apps/api/src/knowledge_assistant/worker.py#L122).

- **What this is:** OCR and extraction run multiple requests together with a semaphore limiting each attempt's concurrency.
- **Problem:** `asyncio.gather()` returns the first exception without cancelling the other work, and the worker can start the next attempt with a fresh semaphore. A two-page check confirmed that the second page completed and updated progress after the stage had already raised.
- **Fix:** Cancel and await unfinished siblings before returning failure, using `TaskGroup` or explicit cancellation and draining. Preserve usage already returned by completed calls, together with finding 9.
- **If we skip it:** Attempts can overlap, exceed the intended concurrency, waste credit, and let old progress updates alter the new attempt's display. Cancelling local work cannot undo a request the provider has already processed.

### 11. A refresh network failure can leave an upload permanently pending

References: [api.ts:88](../apps/web/src/lib/api.ts#L88), [upload-dialog.tsx:179](../apps/web/src/components/documents/upload-dialog.tsx#L179).

- **What this is:** Upload uses an XMLHttpRequest wrapped in a promise so the dialog can display progress.
- **Problem:** Its asynchronous `onload` handler awaits token refresh without catching rejection and settling the outer promise. An isolated check reproduced a `TOKEN_EXPIRED` response followed by network failure: the upload promise remained pending and the dialog's uploading state never finished.
- **Fix:** Catch failures inside the handler and reject the outer promise so the existing upload-error state can run.
- **If we skip it:** A failed refresh can trap the dialog in an uploading state that refuses to close, even though the upload is no longer progressing.

### 12. Older chat history becomes inaccessible after 100 messages

References: [chatroom-view.tsx:105](../apps/web/src/components/chat/chatroom-view.tsx#L105), [chatrooms/router.py:125](../apps/api/src/knowledge_assistant/chatrooms/router.py#L125).

- **What this is:** The API supports an older-message cursor and returns `has_more`.
- **Problem:** The frontend requests the latest 100 messages and discards the pagination information. After roughly 50 question/answer turns, older messages and citations remain stored but cannot be opened from the chat view.
- **Fix:** Use the existing cursor with a small “Load earlier messages” control and preserve the reader's scroll position. Address the cursor tie issue in finding 13 while wiring it up.
- **If we skip it:** Longer-lived rooms appear to lose their history, even though the user has stayed within the intentional five-room limit.

### 13. The message cursor can skip messages with the same timestamp

References: [chatrooms/router.py:134](../apps/api/src/knowledge_assistant/chatrooms/router.py#L134), [shared/time.py:10](../apps/api/src/knowledge_assistant/shared/time.py#L10).

- **What this is:** The older-message cursor accepts a message ID but converts it into a timestamp-only comparison.
- **Problem:** Sorting only by `created_at`, then asking for timestamps strictly earlier than the anchor, skips remaining messages with the same millisecond timestamp. An isolated `limit=1` check reproduced `has_more: true` followed by an empty page while another message still existed.
- **Fix:** Sort by `(created_at, _id)` and use both fields in the cursor boundary, with a matching index. Add a check with two equal timestamps.
- **If we skip it:** Adding frontend pagination will still leave occasional holes in history, particularly around quick canned replies.

### 14. The graph's document selection does not consistently constrain its evidence

References: [graph-page.tsx:207](../apps/web/src/components/graph/graph-page.tsx#L207), [entity-panel.tsx:81](../apps/web/src/components/graph/entity-panel.tsx#L81), [path-finder.tsx:17](../apps/web/src/components/graph/path-finder.tsx#L17), [spaces/router.py:267](../apps/api/src/knowledge_assistant/spaces/router.py#L267).

- **What this is:** The graph offers a document selection that filters the displayed map and fact tables.
- **Problem:** Opening a shared entity fetches all its active-document facts, and connection paths are fetched across the whole space while the selected document remains displayed. Selecting document A can therefore show evidence from document B without making the scope change clear.
- **Fix:** Pass the selected document through entity/path requests and query keys and apply it to the evidence queries. If an operation intentionally explores the whole space, explicitly change the displayed scope for that operation.
- **If we skip it:** Users can attribute another document's rule or relationship to the document they selected. This is a scope/clarity bug; all users are intentionally allowed to read both documents.

### 15. A rejected chat request discards the user's typed question

Reference: [chatroom-view.tsx:123](../apps/web/src/components/chat/chatroom-view.tsx#L123).

- **What this is:** Sending immediately clears the composer and temporarily displays the question as pending.
- **Problem:** A daily-cap rejection, rate limit, or network failure before the stream starts produces a toast and removes the pending question. The backend may never have stored it, and the composer remains empty.
- **Fix:** Restore the question to the draft when the POST is rejected before acceptance, preserving any newer draft the user has started.
- **If we skip it:** Users have to retype questions after expected budget-limit responses. Preserving their text makes the existing limits easier to live with.

### 16. Citation precision gives full credit to the wrong page of an expected document

References: [evaluation/run.py:176](../evaluation/run.py#L176), [evaluation/run.py:165](../evaluation/run.py#L165).

- **What this is:** The evaluation measures expected-page coverage separately from citation precision.
- **Problem:** Precision checks filenames only: a citation to page 99 scores `1.0` when the expected source is page 1 of that file, as an isolated check confirmed. Even an answer citing the correct page plus several unrelated pages from that file can retain perfect precision; the separate coverage metric does not penalize those extras.
- **Fix:** Count a citation as correct only when it matches an expected document/page, reusing the existing page-matching logic. Label the current metric as document precision if retaining it, and add a wrong-page counterexample.
- **If we skip it:** The reported perfect precision can conceal distracting or unsupported page citations. This finding does not establish that the historical answers actually cited wrong pages.

### 17. Graph precision checks against OCR output rather than an independent original

References: [evaluation/kg_eval.py:61](../evaluation/kg_eval.py#L61), [evaluation/kg_eval.py:263](../evaluation/kg_eval.py#L263), [evaluation/kg_eval.py:274](../evaluation/kg_eval.py#L274).

- **What this is:** The graph's precision judge reads document text assembled from stored graph chunks.
- **Problem:** Those chunks are the OCR/transcription output that also produced the graph. If an original says “30 days,” OCR says “300 days,” and extraction preserves “300 days,” this precision check can call it supported because its reference contains the same error.
- **Fix:** Add a small set of human-verified source excerpts or values taken directly from the original sample documents and check against those. Keep the existing judge as a measure of extraction fidelity to OCR text, and state that boundary in result descriptions.
- **If we skip it:** A precision score of 1.00 does not establish fidelity to the original PDF. The independent golden recall set may catch some such errors, but it does not turn this precision source into independent evidence.

### 18. Key initialization reports every failure as an existing key

Reference: [infra/litellm/init-keys.sh:5](../infra/litellm/init-keys.sh#L5).

- **What this is:** The initialization script creates budgeted LiteLLM keys and preserves keys that already exist.
- **Problem:** Any failed `curl` call enters the same “kept key” branch and leaves the script successful. A wrong master key, server error, or connection failure can therefore look like successful setup even when the required service key does not exist.
- **Fix:** Verify that the requested key exists when creation fails; otherwise print a useful sanitized error and exit unsuccessfully. Distinguish the expected existing-key case from authentication or availability failures.
- **If we skip it:** A fresh setup can appear healthy while every model request fails, with misleading initialization logs obscuring the cause.

### 19. The indexing-stuck alert can miss a stranded processing document

References: [rules.yaml:107](../infra/grafana/provisioning/alerting/rules.yaml#L107), [worker.py:123](../apps/api/src/knowledge_assistant/worker.py#L123), [metrics.py:38](../apps/api/src/knowledge_assistant/metrics.py#L38).

- **What this is:** The stuck-indexing alert requires a positive queued-document metric and no completed documents in 30 minutes.
- **Problem:** In the restart failure from finding 2, the only document can remain `processing` while the restarted worker reports zero queued documents. The worker's metrics endpoint stays available, and neither queue-based stuck detection nor target-down detection identifies that abandoned job.
- **Fix:** Export processing count and oldest processing/heartbeat age from a check that keeps running during indexing. Alert on stale processing work independently of queue length, using the same ownership/heartbeat information added for recovery.
- **If we skip it:** The dashboard can look healthy while one user's document remains stuck indefinitely. This is a monitoring gap in the current single-worker setup, not a request for additional monitoring services.

## Nice to have

### 20. Long-document summaries spend their entire excerpt budget on early pages

Reference: [indexing/summary.py:10](../apps/api/src/knowledge_assistant/indexing/summary.py#L10).

- **What this is:** A document description is meant to sample the opening of every page within an 8,000-character limit.
- **Problem:** The excerpt allocates at least 300 characters per page and then cuts the combined string at 8,000 characters. With 100 substantial pages, only about the first 27 page openings reach the summarizer; a synthetic check confirmed page 100 was absent.
- **Fix:** Distribute the same 8,000 characters across all pages, including separator overhead. The prompt budget can stay unchanged.
- **If we skip it:** Catalog descriptions can omit topics introduced late in an otherwise supported 100-page document, making that document harder to discover.

## Where I would put the next effort

1. **Make document work recoverable.** Address findings 2–4, 9–10, and 19 together: abandoned jobs, publication, repeatable cleanup, and honest attempt accounting. Test the small failure points with fake services before trying deliberate outages on disposable data.
2. **Close the authentication and concurrency gaps.** Address findings 1, 5–8, and 11. A focused check for each transition is more valuable here than increasing broad coverage percentages.
3. **Finish the existing user paths.** Address history, evidence scope, and preserving drafts, then strengthen the evaluation counterexamples. These changes improve features that are already present while preserving the current budgets.

The current service layout can support that work. Keep the existing MongoDB queue, shared document helpers, frontend API client, and optional Compose profiles; the improvements belong mainly in their state transitions and existing tests. No definite dead-code or dependency-removal claim was established, so this report does not invent line-count or dependency savings.

One lower-impact API-only race was omitted from the numbered findings to keep this report within 20 items. Generated dependency/build trees were not reviewed file by file.

**Verdict:** A good small-pilot foundation; prioritize worker recovery, graph publication/cleanup, and authentication/concurrency correctness.

**Not checked:** Full visual browser interaction was unavailable because the browser-control connection was not present. Production build/deployment, destructive live integration tests, paid LLM/evaluation reruns, real failure injection, load/performance profiling, dependency vulnerability databases, and backup/restore behavior were not exercised; production build output was avoided to preserve existing files. The full repository has no `.git` metadata in this workspace, so file hashes were used to check that existing source/configuration files stayed unchanged.
