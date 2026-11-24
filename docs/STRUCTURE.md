# Architecture and Code Structure Report (Round 6 — PR #3)

Target branch: `feat/refactor` at HEAD `0221959` (verifying Round 5 resolutions in `0221959` and the full `main...feat/refactor` diff). Standing decisions in `docs/REVIEW-RESPONSE.md` are respected and not re-proposed.

---

## 1. Current Baseline at `0221959`

- **Resolved Round 5 structural items:**
  - `S5-1` (partially): `tables/layout.py:context()` is now the single source of truth for queried table search passages, eliminating double-reporting of rows 1..8 and the `Table 3.1`/`3.2` footnote loss.
  - `S5-2`: `chat/graph.py:table_reasoning()` now escalates on retry when a spreadsheet passage was retrieved, and `chat/analysis.py` aligns `table_data` and fallback wording.
  - `S5-3` (partially): `tables/store.py:_create()` batches multi-row DuckDB inserts, `tables/sandbox.py` replaces dummy-column `get_table_names()` with `json_serialize_sql` and adds `self.lock` around execution/close, and `tables/index.py` shares `DOCUMENT_VALUES` across a document's cards.
  - `S5-4` (partially): All 8 lost invariants (`R5-L-02`) are restored, `scripts/check_comments.py` covers inline Python, JSX block comments, and config files, and most docs/Postman descriptions are synced.
- **Carried-forward items from Round 4 (`S4-1`, `S4-2`):** Unchanged at `0221959` (no action taken in this commit; still open as recorded in Round 4/5).
- **Conventions (`AGENTS.md`):** Tracked code, config, and docs remain clean of before/after history and compatibility shims ("IT IS WHAT IT IS"). `python docs/technical-documentation/build.py --check` passes cleanly.

---

## 2. Round 6 Structural Items (`S6-1`..`S6-5`)

### `S6-1`: Enforce a real serialized BSON size boundary for `documents.tables` (`R5-H-07`)
**Files:** `apps/api/src/knowledge_assistant/tables/{store,index,structure}.py`

`DOCUMENT_VALUES = 20_000` only bounds one list (`card["values"]`), leaving `embedding` (9.6 KiB/card), `columns` (unbounded width), `samples` (3 x all columns x 200 chars), and `_fallback` `title` uncapped. Legal workbooks well below `MAX_CELLS = 250_000` still exceed MongoDB's 16 MiB document limit (16.70–20.99 MiB reproduced).
- Truncate `card["title"]` in `store.py`, cap sample-column breadth or total serialized card bytes per document (e.g., measure `bson.encode` and progressively trim `values`/`samples`, or move table cards + embeddings into a dedicated `table_cards` collection keyed by `document_id`, which also reduces document-read payload size in `S4-2`).

### `S6-2`: Align `tables/` header-origin resolution, year-row promotion, convergence performance, and diff capping (`R6-H-01`, `R6-M-01`, `R6-M-03`, `R6-M-05`, `R6-M-06`, `R6-M-07`)
**Files:** `apps/api/src/knowledge_assistant/tables/{layout,compare}.py`, `documents/spreadsheets.py:456-459`, `indexing/changes.py:146`

Several small boundary mismatches in the `tables/` pipeline share one root cause — running structural passes in the wrong order or on partial projections:
- **Merged spans before `_header_rows()` (`R6-M-01`):** `_header_rows()` runs before `_merged_origin()`, dropping real merged header `D7:AE7` on `Table 5.4` because its anchor `D7` is left of `first_value=E`.
- **Precomputed sets in `layout()` (`R6-M-07`):** Computing `populated` and `texted - numeric` once before the convergence loop eliminates the 15.2 s overhead on cascading 200k-cell sheets.
- **Line-safe `context()` assembly and `MAX_EVIDENCE_CHARS` (`R6-M-05`):** Building `context()` line-by-line within `CONTEXT_CHARS` (always keeping title + bounded `Columns:` before whole notes) and keeping `total > MAX_EVIDENCE_CHARS` active on the `contexts` branch fixes the 6,000-char off-by-one, `Columns:` drop, mid-note split, and evidence cap bypass together.
- **Format- and label-aware `_year_rows()` (`R6-H-01`, `R6-M-03`):** Checking displayed text (`^\d{4}$`), empty/header-like label cells, and merged value spans stops `_year_rows()` from eating real data rows (`1850`, `$2,000`) while catching merged year subheaders (`B2:C2=2018`).
- **Single-pass sorted diff capping (`R6-M-06`):** Sorting active and removed sheets by `page` before applying per-sheet and global caps — and tracking omitted real change counts separately from sentinel items — prevents `'1 more table changes'` from sorting to index 0 and keeps the remainder count exact.

### `S6-3`: Scope-aware SQL citation extraction and cancellation-safe workspace shutdown (`R6-H-02`, `R6-M-02`)
**Files:** `apps/api/src/knowledge_assistant/tables/{sandbox,agent}.py`

- **Lexical CTE scope (`R6-H-02`):** Replace the flat `names - defined` subtraction in `Workspace.tables()` with a scoped recursive walk over `json_serialize_sql` (respecting `cte_map` scope/order and never subtracting schema-/catalog-qualified `BASE_TABLE` refs) or with `EXPLAIN (FORMAT JSON)` over the real in-memory tables.
- **Deterministic shutdown (`R6-M-02`):** Add a `self._closed` guard checked under `self.lock` right before `execute(sql)`, catch `duckdb.InterruptException` in `tables()`, and replace `anyio.CancelScope(shield=True)` in `agent.py:232` with an `asyncio`-native shielded teardown so a second `Task.cancel()` cannot leak an open DuckDB connection.

### `S6-4`: Decouple retry table escalation from non-table worksheet chunks (`R6-M-04`)
**Files:** `apps/api/src/knowledge_assistant/chat/graph.py:276-284`, `tables/agent.py`

Using `any(source.get("worksheet") for source in state["sources"])` conflates prose/index worksheets (`Index`, `layout=None`) with queried data tables, and cannot fire when a row-label lookup (`"Darlington"`) never retrieves `Table 9`'s row-less `context()` passage in Neo4j. On retry (`retrieval_attempts > 1`), checking either a retrieved queried-table marker or a cheap `names()`/`mentions()` hit against in-scope `documents.tables` cards (projected without embeddings) closes both the false-negative blind spot and the prose-sheet false trigger.

### `S6-5`: Tighten `scripts/check_comments.py` lexical handling and finish doc/Postman sync (`R5-L-01`, `R5-L-05`)
**Files:** `scripts/check_comments.py`, `AGENTS.md:39`, `docs/technical-documentation/sections/05-chat.html:42`, `postman/knowledge-assistant.postman_collection.json:5181`

- In `scripts/check_comments.py`, disable regex scanning for CSS (`line_comments=False`), support `${...}` template nesting and JSX text/tags (or delegate TS/TSX scanning to TypeScript's scanner in `apps/web`), apply `DIRECTIVES` to `/* */` with word-boundary checks, keep PEP 723 blocks contiguous, and include `.conf` (or state the exact checked extensions in `AGENTS.md:39`).
- Update `docs/technical-documentation/sections/05-chat.html:42` to describe broadened `table_data` and the retry route, rebuild `main.html`, and note `.source` in Postman's `POST /documents` description.
