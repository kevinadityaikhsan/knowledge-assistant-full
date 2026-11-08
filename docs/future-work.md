# Future work

This file contains pending work. Remove an item when its implementation and verification are complete; add new proposals here before scheduling them.

## Caching

Status: deferred. The existing in-process cache holds 1,024 query embeddings. Provider prompt-prefix caching and the browser's TanStack Query cache also operate today. The work below concerns additional caching.

- **Page transcription and fact extraction:** reuse results for identical pages during indexing retries and re-uploads. Include page content, task, model, reasoning settings, prompt/schema version and relevant document context in the key. Preserve current validation and usage accounting; test retries and changed prompts before enabling reuse.
- **Space overviews and entity lists:** reuse repeated reads. Invalidate when publishing, activating, deactivating, replacing or deleting a document. Keep space, document scope and access permissions in the key.
- **Search results:** reuse repeated questions within the same authorized spaces and document scope. Use the same publication invalidation as overviews; verify that an inactive or removed document cannot remain in retrieved results.
- **Browser refetch timing:** consider a short stale time for data that changes rarely. Keep explicit invalidation after writes and current polling for queued/processing documents; decide which counts can tolerate a delay.
- **Prompt layout:** inspect whether stable instructions precede variable passages so provider prefix caching can apply. Measure cache-read tokens and cost before changing prompts.

For each candidate, measure repeat frequency and saved latency/cost, then implement only where the benefit justifies invalidation and storage. Conversation-dependent answer caching needs a separate freshness and privacy design.

## Online evaluation and issue detection in the light stack

Status: deferred for `another-research`. These features are configured in this full stack by `infra/mlflow/monitoring.py`.

### Existing capabilities

- The light stack's MLflow AI Gateway routes model calls and records usage against workspace budgets.
- Application traces record individual requests, model decisions, retrieved passages, latency and cost for inspection.
- Offline answer evaluation runs a fixed golden set when invoked; graph evaluation checks extracted facts and entity identity against its own reference set.
- The app's Insights page collects uncovered questions, user downvotes and cross-document conflicts.

### Proposed additions

- **Online evaluation:** register `relevance_to_query` and `retrieval_groundedness` against the light stack's gateway judge endpoint. Sample 25% of completed answers, with groundedness restricted to knowledge answers, and attach assessments to their traces. These assess real questions as they arrive; the offline suite remains the repeatable check against expected answers.
- **Issue detection:** register a daily 09:00 Asia/Jakarta schedule using the gateway review endpoint. Group recurring problems in completed answer traces into MLflow issues with supporting trace links. This adds automatic review across requests to the per-request trace viewer and the app's recorded feedback/conflict views.
- Use a dedicated monitoring workspace/budget, confirm endpoint and scorer registration across restarts, exclude indexing/gateway usage traces, and verify the schedule's timezone. Choose the monitoring budget before enabling paid jobs; the full stack currently caps its monitoring key at USD 2/day.
- Verify setup with fixtures first. A paid smoke check should confirm one assessment and one issue-detection run, including workspace usage accounting.
