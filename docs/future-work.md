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
- **Worksheet passage tokens:** worksheet passages write each cell as `A2="value"`. A form writing each row's number once and each cell as its column letter and plain text takes 16% fewer embedding tokens and 12% fewer answer-model tokens on the corpus workbooks, whose headings and column names fill most of each passage. Change it together with another change that re-indexes the workbooks, checking retrieval on spreadsheet questions first.

## Generated document apps

- Generate the web app's API types from FastAPI's OpenAPI schema once JSON responses are response models; one of 52 is, so `src/lib/types.ts` remains the contract module and Postman the runnable contract.
- Measure factual accuracy on dense, overlapping policies and total browser memory during extended conversations.
- Resume interrupted generation across API restarts with idempotent model/tool execution.
- Adopt patched CopilotKit dependencies when available; the pinned SDK includes dependencies with published security advisories. Keep request sizes bounded and unused runtime operations inaccessible.
- Evaluate MCP Apps host/resource interoperability when previews need to run in other MCP clients.
- Evaluate stronger browser execution and network isolation for public multi-user deployment, including adversarial navigation, resource exhaustion and concurrent build capacity.

## Memory quality

- Measure preference recall across unrelated topics, contradictory updates and repeated compaction cycles in English and Indonesian. Check ownership, correction priority, summary fidelity, latency and model cost before changing retrieval thresholds or introducing additional memory scopes.

## Agent prompt quality

- Extend English/Indonesian prompt evaluations across OCR, extraction, retrieval, memory, visual edits and quality judges. Measure task accuracy, injected-instruction resistance, uncertainty handling, latency and cost against the prompt quality standard.

## Entity identity

- Judge a pair of names with a passage naming each, as Graphiti's deduplication gives its judge the source passage, which on 81 sampled pairs set every pair naming one thing apart from all but one distinct pair at about 2.5 times the tokens. Its bar, near 0.65, rests on 9 such pairs: measure it on a larger labelled sample holding more of them, and give the merge set's pairs their passages, before indexing uses it.

## Graph retrieval

- Retrieve through the graph once real use shows an answer whose facts lie on several pages or in several documents that a further search misses: make it a case of `golden.jsonl`, choose among proven graph retrievers, such as neo4j-graphrag's, GraphRAG's local search and HippoRAG, by measuring them on it, then measure extraction against what the chosen retriever reads, entity identity across documents included.

## Spreadsheet analysis tools

- Add `run_python` for analysis SQL can't express, such as statistics, forecasting and reshaping. It runs in a separate sandbox service:
  - no network, and only the in-scope tables files mounted read-only for each run
  - no capabilities and a non-root user
  - CPU, memory, process, time and output limits, preferably under a gVisor runtime
  - a pool of sandboxes for concurrency.
  Documents are admin-reviewed, so the isolation guards against mistakes in model-written code.
- Measure table queries on a worksheet that holds several data tables. No workbook in the corpus has one, so the measurement needs a workbook added to the corpus.

## Visual answers

- Rate `follows_visual` against conversations from real use, and the share of follow-ups whose carried tables keep their aliases.
- Measure how often the visual agent's first surface passes the checks and how often its one correction does, by refusal reason.
- Add a judge inside the answer loop, with charts rendered on the server, if the checks miss problems a review of rendered answers finds in more than one case in ten.
- Offer a one-click chart on numeric prose answers if the draw rule gives charts less often than readers want them.
- Rank each small chart of several by its own measure, as a turned view ranks its rows by its first value column.
- Highlight the categories a chart's point is about, such as one authority in the middle of a ranking, if readers ask how one item compares with others: a chart without it draws that item like every other bar.
- Refuse a calculator whose formula adds a text field's value with `+`, which CopilotKit's `calc` joins as text, if the visual agent's rule for it fails in live cases.

## CopilotKit 2.0

Upgrade from 1.91 once 2.0 is released rather than a release candidate:
- import from the package roots instead of `/v2`, and use `CopilotKitRuntime` and `createCopilotKitRuntimeHandler`;
- give `Math` a KaTeX renderer through `overrides`, as 2.0's own shows a formula's TeX source;
- check nested props such as `yAxis`, series, drawing shapes and table columns strictly in `surfaces.py`, as 2.0's catalog schemas allow keys they do not name;
- capture the catalog and guide again with `UPDATE_CATALOG=1`, then run the browser suite and both visual runners.

## Dashboards

- A dashboard page with its own agent. In chat, a request for a dashboard is answered in prose without a visual, and the agent creates the dashboard with a tool, as a saved page the reader opens. Its design is still to be agreed.

## Structured business visualization

- Connect Superset MCP when structured business datasets are available. Use synthetic business tables for demonstrations, restrict agent queries to approved datasets, and authorize embedded dashboards and filters per user. Chat visual explanations use document evidence; infrastructure telemetry is outside this feature.

## Document evidence quality

- Verify native-table visualization creation and edits on English and Indonesian requests, including calculation provenance and long worksheet/cell labels.
- Run the policy-matrix meaning cases live in English and Indonesian: a wrong paraphrase of a correct quotation, *must* in place of *should*, a dropped condition, an exception such as "unless approved", two documents and missing evidence.
- Keep react-markdown for answers: a streamed comparison table measured a layout-shift total of 0.0001 over three runs (`streaming-layout.spec.ts`), so Streamdown has no shift to remove, and its raw-HTML rendering would need its own image rule. Revisit when streamed code blocks or long documents show visible jumps.
- Measure over repeated live runs how many of a cell's points a policy matrix quotes, in English and Indonesian, against the duties its passages state.
- Index and verify the remaining school behaviour and medical guidance and the HSE guide *Managing for health and safety* in individually costed batches.
- Extend grounded-answer, citation and abstention checks to the remaining corpus and English/Indonesian questions, including mixed editions, topic switches and visual edits. Validate labels against the originals and keep answer keys outside indexed spaces.
- Add a public native presentation and verify its conversion, chart labels and physical citation pages.
- **Retrieval at scale:** measure evidence recall among the fused candidates with facts and entities indexed and in a space of several hundred documents, and raise `CANDIDATES` if labelled evidence falls outside them. Measure the relevance judgment's cost and latency there.
- Flag malformed Unicode and obscured source passages for review against the PDF. Preserve the source and regenerate affected evidence after confirmed corrections.

## Multi-replica coordination

- Support multiple Mem0 processes with fenced job claims and shared history storage; the memory service runs one writer.
- Add claim ownership tokens and fenced indexing writes for worker reassignment.
- Run answers apart from their HTTP connection. A durable run record executes the answer and streams its events through Redis, so a page on any replica can resume them, and an explicit cancel stops it. Follow-up work such as coverage runs as stored jobs. Until then, the CopilotKit runner keeps active streams in one web process, and MongoDB stores completed answers.
