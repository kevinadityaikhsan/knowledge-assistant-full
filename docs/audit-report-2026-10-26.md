# Knowledge Assistant fix verification audit

**Date:** 26 October 2026, Asia/Jakarta  
**Scope:** Follow-up verification of the 20 findings in [the original audit](audit-report-2026-10-25.md), the supplied implementation report, current source, isolated failure checks, and Playwright checks of the local web application.

## Assessment

**What this change does:** The fixes add worker heartbeats and recovery, deferred cleanup, explicit graph publication, owner-checked chat locks, safer authentication, usable history paging, and more meaningful evaluation scores. They preserve the existing service layout and product limits.

**Result: 15 original findings appear resolved, four are partially fixed, and one is explicitly deferred.** The implementation is a substantial improvement, but the claim that all 20 findings are fully fixed is too strong. Four remaining failure and concurrency cases are described below.

**Load assumed:** The same small internal pilot as the original audit: one API instance and one indexing worker on one Docker host, with overlapping users, browser tabs, uploads, and requests. The five-chatroom limit, pending-upload limits, small model budgets, shared spaces, and optional infrastructure profiles remain deliberate choices. Existing access tokens remaining valid until expiry after a password change are part of the contract, not a new finding.

The workspace has no Git metadata. This review compares the current implementation with the original findings and the supplied fix report; it cannot attribute every change to a particular commit.

## Verification and evidence limits

### Source and automated checks

| Check | Result |
|---|---|
| API unit tests | **67 passed; 4 integration tests deselected** |
| API Ruff lint and formatting | Passed; 94 Python files already formatted |
| Embedding/evaluation Ruff lint and formatting | Passed; 4 Python files already formatted |
| Web ESLint | Passed |
| TypeScript, `tsc --noEmit --incremental false` | Passed |
| Running services | App services healthy; worker running; `litellm-init` exited successfully |
| API liveness | HTTP 200, `status: ok` |
| Password reset during a password change | Isolated check rejected the conditional write with `SESSION_EXPIRED` and started no new session |
| Concurrent refresh rotation | Isolated handler check returned access tokens to both requests and set a cookie on exactly one response |
| Pagination ties | Isolated handler check returned all three messages sharing one timestamp, with `limit=1` |
| Worker recovery | Checked heartbeat cutoff and the split between requeueing and failing exhausted attempts |
| Cleanup after an outage | Checked that retirement stays flagged after failure and that graph/PDF removal can be retried; the entity-refresh gap remains in follow-up finding 4 |
| Citation metrics | Wrong page scored `0` for page precision and `1` for document precision; one correct and one wrong citation scored `0.5` for page precision |
| Independent evaluation sources | All 7 golden-set document filenames mapped to nonempty original source text |
| Remaining failure cases | Isolated checks reproduced all four follow-up findings below |

The automated checks above were performed during this follow-up audit, including its preceding review turn. The existing tests for cancelling sibling calls, recording failed-stage usage, and sampling late pages also passed. Passing tests do not establish coverage of the remaining races: the counter, renewal, publication, and entity-cleanup cases needed separate reproductions.

### Playwright browser checks

**Runner:** Playwright 1.63.0 with headless Chromium 153.0.8010.12. The local Next.js development server was started for these checks. Desktop checks used a 1366 × 900 viewport; the phone check used Playwright's iPhone 13 emulation, with a 390-pixel-wide CSS viewport. Phone emulation uses Chromium, not a physical iPhone or Safari.

**Result: 12 scenarios passed, with no captured uncaught page errors.** Desktop light/dark and phone screenshots were also inspected. Screenshots and the temporary test runner were kept outside the repository; the report is the deliverable.

| Scenario | Evidence type | Result |
|---|---|---|
| Sign in through the actual login form and reach chat | Live application and API | Passed |
| Open two tabs together, then reload one | Live application and API | All three observed refresh responses returned HTTP 200; tabs stayed usable |
| Select the SIH document and open the shared entity `Aktiva Lancar` | Live application and API | Entity facts narrowed from 25 across documents to 1 in SIH; facts and mentions belonged to the selected document |
| Display the selected entity in desktop dark mode | Live application and API | Evidence panel remained usable; document width stayed within the 1366-pixel viewport |
| Open a connection through the selected document | Live application and API | A connection was returned and displayed; every returned fact belonged to that document |
| Load a 125-message room over three pages | Actual browser components; browser-only message responses | All 125 appeared; existing content moved only 0.25 and 0.375 pixels when older pages were added |
| Reject a submitted question with HTTP 429 | Actual browser components; browser-only rejected POST | Question returned to the composer and sending became available again |
| Show a failed indexing stage with returned usage | Actual browser components; browser-only document response | Displayed `Reading the pages · failed`, the error in its title, and `$0.10` |
| Return `TOKEN_EXPIRED` for an upload, then fail refresh at the network boundary | Actual browser components; browser-only failures | Upload left its pending state, showed the error, and allowed the dialog to close |
| Expire a session after sign-in | Actual browser components; browser-only 401 responses | Redirected to a usable login form |
| Fail bootstrap refresh at the network boundary | Actual browser components; browser-only failure | Reached a usable login form instead of an endless loading state |
| Open scoped graph details in phone dark mode | Live application and API | Displayed the selected document's one fact; document width stayed within the 390-pixel viewport |

The first browser run exposed two test-harness assumptions: the draft was restored before query invalidation finished enabling Send, and a failed upload offers Cancel rather than Done. The assertions were corrected to wait for recovery and use the actual dialog behavior; all 12 scenarios then passed. No application changes were needed for those checks.

Live checks used existing documents, existing chatrooms, and routine authentication sessions. Browser-only fixtures intercepted responses inside the test browser. Rejected chat and upload requests never reached the API. A separate interception guard blocked unexpected non-authentication writes; none occurred. No documents, accounts, chatrooms, messages, feedback, or configuration were created, changed, or deleted, and no paid LLM requests were made.

The four remaining defects were reproduced with actual Python functions and in-memory service substitutes. These are verified failure paths, not claims that the live database is currently corrupt. Browser checks verify the rendered user flows; they do not simulate real Redis, MongoDB, Neo4j, or embedding-service outages.

## Disposition of the original 20 findings

“Resolved” means no remaining defect was found in that fix within this review's scope. It does not mean every possible failure was exercised against live services.

| Original finding | Status | Assessment |
|---|---|---|
| 1. Same-second token bypasses reset | Resolved | Tokens carry the password's millisecond stamp, the temporary-password exception requires equality, and the password write is conditional on the checked password version. |
| 2. Restart strands processing | Resolved, with a timing caveat | Heartbeats and repeated recovery remove the startup-only recovery gap. Attempts limit crash-loop retries. Maintenance runs between indexing jobs, so recovery is not guaranteed within three minutes while another document is being processed. |
| 3. Searchable before publication | **Partial** | Writing inactive chunks/facts and filtering chat sources by MongoDB status are correct improvements. Public graph queries still trust active labels after failed publication; see follow-up finding 1. |
| 4. Cleanup lost after outage | **Partial** | Durable `cleanup_pending` and publishing a replacement before retiring older versions improve recovery. An interrupted entity refresh loses the IDs it needs on retry; see follow-up finding 4. |
| 5. Slow answer loses its lock | **Partial** | Owner tokens, owner-checked release, and normal renewal are correct. A renewal exception or loss of ownership does not stop the answer; see follow-up finding 3. |
| 6. Chatroom counter drift | **Partial** | Conditional deletion and compensation improve the original cases. The new recount can erase an in-flight reservation; see follow-up finding 2. |
| 7. UI stuck signed in | Resolved | The provider receives terminal authentication failures and clears session/query state. Playwright verified session expiry and bootstrap network failure. |
| 8. Tabs break refresh cookie | Resolved | Browser locks serialize refresh across tabs, and server rotation checks the exchanged hash. Both the isolated rotation race and live multi-tab browser check passed. |
| 9. Failed stages hide spend | Resolved | Stage recording runs on failure as well as success and includes returned usage and error details. Unit and browser checks passed. |
| 10. Failed calls keep spending | Resolved | The shared helper cancels and awaits unfinished siblings before raising. Its regression test passed. Cancellation cannot undo provider work already processed. |
| 11. Upload stuck pending | Resolved | Rejections inside the asynchronous XHR load handler settle the outer promise. Playwright verified the refresh-network-failure case. |
| 12. History capped at 100 | Resolved | Infinite-query pagination exposes older messages. Playwright loaded 125 messages while preserving the reader's position. |
| 13. Cursor skips equal timestamps | Resolved | Sort, cursor boundary, and index use timestamp plus ID. The isolated equal-timestamp case passed. |
| 14. Graph document selection ignored | Resolved for the reported entity/path flows | Document scope reaches entity facts, mentions, suggested-question queries, connection queries, and frontend query keys. Live Playwright checks confirmed selected-document facts, mentions, and a connection. |
| 15. Rejected question lost | Resolved | The question returns to an empty draft after rejection before acceptance. Playwright verified HTTP 429 rejection and subsequent recovery. |
| 16. Wrong page counts as precise | Resolved | Page precision checks the expected page range. The retained document-only score has its own explicit name. Counterexamples passed. |
| 17. Graph precision judged against OCR | Resolved | Precision uses the original source strings used to build all seven sample documents, independently of stored OCR chunks. No paid judge rerun was performed. |
| 18. Every key failure reads “kept key” | Resolved by source review | The script checks the requested key's hash, fails unsuccessful creation, and the worker waits for successful initialization. The current init service exited successfully; the four scripted failure scenarios in the supplied fix report were not independently rerun. |
| 19. Alert misses stranded work | **Mitigated / deferred** | Recovery addresses dead claims, but the alert remains queue-based. A lone hung processing job with a fresh heartbeat remains undetected by this alert; the worker explicitly documents that deferred watchdog. |
| 20. Summaries skip late pages | Resolved | Removing the final truncation lets every page contribute its opening text. The 100-page excerpt regression test passed. |

## Must fix

### 1. A failed document can still appear in the public graph

**Original finding:** 3.  
**References:** [indexing/pipeline.py:100](../apps/api/src/knowledge_assistant/indexing/pipeline.py#L100), [retrieval/search.py:123](../apps/api/src/knowledge_assistant/retrieval/search.py#L123), [spaces/facts.py:97](../apps/api/src/knowledge_assistant/spaces/facts.py#L97), [spaces/router.py:89](../apps/api/src/knowledge_assistant/spaces/router.py#L89).

- **What this is:** Finalization activates the document's chunks and facts in Neo4j, then commits its `indexed` status in MongoDB. Chat retrieval checks both stores; public graph queries rely on Neo4j labels.
- **Problem:** If activation succeeds but the MongoDB status write fails on the third attempt, failure handling marks the document `failed` while its graph data remains active. Graph facts, entity evidence, and paths can still use it, even though chat correctly excludes it.
- **Fix:** Apply the MongoDB indexed-document boundary throughout public graph evidence queries, including facts, mentions, paths, and overview evidence. Preserve the ability to inspect unpublished facts inside indexing's conflict check; that internal flow has a different publication boundary.
- **If we skip it:** Users can still read failed or unfinished indexing output as published graph evidence, and deleted/replaced data awaiting cleanup can remain visible there.

**Reproduction:** An isolated check ran `_finalize()` with successful graph activation and a failed MongoDB status write, then ran final-attempt failure handling. The resulting document was `failed` while graph data stayed active. The public fact endpoint had no indexed-document filter, whereas the chat source guard excluded that same document. Add a regression test for this boundary that keeps the public graph hidden even when cleanup also fails.

### 2. Recounting chatrooms can erase another request's reservation

**Original finding:** 6.  
**References:** [chatrooms/service.py:43](../apps/api/src/knowledge_assistant/chatrooms/service.py#L43), [chatrooms/service.py:46](../apps/api/src/knowledge_assistant/chatrooms/service.py#L46), [chatrooms/service.py:74](../apps/api/src/knowledge_assistant/chatrooms/service.py#L74).

- **What this is:** Creation reserves a counter slot before insertion. If the counter looks full, another request recounts saved active rooms and overwrites the counter before retrying its reservation.
- **Problem:** With four rooms, request A reserves slot five and pauses before insertion. Request B sees a full counter, counts only the four saved rooms, overwrites the counter with four, and reserves another slot. Both requests then insert successfully.
- **Fix:** Coordinate each user's recount, reservation, insertion, and deletion so a recount cannot overwrite outstanding work. If using a per-user lock, all these writers must participate; a conditional counter write alone cannot distinguish an outstanding reservation from a leaked one.
- **If we skip it:** Two tabs can exceed the chosen five-room limit and leave the counter inaccurate again.

**Reproduction:** A deterministic check paused request A after reservation, completed request B's recount/reservation/insertion, then resumed A. It ended with **six active rooms and a saved count of five**. Keep that interleaving as the regression case.

### 3. An answer continues after its lock-renewal task fails

**Original finding:** 5.  
**References:** [chatrooms/service.py:118](../apps/api/src/knowledge_assistant/chatrooms/service.py#L118), [chatrooms/service.py:122](../apps/api/src/knowledge_assistant/chatrooms/service.py#L122), [chat/stream.py:220](../apps/api/src/knowledge_assistant/chat/stream.py#L220), [chat/stream.py:260](../apps/api/src/knowledge_assistant/chat/stream.py#L260).

- **What this is:** A background task renews the answer's 60-second Redis lock every 20 seconds. The stream creates this task but does not monitor whether it remains healthy.
- **Problem:** One Redis exception ends renewal permanently while the answer continues. The remaining lease can then expire and another answer can start in the room. A renewal result of zero, meaning ownership was lost, is also ignored.
- **Fix:** Supervise the renewal task and stop the owning answer when renewal fails or ownership is lost. Keep the owner-checked release and the independent release path when saving fails.
- **If we skip it:** A temporary Redis failure can still lead to overlapping answers, inconsistent conversation history, and repeated model spending.

**Reproduction:** An isolated check made the first renewal raise a connection error. The keeper task exited after one call, and the stream has no path that observes that failure before its normal finalization. The overlap follows once the unrenewed lease expires; this audit did not wait for expiry against live Redis or issue paid answers. Add checks for both a raised renewal error and a zero ownership result.

## Should fix

### 4. Cleanup can finish without repairing the entities the deleted document changed

**Original finding:** 4.  
**References:** [indexing/graph_store.py:137](../apps/api/src/knowledge_assistant/indexing/graph_store.py#L137), [indexing/graph_store.py:223](../apps/api/src/knowledge_assistant/indexing/graph_store.py#L223), [indexing/graph_store.py:233](../apps/api/src/knowledge_assistant/indexing/graph_store.py#L233), [documents/service.py:150](../apps/api/src/knowledge_assistant/documents/service.py#L150).

- **What this is:** Removal finds the affected entity IDs, deletes the document's graph contributions, then recomputes those entities' names, aliases, document lists, and embeddings from surviving mentions.
- **Problem:** If entity refresh fails after graph deletion, `cleanup_pending` stays set correctly. On retry, however, the deleted links no longer identify the affected entities. The retry refreshes nothing, deletes the PDF, and clears the flag while entity metadata can still contain the deleted document's contribution.
- **Fix:** Persist the affected entity IDs before deleting the links that identify them, and retain that work until entity refresh succeeds. Clear the pending state only after both document removal and entity repair complete.
- **If we skip it:** Shared entities can permanently retain old names, aliases, document lists, or search embeddings; unreferenced entities can also remain stored.

**Reproduction:** A check used the actual removal and cleanup functions with a fake graph driver. Graph deletion succeeded, the subsequent embedding call failed, and a second cleanup cleared `cleanup_pending` without retrying that entity's refresh. The entity kept its old name. Add the same delete-success/refresh-failure/retry sequence as a regression test.

## Assessment of the implementation choices

- **Inactive graph writes plus a chat publication guard are the right direction.** Publishing chunks and facts together prevents partial graph-label changes. The remaining work is to extend that boundary to every public reader, as follow-up finding 1 explains.
- **Checking unpublished facts for conflicts is necessary.** The new document must be compared before publication, so the conflict check correctly allows its own inactive facts while comparing against the other active documents. A blanket ban on inactive facts would break that flow.
- **Recovery attempt limits improve the original proposal.** A document that repeatedly crashes the worker now has a path to `failed` rather than an endless automatic retry. The deliberate lack of a claim token remains a documented limitation; multiple-worker takeover testing was outside the single-worker load assumed here.
- **Keeping the old version until publication is safer.** A failed new version no longer deliberately retires the only usable old version first. Repeatable cleanup is also appropriate; follow-up finding 4 concerns the entity-repair step that still falls outside successful retry.
- **The independent graph evaluation source is stronger than the old OCR reference.** It covers every sample document without maintaining a second hand-picked excerpt set. Its results still measure the generated sample corpus, and the historical README score labelled as support from transcribed documents should not be read as a newly rerun original-source score.
- **Separate page and document precision is clearer.** It preserves the old measurement without presenting it as evidence that page citations are precise.
- **Strict key initialization improves setup diagnosis.** Looking up the requested key by hash avoids putting the raw key in that lookup URL, and requiring init completion before worker startup makes setup failures operationally visible.
- **Allowing all page openings is a reasonable summary tradeoff.** At the supported 100-page limit, the excerpt remains bounded by that page limit and includes late pages. It increases input relative to the old 8,000-character truncation; no new cost measurement was performed.
- **The watchdog is a documented deferral, not a completed alert fix.** Heartbeats prove that a worker is alive, not that indexing is progressing. The existing queue-based alert still cannot identify every lone processing stall. Maintenance is checked at startup and between jobs, so “every minute” describes the loop's check interval rather than a separate continuously scheduled maintenance task.

## Verdict

**Fix follow-up findings 1–3 first. Address finding 4 before describing cleanup as fully recoverable.** The browser checks support the claimed improvements to session handling, multi-tab refresh, history, draft preservation, failed-stage display, upload recovery, and graph document scope. They do not close the remaining backend failure paths.

This audit changed no application code, dependencies, service configuration, or existing audit report. The new repository deliverable is this Markdown report; temporary browser scripts, result JSON, and screenshots were stored outside the workspace.

**Not checked:** Production build/deployment, Firefox or WebKit/Safari, physical devices, paid end-to-end or evaluation reruns, deliberate live dependency outages, sustained load, dependency vulnerability databases, and backup/restore behavior. Full evaluation-script CLI execution was not completed because the offline uv cache was inaccessible in the sandbox; the scorer and source-map checks used isolated local Python execution instead.

**Risk:** Four reproduced failure/concurrency gaps remain despite passing normal tests; original finding 19 remains explicitly deferred.
