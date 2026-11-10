# Future work

This file contains pending work. Remove an item when its implementation and verification are complete; add new proposals here before scheduling them.

## Deployment

- Choose the domain, DNS configuration, VM provider and size, and production host for the web service.
- Configure NGINX with a domain, TLS certificates and renewal on public ports 80 and 443, or use the cloud platform's HTTPS ingress. Define public request-rate limits. Keep application and management services on private interfaces; provide authenticated management access.
- Configure HTTPS cookies and production API settings.
- Define container image publishing and deployment automation, including secrets, database backups and non-overlapping MLflow restarts.
- Verify the target CPU architecture, cAdvisor metrics and capacity under concurrent indexing, evaluation and analytics.

## Capacity and background processing

- **Graph layout:** run the complete hub layout in a browser worker with the same iterations and settings. Keep every document hub, discard obsolete results, and terminate work when the map is hidden or disposed. Test navigation responsiveness with thousands of shared-document hubs.
- **Conversation reconciliation:** fetch newly saved messages without refetching every loaded history page. Preserve older messages, pagination boundaries, citation freshness and interrupted-stream confirmation; retain an explicit full refresh.
- **Question history lookup:** persist and index normalized questions by room for full-history suggestion exclusion. Preserve punctuation and bilingual matching, and cover records without the normalized field.

## Multi-replica coordination

- Use shared quota serialization across API replicas.
- Support multiple Mem0 processes with fenced job claims and shared history storage; the memory service runs one writer.
- Add claim ownership tokens and fenced indexing writes for worker reassignment.
