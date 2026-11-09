# Future work

This file contains pending work. Remove an item when its implementation and verification are complete; add new proposals here before scheduling them.

## Caching

The in-process cache holds 1,024 query embeddings. Provider prompt-prefix caching and the browser's TanStack Query cache serve their respective requests. The proposals below cover additional caching.

- **Page transcription and fact extraction:** reuse results for identical pages during indexing retries and re-uploads. Include page content, task, model, reasoning settings, prompt/schema version and relevant document context in the key. Preserve current validation and usage accounting; test retries and changed prompts before enabling reuse.
- **Space overviews and entity lists:** reuse repeated reads. Invalidate when publishing, activating, deactivating, replacing or deleting a document. Keep space, document scope and access permissions in the key.
- **Search results:** reuse repeated questions within the same authorized spaces and document scope. Use the same publication invalidation as overviews; verify that an inactive or removed document cannot remain in retrieved results.
- **Browser refetch timing:** consider a short stale time for data that changes rarely. Keep explicit invalidation after writes and current polling for queued/processing documents; decide which counts can tolerate a delay.
- **Prompt layout:** inspect whether stable instructions precede variable passages so provider prefix caching can apply. Measure cache-read tokens and cost before changing prompts.

For each candidate, measure repeat frequency and saved latency/cost, then implement only where the benefit justifies invalidation and storage. Conversation-dependent answer caching needs a separate freshness and privacy design.

## Deployment

- Choose the domain, DNS configuration, VM provider and size, and production host for the web service.
- Define a TLS reverse proxy with public ports 80 and 443, upload limits and request-rate limits. Keep application and management services on private interfaces; provide authenticated management access.
- Configure HTTPS cookies and production API settings.
- Define container image publishing and deployment automation, including secrets, database backups and non-overlapping MLflow restarts.
- Verify the target CPU architecture, cAdvisor metrics and capacity under concurrent indexing, evaluation and analytics.

## Capacity and background processing

- **Graph layout:** run the complete hub layout in a browser worker with the same iterations and settings. Keep every document hub, discard obsolete results, and terminate work when the map is hidden or disposed. Test navigation responsiveness with thousands of shared-document hubs.
- **Conversation reconciliation:** fetch newly saved messages without refetching every loaded history page. Preserve older messages, pagination boundaries, citation freshness and interrupted-stream confirmation; retain an explicit full refresh.
- **Question history lookup:** persist and index normalized questions by room for full-history suggestion exclusion. Preserve punctuation and bilingual matching, and cover records without the normalized field.

## Multi-replica coordination

- Use shared quota serialization across API replicas.
- Add claim ownership tokens and fenced indexing writes for worker reassignment.
