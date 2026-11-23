# Future work

This file contains pending work. Remove an item when its implementation and verification are complete; add new proposals here before scheduling them.

## Deployment

- Choose the domain, DNS configuration, VM provider and size, and production host for the web service.
- Configure NGINX with a domain, TLS certificates and renewal on public ports 80 and 443, or use the cloud platform's HTTPS ingress. Define public request-rate limits. Keep application and management services on private interfaces; provide authenticated management access.
- Configure HTTPS cookies and production API settings.
- Define container image publishing and deployment automation, including secrets, database backups and non-overlapping MLflow restarts.
- Verify the target CPU architecture, cAdvisor metrics and capacity under concurrent indexing, evaluation and analytics.

## Capacity and background processing

- Measure peak memory and Docker engine availability during image builds with the full stack running; define reliable local and CI build workflows.
- **Graph layout:** run the complete hub layout in a browser worker with the same iterations and settings. Keep every document hub, discard obsolete results, and terminate work when the map is hidden or disposed. Test navigation responsiveness with thousands of shared-document hubs.
- **Question history lookup:** persist and index normalized questions by room for full-history suggestion exclusion. Preserve punctuation and bilingual matching, and cover records without the normalized field.

## Generated document apps

- Evaluate A2UI catalogs for dynamic native surfaces shared across agents or clients.
- Measure factual accuracy on dense, overlapping policies and total browser memory during extended conversations.
- Resume interrupted generation across API restarts with idempotent model/tool execution.
- Adopt patched CopilotKit dependencies when available; the pinned SDK includes dependencies with published security advisories. Keep request sizes bounded and unused runtime operations inaccessible.
- Evaluate MCP Apps host/resource interoperability when previews need to run in other MCP clients.
- Evaluate stronger browser execution and network isolation for public multi-user deployment, including adversarial navigation, resource exhaustion and concurrent build capacity.

## Memory quality

- Measure preference recall across unrelated topics, contradictory updates and repeated compaction cycles in English and Indonesian. Check ownership, correction priority, summary fidelity, latency and model cost before changing retrieval thresholds or introducing additional memory scopes.

## Agent prompt quality

- Extend held-out English/Indonesian prompt evaluations across OCR, extraction, retrieval, memory, visual edits and quality judges. Measure task accuracy, injected-instruction resistance, uncertainty handling, latency and cost against the prompt quality standard.
- Give each model decision one definition: its schema, its criteria, and its inputs as named JSON fields. The Jev questions, the fallback analysis and the evidence review share that definition. Mem0 extraction takes its rules in the system message. Tests assert the assembled request each entry point sends, including the Jev and fallback analysis paths, generation, evidence review, coverage, compaction, entity merging, change and conflict review, memory extraction and issue detection.

## Spreadsheet analysis tools

- Normalize each logical table when its document is indexed: a typed Parquet table stored with the document's artifacts, holding raw and displayed values and a row-to-cell map, with header rows, totals and units confirmed once per table. Each table gets a schema card (columns, types, sample values, row count) that search can find.
- Give the answer agent a bounded tool loop:
  - `find_tables` searches the schema cards.
  - `describe_table` shows a table's columns, types and samples.
  - `run_sql` runs read-only DuckDB with only the in-scope tables attached, no file or network access, and memory, time and row limits.
  - Query errors return to the agent for a bounded retry, and results carry their source rows, so citations point at cells. The tool loop takes the place of the fixed operation plan, the catalog discovery call and the workbook parsing on each question.
- Add `run_python` for analysis SQL can't express, such as statistics, forecasting and reshaping. It runs in a separate sandbox service:
  - no network, and only the in-scope files mounted read-only for each run
  - no capabilities and a non-root user
  - CPU, memory, process, time and output limits, preferably under a gVisor runtime
  - a pool of sandboxes for concurrency.
  Documents are admin-reviewed, so the isolation guards against mistakes in model-written code.
- Measure the tools against the current workflow on held-out spreadsheet questions (grouped aggregation, joins, period comparisons, worksheets with several tables) before switching. The switch re-indexes existing spreadsheets once.

## Structured business visualization

- Connect Superset MCP when structured business datasets are available. Use synthetic business tables for demonstrations, restrict agent queries to approved datasets, and authorize embedded dashboards and filters per user. Chat visual explanations use document evidence; infrastructure telemetry is outside this feature.

## Document evidence quality

- Verify native-table visualization creation and edits on held-out English and Indonesian requests, including calculation provenance and long worksheet/cell labels.
- Index and verify the remaining public behaviour and medical guidance in individually costed batches.
- Extend grounded-answer, citation and abstention checks to the remaining corpus and held-out English/Indonesian questions, including mixed editions, topic switches and visual edits. Validate labels against the originals and keep answer keys outside indexed spaces.
- Add a public native presentation and verify its conversion, chart labels and physical citation pages.
- Flag malformed Unicode and obscured source passages for review against the PDF. Preserve the source and regenerate affected evidence after confirmed corrections.

## Multi-replica coordination

- Support multiple Mem0 processes with fenced job claims and shared history storage; the memory service runs one writer.
- Add claim ownership tokens and fenced indexing writes for worker reassignment.
- Run answers apart from their HTTP connection. A durable run record executes the answer and streams its events through Redis, so a page on any replica can resume them, and an explicit cancel stops it. Follow-up work such as coverage runs as stored jobs. Until then, the CopilotKit runner keeps active streams in one web process, and MongoDB stores completed answers.
