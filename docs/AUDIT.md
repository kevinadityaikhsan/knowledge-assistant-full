# Implementation Audit (Round 6 — PR #3)

Target branch: `feat/refactor` at HEAD `0221959`, verifying commit `0221959` (developer responses to Round 5 findings `R5-H-01` through `R5-L-06` and `S5-1` through `S5-4`) and auditing the full PR #3 diff (`main...feat/refactor`) across `tables/`, `documents/spreadsheets.py`, `indexing/`, `chat/`, `scripts/check_comments.py`, docs/Postman, and the web client.

Per Round 6 instructions, checks already run at `0221959` (ruff, `check_comments.py`, 523 API unit tests, web lint/typegen/tsc, 187/187 Playwright tests, offline eval/settings/guide checks, and the live workbook/decision runs) were not re-run. Every finding below was verified directly against `0221959` code and reproduced with minimal inline Python or Node scripts (including runs against all 18 worksheets of `evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx`). Standing decisions in `docs/REVIEW-RESPONSE.md` (trusted admin-reviewed documents, hidden rows/sheets kept, `R4-M-05` and `H-06` refuted on MongoDB 9.0.2, hand-applied one-off DB operations, fresh-start repository, one-sentence/one-line/no-semicolon comment rule) are respected and not re-raised.

---

## Summary of Open Findings

| ID | Severity | Area | Location | Status |
|---|---|---|---|---|
| `R5-H-07` | High | Tables Store / MongoDB 16 MiB BSON Limit | `apps/api/src/knowledge_assistant/tables/store.py:21, 102-137`, `tables/index.py:27-37`, `tables/structure.py:219` | Incomplete (`R5-H-07`) |
| `R6-H-01` | High | Version Diff / `_year_rows()` False-Positive Promotion | `apps/api/src/knowledge_assistant/tables/compare.py:19, 34-49` | New (`0221959`) |
| `R6-H-02` | High | Tables Sandbox / Flat CTE Scope Drops or Swaps Citations | `apps/api/src/knowledge_assistant/tables/sandbox.py:73-91` | New (`0221959`) |
| `R6-M-01` | Medium | Layout / Real Corpus `Table 5.4` Drops Merged Header `D7:AE7` | `apps/api/src/knowledge_assistant/tables/layout.py:131-139, 210-214` | New (real workbook) |
| `R6-M-02` | Medium | Tables Sandbox / `close()` Pre-Execute Race & `anyio` Shield | `apps/api/src/knowledge_assistant/tables/sandbox.py:75, 95-115, 127-131`, `tables/agent.py:232-233` | New (`0221959`) |
| `R6-M-03` | Medium | Version Diff / `_year_rows()` Merged/Partial Misses & Asymmetry | `apps/api/src/knowledge_assistant/tables/compare.py:34-45`, `tables/layout.py:180-184, 294-298` | New (`0221959`) |
| `R6-M-04` | Medium | Chat Routing / Retry Blind Spot & Prose Over-Trigger | `apps/api/src/knowledge_assistant/chat/graph.py:276-284`, `tables/layout.py:266-277`, `documents/spreadsheets.py:491, 512` | New (`0221959`) |
| `R6-M-05` | Medium | Context Passage / 6,000-Char Off-By-One, Note Split & Cap Bypass | `apps/api/src/knowledge_assistant/tables/layout.py:266-277`, `documents/spreadsheets.py:456-459` | New (`0221959`) |
| `R6-M-06` | Medium | Version Diff / Closing-Item Sort Inversion & Cap Miscount | `apps/api/src/knowledge_assistant/tables/compare.py:139-162`, `indexing/changes.py:146` | New (`0221959`) |
| `R6-M-07` | Medium | Layout / Convergence Loop 15.2 s Rebuild Overhead | `apps/api/src/knowledge_assistant/tables/layout.py:70, 83, 200-208` | New (`0221959`) |
| `R5-L-01` | Low | Comment Checker / TSX, Nested Template, CSS & Config Gaps | `scripts/check_comments.py:24-41, 81-87, 92-123, 132-168, 188-189, 203-206` | Incomplete (`R5-L-01`) |
| `R5-L-05` | Low | Docs & Contract / `05-chat.html:42`, `AGENTS.md:39`, Postman | `docs/technical-documentation/sections/05-chat.html:42`, `AGENTS.md:39`, `postman/knowledge-assistant.postman_collection.json:5181` | Incomplete (`R5-L-05`) |
| `R6-L-01` | Low | Layout & Spreadsheets / `Decimal("sNaN")`, Gap, Headings & Merges | `documents/spreadsheets.py:48, 73, 220-221`, `tables/layout.py:131-139, 214-218, 260, 302, 313` | New |
| `R6-L-02` | Low | Embedding, Prompts & Phrase Matching Minor Nits | `clients/embedding.py:77`, `tables/structure.py:41, 89-92`, `tables/store.py:80-82`, `chat/analysis.py:170`, `evaluation/decision_cases.json:33-45, 76-104` | New |
| `R6-L-03` | Low | Web Query Param, Viewer Selector & Admin Limit Race Nits | `apps/web/src/features/chat/new-chat.tsx:56`, `visualization-viewer.tsx:65`, `apps/api/src/knowledge_assistant/users/router.py:200-208, 219-231` | New |

Counts: 0 Critical, 3 High, 7 Medium, 5 Low (15 open items: 3 incomplete Round 5 items carried forward under their existing IDs, 12 new Round 6 items; 18 of 21 Round 5 findings confirmed fixed).

---

## 1. High Findings

### `R5-H-07` [High] (Incomplete): `DOCUMENT_VALUES = 20_000` does not keep `documents.tables` within MongoDB's 16 MiB BSON limit
- **Location:** `apps/api/src/knowledge_assistant/tables/store.py:21, 102-137`; `apps/api/src/knowledge_assistant/tables/index.py:27-37`; `apps/api/src/knowledge_assistant/tables/structure.py:219`
- **Evidence:** Commit `0221959` added `DOCUMENT_VALUES = 20_000` and `value_limit(len(tables))` to cap `card["values"]` across a workbook's cards. Every other field on each card remains uncapped across sheets or columns:
  1. **`embedding` (`index.py:34`)**: Each table stores a 768-float vector (~9.6 KiB in BSON array encoding). Many small valid sheets blow past 16 MiB long before `MAX_CELLS = 250_000`.
  2. **`columns` and `samples` (`store.py:114-134`)**: `card()` stores every column metadata dict and 3 full sample rows with every non-null column value (up to 200 chars each), with no column-count cap.
  3. **`_fallback` `title` (`structure.py:219`, `store.py:111`)**: `table.title` is written to the card without truncation (`" ".join(layout.title[:2])`).
- **Reproduction:** Measured with `bson.encode({"tables": cards})` using 768-float embeddings (`google/embeddinggemma-2`):
  - **Many small tables:** 1,700 valid 2-cell sheets (only **3,400 cells**) -> `17,514,078 bytes` (**16.70 MiB** > 16 MiB); 2,000 sheets (4,000 cells) -> `19.65 MiB`.
  - **Wide tables:** 3 sheets x 6,000 cols x 4 rows (**72,000 cells**) -> `19,725,933 bytes` (**18.81 MiB** > 16 MiB); 20 sheets x 1,000 cols x 4 rows (**80,000 cells**) -> `22,006,168 bytes` (**20.99 MiB** > 16 MiB).
  - **Unbounded fallback title:** 1 sheet with 2 long title cells -> `18,000,393 bytes` (**17.17 MiB** > 16 MiB).
- **Fix:** Bound `title` (e.g., `[:CARD_CHARS]`), cap `samples` width / total sample chars and card count (or move cards to their own collection keyed by `document_id`), and enforce a serialized BSON byte budget on `cards` (trimming `values`/`samples` or failing cleanly before `documents.update_one`) so a valid workbook cannot fail indexing with `DocumentTooLarge`.

### `R6-H-01` [High] (`0221959`): `compare._year_rows()` falsely promotes real data rows into stacked headers under colliding or empty headers
- **Location:** `apps/api/src/knowledge_assistant/tables/compare.py:19, 34-49`
- **Evidence:** When value column headers collide or are empty (`not (all(headers) and len(set(headers)) == len(headers))`), `_year_rows()` promotes every leading data row where every value cell satisfies `is_number(c) and _year(c.value)` (`1800..2200`). It does not check whether `laid.labels` already hold entity names on that row, whether cells carry non-year formatting (currency, thousands separators, decimals/percent formats), or limit promotion depth (looping through `sorted(laid.rows)[:-1]`, so up to `N - 1` real data rows can be absorbed into headers).
- **Reproduction:**
  - Colliding headers `['School', 'Revenue', 'Revenue']` with rows `['North High', 1850, 1900]`, `['South High', 2050, 2100]`, `['East High', 900, 950]` -> `_year_rows(laid)` returns `[2, 3]`. Both `North High` and `South High` disappear from data rows and become headers `Revenue / 1850 / 2050` and `Revenue / 1900 / 2100`; edits to `North High` or `South High` are reported as column header churn instead of row changes.
  - Formatted currency `['North', '$2,000', '$2,100']` (numeric values `2000`, `2100` with `$#,##0`) under `['Region', 'Sales', 'Sales']` -> `_year_rows(laid)` returns `[2]`, turning a data row into `Sales / $2,000` and `Sales / $2,100`.
  - All-numeric table with col A code `1900` and cols B–C years `[2018, 2019]` under empty headers -> promotes `1900` into col A's header.
- **Fix:** Require a promoted year row to look like a header rather than a populated data row: reject rows whose label columns hold entity names (or require empty label cells / label-header text), check that value cells' displayed text matches plain 4-digit years (`re.fullmatch(r"\d{4}", cell.text.strip())`, excluding `$2,000` and `1,850`), and cap promotion depth (e.g., at most 1 year row unless distinct monotonic/grouped years appear).

### `R6-H-02` [High] (`0221959`): `Workspace.tables()` flat CTE subtraction drops real base-table citations or cites the wrong table
- **Location:** `apps/api/src/knowledge_assistant/tables/sandbox.py:73-91`
- **Evidence:** `Workspace.tables()` walks DuckDB's `json_serialize_sql` parse tree collecting every `BASE_TABLE` `table_name` into `names` and every `cte_map` key anywhere in the tree into one flat `defined` set, then returns `names - defined`. It ignores lexical CTE scope, declaration order, and `schema_name`/`catalog_name`, so any CTE sharing an alias name (`a1`) hides real base-table reads of `a1` anywhere in the query.
- **Reproduction:** Running against a `Workspace` with tables `a1` (5 rows) and `a2` (3 rows):
  - `WITH a1 AS (SELECT * FROM a1) SELECT * FROM a1` -> returns 5 rows from `a1`, **`tables=[]`** (citation dropped).
  - `WITH a1 AS (SELECT 1 AS x) SELECT * FROM main.a1` -> returns 5 rows from `a1`, **`tables=[]`** (schema-qualified base table dropped).
  - `WITH a1 AS (SELECT * FROM a2) SELECT * FROM main.a1` -> returns 5 rows from `a1`, **`tables=['a2']`** (cites wrong table, omits `a1`).
  - `WITH c1 AS (SELECT * FROM a1), a1 AS (SELECT * FROM a2) SELECT * FROM c1` -> returns 5 rows from `a1`, **`tables=['a2']`** (later CTE shadows earlier base-table reference).
  - `SELECT * FROM a1 UNION ALL (WITH a1 AS (SELECT * FROM a2) SELECT * FROM a1)` -> returns 10 rows, **`tables=['a2']`** (`a1` dropped).
  - `SELECT * FROM a1 WHERE k IN (WITH a1 AS (SELECT * FROM a2) SELECT k FROM a1)` -> returns 5 rows, **`tables=['a2']`** (`a1` dropped).
  - `WITH x AS (WITH a1 AS (SELECT * FROM a2) SELECT * FROM a1) SELECT * FROM a1 JOIN x USING (k)` -> returns 5 rows, **`tables=['a2']`** (`a1` dropped).
- **Fix:** Either walk the `json_serialize_sql` tree recursively with a lexical `defined` scope stack (adding each CTE in declaration order after visiting its own body unless `RECURSIVE`, scoping `cte_map` to its owning query node, and never subtracting a `BASE_TABLE` that specifies `schema_name` or `catalog_name`), or read resolved table scans from `EXPLAIN (FORMAT JSON)` on the real in-memory connection.

---

## 2. Medium Findings

### `R6-M-01` [Medium] (Real corpus workbook): `Table 5.4` drops its top merged header `D7:AE7` (`"Persistent absentees (2)"`)
- **Location:** `apps/api/src/knowledge_assistant/tables/layout.py:131-139, 210-214`
- **Evidence:** `layout()` computes `header_rows = _header_rows(texted, first, range(first_value, last_value + 1))` (line 210) BEFORE expanding merged cell origins with `_merged_origin()` (line 214). When a merged header spanning the value columns starts one column to the left of `first_value`, its text cell sits outside `range(first_value, last_value + 1)` and is absent from `texted` over the value columns, so `_header_rows()` stops one row below it.
- **Reproduction:** Running `layout(sheet)` on all 18 sheets of `evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx`:
  - `Table 5.2` (merged `E7:AE7`, `first_value=E`): `header_rows=[7, 8, 9, 10]` (keeps row 7).
  - **`Table 5.4`** (merged `D7:AE7` = `"Persistent absentees (2)"`, `first_value=E`): **`header_rows=[8, 9, 10]`** — row 7 is missed, moving `"Persistent absentees (2)"` into `title` and omitting it from every value column's header path.
- **Fix:** Include merged spans covering `range(first_value, last_value + 1)` (whose origin cell is in `texted`) when computing `_header_rows()`, or compute merged origins for rows above `first` before calling `_header_rows()`.

### `R6-M-02` [Medium] (`0221959`): `Workspace.close()` has a pre-`execute` lock race, leaks `InterruptException` in `tables()`, and `anyio.CancelScope` does not shield double `asyncio` cancellation
- **Location:** `apps/api/src/knowledge_assistant/tables/sandbox.py:75, 95-115, 127-131`; `apps/api/src/knowledge_assistant/tables/agent.py:232-233`
- **Evidence:**
  1. `close()` calls `self._interrupt()` outside `self.lock` and then waits for `self.lock`. If `close()` runs while `run()` already holds `self.lock` inside `extract_statements()` or `tables()` (before `self.connection.execute(sql)` starts), `_interrupt()` either interrupts `SELECT json_serialize_sql(?)` outside `try/except duckdb.InterruptException` (leaking raw `duckdb.InterruptException`) or fires between `tables()` and `execute(sql)` where DuckDB clears the interrupt flag and runs `sql` for the full 5-second timeout while `close()` blocks waiting on `self.lock`.
  2. `agent.py:232-233` wraps `await asyncio.to_thread(workspace.close)` in `with anyio.CancelScope(shield=True):`. Under standard `asyncio` (FastAPI/uvicorn's loop), `anyio.CancelScope` only shields `anyio` cancel scopes, not a second `asyncio.Task.cancel()` arriving during teardown, leaving `workspace.close()` uncompleted.
- **Reproduction:**
  - Pausing inside `ws.tables()` while another thread called `ws.close()` caused `execute(sql)` to run the full 5 s timeout (`run: 5.320s`, `close: 5.332s`).
  - Sending a second `task.cancel()` while `agent.py:232` was awaiting `asyncio.to_thread(workspace.close)` inside `with anyio.CancelScope(shield=True)` cancelled the await with `closed=False`.
- **Fix:** Track a `self._closed = False` flag (set atomically before `self._interrupt()`), check `self._closed` under `self.lock` immediately before `execute(sql)` (and wrap `tables()` in `except duckdb.InterruptException`), and run `workspace.close` via a cancellation-safe `asyncio` cleanup helper (e.g., `asyncio.shield` loop / background task or awaiting inside a `while True: try: await asyncio.shield(t); break; except CancelledError: cancelled = True` guard).

### `R6-M-03` [Medium] (`0221959`): `compare._year_rows()` misses merged/partial year header rows and creates v1/v2 diff asymmetry
- **Location:** `apps/api/src/knowledge_assistant/tables/compare.py:34-45`; `apps/api/src/knowledge_assistant/tables/layout.py:180-184, 294-298`
- **Evidence:**
  1. `_year_rows()` requires `all(c and is_number(c) and _year(c.value) for c in cells)` across every value column. Because `layout._rows()` (`layout.py:180-183`) expands merged cells only for `label_columns` and not `value_columns`, a merged year row (`B2:C2 = 2018`, `D2:E2 = 2019` over `['Rev', 'Cost', 'Rev', 'Cost']`) leaves `C2` and `E2` as `None`, causing `_year_rows()` to return `[]` even though `promoted()` (`layout.py:294-298`) explicitly supports right-filling upper promoted header rows. The same miss happens when one summary value column is blank or when a numeric ID column A is classified as a value column (`[101, 2018, 2019]`).
  2. When v1 has colliding headers (`['Region', 'Revenue', 'Revenue']` + row 2 `[None, 2018, 2019]`) and v2 renames headers to be distinct (`['Region', 'FY18 Revenue', 'FY19 Revenue']` + same row 2), v1 promotes row 2 while v2 does not, emitting a phantom `added: S1 · row 2` plus full column churn.
- **Reproduction:**
  - Merged year row `B2:C2=2018, D2:E2=2019` over `['Rev', 'Cost', 'Rev', 'Cost']`: `_year_rows(laid) == []`.
  - Partial year row `[None, 2018, 2019, None]` under `['Region', 'Sales', 'Sales', 'Sales']`: `_year_rows(laid) == []`.
  - v1 colliding -> v2 distinct headers with identical year row `[None, 2018, 2019]`: v1 `_year_rows=[2]`, v2 `_year_rows=[]`, emitting spurious `added: S1 · row 2`.
- **Fix:** Allow merged/left-filled spans across value columns (and optional trailing blank summary columns) when checking year rows, and check year-row consistency across both versions (or recognize year subheaders independently of whether the upper row collides when labels are empty).

### `R6-M-04` [Medium] (`0221959`): Table-reasoning retry route still misses row-label lookups in mixed spaces and over-triggers on prose retries
- **Location:** `apps/api/src/knowledge_assistant/chat/graph.py:276-284`; `apps/api/src/knowledge_assistant/tables/layout.py:266-277`; `apps/api/src/knowledge_assistant/documents/spreadsheets.py:491, 512`
- **Evidence:** `graph.py:278-281` runs `table_reasoning` on retry when `retrieval_attempts > 1 and any(source.get("worksheet") for source in state["sources"])`.
  1. **Misses when it should run:** Because `layout.context(laid)` stores only title, headers, and notes — zero row labels (verified on real corpus `Table 9`: `'Darlington'`, `'North East'`, `'Barking'`, and `'Hartlepool'` are all absent from `context()`) — a non-numeric row-label question (e.g., `"Which region is Darlington in?"`) where `table_data` scores `< 0.30` cannot retrieve `Table 9`'s context passage in Neo4j if PDFs fill the top-12 sources on attempts 1 and 2 (or if summary prose in PDFs scores `>= 0.70` sufficiency in `review_evidence`, skipping retry altogether). Meanwhile, `Table 9`'s MongoDB card already holds `"darlington"` in `card["values"]`.
  2. **Runs when it shouldn't:** `source.get("worksheet")` is set on all spreadsheet chunks (`spreadsheets.py:491, 512`), including non-table text sheets like `Index` (`layout=None`). A prose policy question whose attempt 2 pulls a single `Index` or loosely related spreadsheet passage triggers `enrich()` (MongoDB fetch, S3 `.tables` download, DuckDB workspace init, and an LLM tool turn), and can prepend irrelevant SQL sources or surface `table_error` (including the 100-spreadsheet limit or `"No spreadsheet query succeeded."`) on a prose question.
- **Reproduction:**
  - Verified on `Pupil absence tables - England 2018-2019.xlsx`: `Table 9`'s `context()` returns `False` for `'darlington'`, `'north east'`, `'barking'`, `'hartlepool'`, while `card["values"]` holds all 316 LA codes/names/regions.
  - Verified on `Index`: `_chunk()` sets `worksheet="Index"`, so `any(source.get("worksheet") ...)` is `True` even when no queried data table was retrieved.
- **Fix:** On retry (`retrieval_attempts > 1`), check whether any retrieved chunk is a queried table context chunk (or whether any in-scope table card's `mentions()`/`names()` matches the question via a lightweight MongoDB projection without downloading `.tables`), rather than gating solely on `source.get("worksheet")`.

### `R6-M-05` [Medium] (`0221959`): `layout.context()` truncation off-by-one, `Columns:` drop, mid-note split, and `MAX_EVIDENCE_CHARS` bypass
- **Location:** `apps/api/src/knowledge_assistant/tables/layout.py:266-277`; `apps/api/src/knowledge_assistant/documents/spreadsheets.py:456-459`
- **Evidence:**
  1. `layout.py:277` returns `text[:CONTEXT_CHARS].rsplit("\n", 1)[0]` whenever `len(text) > CONTEXT_CHARS` (6,000). When character index 6,000 is itself `"\n"` (a line fits in exactly 6,000 chars), `text[:6000]` omits the newline and `rsplit("\n", 1)[0]` drops the entire fitting line.
  2. If the `Columns: ...` line pushes total length past 6,000 chars, `rsplit("\n", 1)[0]` drops the entire `Columns:` line AND every note.
  3. If a note cell contains an embedded newline (`"\n"`), `rsplit("\n", 1)[0]` cuts inside that note rather than at a note boundary.
  4. On `Pupil absence tables - England 2018-2019.xlsx`, all 17 table sheets fit under 6,000 chars (max 4,975 on `Table 5.2`), so the corpus is currently unaffected, but synthetic wide/annotated sheets hit all three issues.
  5. `spreadsheets.chunks()` (`spreadsheets.py:456-459`) executes `continue` right after appending `_context_chunk()`, bypassing the `if total > MAX_EVIDENCE_CHARS:` check at lines 470 and 478 for workbooks where all sheets use `contexts`.
- **Reproduction:**
  - Exact 6,000-char boundary (`raw[6000] == '\n'`): `context()` drops `Note 1` (`len=41`, `kept_note1=False`).
  - 150 columns x 50-char headers + notes: `context()` returns `len=30` (`has_columns=False`, `has_notes=False`).
  - Multi-line note (`"Line1\nLine2"`): `context()` truncates to `"Note: Line1"`.
  - Workbook of 40 queried sheets x 6,000-char context (`total = 240,000 > MAX_EVIDENCE_CHARS`): `chunks()` does not raise.
- **Fix:** Assemble `context()` line-by-line within `CONTEXT_CHARS` (always keeping title + a bounded `Columns:` summary before appending whole notes, normalizing internal newlines inside each note, or using `text[:CONTEXT_CHARS + 1].rsplit("\n", 1)[0]` when slicing), and enforce `if total > MAX_EVIDENCE_CHARS:` on the `contexts` branch of `spreadsheets.chunks()`.

### `R6-M-06` [Medium] (`0221959`): Version diff closing-item sort inversion and global `MAX_CHANGES` miscount
- **Location:** `apps/api/src/knowledge_assistant/tables/compare.py:139-162`; `apps/api/src/knowledge_assistant/indexing/changes.py:146`
- **Evidence:**
  1. **Sort inversion:** `compare.changes()` iterates `after.items()` first and appends removed sheets from `before.items()` at the end with their old `found.page`. `_capped()` (`compare.py:143`) stamps `page = items[limit]["page"]` on the closing item `"N more table changes"`. When `items[100]` is a removed sheet from page 1, the closing item gets `page=1`, and `changes.py:146` (`sorted([*passages, *tables], key=lambda item: item["page"])`) moves `"1 more table changes"` to **index 0** ahead of all 100 changes on pages 2..6. Similarly, even without removed sheets, when `tables` hits `MAX_CHANGES` on page 5 while `passages` has changes on pages 6..18, `"N more table changes"` sorts into the middle of the combined diff at page 5.
  2. **Global cap miscount:** Per-sheet closing sentinels (`"{worksheet} · N more changes"`) are added into `items` before the global `_capped(items, "", MAX_CHANGES, "table changes")`. Each per-sheet sentinel consumes one of the 100 global slots, and `rest = len(items) - limit` counts truncated per-sheet items plus dropped per-sheet sentinels instead of actual omitted changes.
- **Reproduction:**
  - 5 sheets x 20 changes on pages 2..6 (= 100 items) + 1 removed sheet on page 1 -> `compare.changes()[-1]` is `{'kind': 'changed', 'summary': '1 more table changes', 'page': 1}`; after `changes.py:146`, it becomes `items[0]`.
  - 6 sheets x 30 changes (180 real changes): Sheets 1..4 emit `4 * 21 = 84` items (consuming 4 slots on sentinels), Sheet 5 emits 16 changes (losing its sentinel), and the closing item says `'26 more table changes'` when `180 - 96 shown - 40 accounted in S1..S4 sentinels = 44` real changes remain.
- **Fix:** Sort per-sheet items and removed sheets by `page` before capping, track omitted real change counts explicitly (without letting per-sheet sentinels consume the global display budget or distort the remainder), and place any global table-changes closing summary at the end of the table/combined diff (or after `changes.py:146` sorting).

### `R6-M-07` [Medium] (`0221959`): `layout()` convergence loop rebuilds full-grid sets on every iteration (15.2 s on a 201k-cell cascading sheet)
- **Location:** `apps/api/src/knowledge_assistant/tables/layout.py:70, 83, 200-208`
- **Evidence:** The convergence loop terminates monotonically (`len(value_columns)` strictly shrinks each iteration, so it cannot oscillate or infinite-loop). However, `_data_rows()` recomputes `populated = {row for row, _ in grid}` (`line 70`) and `_value_columns()` recomputes `texted - numeric` (`line 83`) from the entire workbook grid on every iteration instead of once before the loop.
- **Reproduction:** Measured at `0221959`:
  - `25,000 x 10` normal sheet: `1.570 s`; `1,000 x 250`: `2.644 s`; `500 x 500` sparse: `2.675 s`.
  - Cascading `201,280`-cell sheet (80 column drops / 81 iterations, shifting `first` from row 10 to row 1000): **`15.180 s`**.
- **Fix:** Precompute `populated = {row for row, _ in grid}`, `words_only = texted - numeric`, and per-column row indices once before the `while True:` loop so each iteration only inspects remaining candidate columns.

---

## 3. Low Findings

### `R5-L-01` [Low] (Incomplete): `scripts/check_comments.py` lexical scanner breaks on TSX, nested templates, CSS `/` and config coverage
- **Location:** `scripts/check_comments.py:24-41, 81-87, 92-123, 132-168, 188-189, 203-206`
- **Evidence & Reproductions** (all verified inline against `check_comments.py`; no current tracked `.tsx` file is actively hiding a bad comment today, but the scanner mis-parses common valid syntax):
  1. **JSX apostrophes/quotes/backticks (`lines 115-123, 147-149`)**: `_skip_string` treats bare `'`, `"`, `` ` `` in JSX text as string literals. `script_items("<p>Don't panic</p> {/* One. Two; */}")` -> `[]`; `script_items("<p>It's ready</p> // One. Two;")` -> `[]`; `script_items('<p>Press ` key</p>\n{/* One. Two; */}')` -> `[]` (blinds rest of file).
  2. **JSX self-closing tag after `{...}` (`lines 95, 150-152`)**: `_regex_allowed()` allows `/` after `}`, so `script_items('<Foo a={1} /> {/* One. Two; */}')` -> `[]` (reads `/> ... /` as regex).
  3. **Nested `${...}` template literals (`lines 115-123`)**: `_skip_string` ignores `${...}`, missing comments inside `${...}` (`script_items('const s = `a ${x /* one. two; */} b`;')` -> `[]`), false-positiving on nested templates (``script_items('const s = `a ${`nested // ok`} c`;')`` -> flagged `['a semicolon']`), and blinding subsequent lines when a nested template contains `//` (``const s = `a ${\n  `http://example.com`\n} b`;\n// One. Two;\n`` -> misses `One. Two;`).
  4. **Regex vs division & CSS `/` (`lines 92-112, 150-152`)**: Postfix `a++ / b; /* One. Two; */`, `myreturn / b; /* One. Two; */` (missing word boundary on `endswith("return")`), and CSS `width: calc(100% / 2); /* One. Two; */` (`line_comments=False` still runs `_regex_allowed` where `%` enables regex) all return `[]`. Conversely, `case /http:\/\/\/: // One. Two;` and `if (ok) /`/g.test(x);\n// One. Two;\n` mis-parse regexes after keywords/`)`.
  5. **Block comment directives (`lines 132-138`)**: `/* eslint-disable\n * no-console\n */` is flagged (`more than one line`) because `DIRECTIVES` is only checked for `//`.
  6. **Config, SQL & Python edge cases**: `.conf` is omitted (`infra/nginx/nginx.conf` unchecked); `hash_items` ignores inline `#`/`--` comments and SQL `/* ... */` blocks and false-positives on `#`/`--` lines inside YAML block scalars, shell heredocs, and SQL multi-line strings; `DIRECTIVES` bare-prefix matching skips prose like `# pragmatic choice. Two;`, `# dependencies fail. Two;`, and `# ! Warning. Two;`; PEP 723 indexing (`lines 81-86`) swallows comments between an unclosed `# /// script` and a later `# ///` separated by code.
- **Fix:** Disable `_regex_allowed` when `line_comments=False` (CSS), check `DIRECTIVES` on `/* */`, tighten `DIRECTIVES` boundaries (`re.match`), track `${...}` brace depth inside template literals (or use a real JS/TS/JSX tokenizer/parser), add `.conf` to `HASHES` (or adjust `AGENTS.md:39`), and require PEP 723 `# /// script` blocks to be contiguous comment lines.

### `R5-L-05` [Low] (Incomplete): Residual documentation and contract drift
- **Location:** `docs/technical-documentation/sections/05-chat.html:42` (and built `docs/technical-documentation/main.html`); `AGENTS.md:39`; `postman/knowledge-assistant.postman_collection.json:5181`
- **Evidence:**
  1. `docs/technical-documentation/sections/05-chat.html:42` still states `table_reasoning()` runs when `table_data` — *"whether the answer needs figures held in spreadsheet tables"* — has probability `>= 0.30`, omitting both non-numeric row/name/category lookups (`chat/analysis.py:156-158`) and the retry route (`chat/graph.py:278-281`), which `docs/architecture.md:85` already documents.
  2. `AGENTS.md:39` states `check_comments.py` checks *"every tracked code, script, SQL and configuration file"*, whereas `scripts/check_comments.py:40-41, 203-206` excludes `.conf` (`infra/nginx/nginx.conf`), inline config/SQL comments, and SQL block comments.
  3. `postman/knowledge-assistant.postman_collection.json:5181` (`POST /documents`) still says it *"stores the PDF used for transcription and viewing"* without mentioning `.source` for CSV/XLS/XLSX (and saved examples at lines 5205/5253/5301/5349 say `max 20 MB` vs `max 20 MiB` at line 5172).
- **Fix:** Update `05-chat.html:42` and rebuild `main.html`, align `AGENTS.md:39` with `check_comments.py`, and mention `.source` in `POST /documents` in the Postman collection.

### `R6-L-01` [Low]: Minor `layout.py` and `spreadsheets.py` resilience edge cases
- **Location:** `apps/api/src/knowledge_assistant/documents/spreadsheets.py:48, 73, 220-221`; `apps/api/src/knowledge_assistant/tables/layout.py:131-139, 214-218, 260, 302, 313`
- **Evidence:**
  - `spreadsheets.display(Decimal("sNaN"), "0.00")` raises `decimal.InvalidOperation` at line 73 (line 48 only guards `float`, and line 73 evaluates `Decimal(str(value))` outside the `try` block at line 74).
  - `_metadata_element()` (`spreadsheets.py:220-221`) accepts duplicate or malformed `<mergeCell ref=...>` entries without validation/cap, letting malformed refs fail later in `layout()`.
  - `_header_rows()` (`layout.py:131-139`) has no vertical gap limit, so a distant row-1 title above a headerless table at row 5002 becomes `header_rows=[1], first_row=2, title=[]`.
  - A sparse first data row (e.g., 1/5 value columns populated) falls below `DATA_ROW_SHARE` and gets absorbed into `header_rows`.
  - `promoted()` (`layout.py:302, 313`) silently drops any heading row strictly between promoted rows (`rows=[5, 7]`, heading at row 6).
  - When `header_rows == []`, `origin` starts at `top = first` (`layout.py:214`), so `_label_header(..., [top - 1], ...)` (`line 218`) misses merged label headers on row `top - 1`.
  - `reads_as_text()` (`layout.py:260`) uses `len(found.rows) // 2`, allowing `2/5` (40%) instead of true `>= 50%` (`len(texts) * 2 >= len(found.rows)`).
- **Fix:** Guard `Decimal` non-finite values in `display()`, validate/deduplicate `<mergeCell>` refs in `read()`, bound `_header_rows()` proximity to `first`, expand `origin` to include `top - 1` when `not header_rows`, fold headings up to `max(rows)` in `promoted()`, and use `len(texts) * 2 >= len(found.rows)` in `reads_as_text()`.

### `R6-L-02` [Low]: Minor embedding, prompt wording, evaluation case, and phrase-matching nits
- **Location:** `apps/api/src/knowledge_assistant/clients/embedding.py:77`; `tables/structure.py:41, 89-92`; `tables/store.py:80-82`; `chat/analysis.py:170`; `evaluation/decision_cases.json:33-45, 76-104`
- **Evidence:**
  - `clients/embedding.py:77` still uses `if kind == "document" or titles:` (truthiness) instead of `or titles is not None:`, so `embed("query", ["a"], titles=[])` skips `_vectors()` and hits the query cache silently instead of raising `EmbedRequest.titles_match_inputs` (no current caller passes `titles` for queries).
  - `STRUCTURE_SYSTEM` (`tables/structure.py:41`) says `"the first rows of the listing"`, while `_listing()` interleaves `layout.headings` before `layout.rows` and `_promoted()` (`line 156`) checks data rows only (`sorted(layout.rows)[:len(rows)]`).
  - `QUESTIONS["table_data"]` (`chat/analysis.py:170`) refers to `"the selected view"`, whereas `decision_context` (`line 368`) and `continues_visualization` (`line 142`) name the field `selected_visual`.
  - `evaluation/decision_cases.json`: `financial-followup` (`lines 76-104`) leaves `visualization_context.visualization.view` as `{}` (requiring Jev to infer view contents from `history`), and `school-table-lookup` (`lines 33-45`) explicitly says `"Table 9"` (no non-`"Table"` row-lookup case).
  - `store.phrase()` (`store.py:80-82`) turns symbol tokens like `"C++"` into `"c"` (dropped by `VALUE_CHARS`), keeps underscores attached (`"foo_bar"` does not match `"foo bar"`), and keeps multi-word summary phrases like `"all pupils"`/`"overall absence"` in `values`; `structure.slug()` (`lines 89-92`) slices `[:50]` after `.strip("_")`, allowing a trailing underscore at char 50.
- **Fix:** Use `titles is not None` in `embedding.py:77`, align the two prompt phrases, populate `view` in `financial-followup` and add one non-`"Table"` row-lookup case, and `.strip("_")` after `[:50]` in `slug()`.

### `R6-L-03` [Low]: Minor web query-param, viewer selector, and admin-limit race nits
- **Location:** `apps/web/src/features/chat/new-chat.tsx:56`; `apps/web/src/features/chat/visualization-viewer.tsx:65`; `apps/api/src/knowledge_assistant/users/router.py:200-208, 219-231`
- **Evidence:**
  - `new-chat.tsx:56` (`[searchParams.get("space") ?? DEFAULT_SPACE_ID]`, pre-existing on `main`, adjacent to `R5-L-03`'s `?document=` fix): navigating to `/chat?space=` sets `spaces` to `[""]` because `"" ?? DEFAULT_SPACE_ID` evaluates to `""`; clicking a space chip then sends `["", "default"]` -> HTTP 422.
  - `visualization-viewer.tsx:65`: the version selector only renders when `family.length > 1`. If `family` has 1 item and `initialId` is `unlisted` (pruned/older version), `family.length > 1` is false so the selector is hidden and the user cannot switch from the unlisted version to the sole listed version.
  - `users/router.py:200-208, 219-231`: `update_user` checks `changes.get("role", user["role"]) == "admin"` before `_disable_or_demote()` acquires `users:admin-roles` and re-reads `user`; a concurrent promotion plus `{"is_active": false, "daily_cost_limit_usd": 5.0}` can store a non-null `daily_cost_limit_usd` on an admin (harmless at runtime because `daily_limit()` still returns `None` for admins).
- **Fix:** Use `searchParams.get("space") || DEFAULT_SPACE_ID` in `new-chat.tsx:56`, render the version selector when `family.length > 1 || unlisted` in `visualization-viewer.tsx:65`, and re-check `user["role"] == "admin"` after acquiring `users:admin-roles` in `users/router.py`.

---

## 4. Confirmed Fixed (Round 5 -> Round 6)

18 of 21 Round 5 findings are confirmed fixed at `0221959` (3 carried forward as Incomplete above: `R5-H-07`, `R5-L-01`, `R5-L-05`):

| Round 5 ID | Verification at `0221959` |
|---|---|
| `R5-H-01` | Confirmed fixed — `Workspace.tables()` uses `json_serialize_sql`, so `JOIN ... USING`, `NATURAL JOIN`, `COLUMNS(...)`, `PIVOT`/`UNPIVOT`, and `ASOF JOIN` succeed without `Binder Error`. (New CTE-scope bug in the AST walker tracked as `R6-H-02`.) |
| `R5-H-02` | Confirmed fixed — `self.lock` serializes `close()` against active `execute(sql)`, avoiding `ResourceInUseException` and propagating `CancelledError`; `_interrupt()` suppresses `ConnectionException`. (Residual pre-`execute` lock race and `anyio` double-cancel tracked as `R6-M-02`.) |
| `R5-H-03` | Confirmed fixed — `QUESTIONS["table_data"]` includes row/name/category lookups, `Analysis.table_data` defaults to `true` when unsure, and `chat/graph.py:278-281` runs `table_reasoning()` on retry when a spreadsheet passage was retrieved. (Residual row-less context blind spot and prose over-trigger tracked as `R6-M-04`.) |
| `R5-H-04` | Confirmed fixed — `layout.context()` builds passages from `Layout`; on `Pupil absence tables - England 2018-2019.xlsx`, `Table 3.1` and `Table 3.2` keep all footnotes and exclude stray footer zeros, and `Table 5.1`/`5.2`/`5.3`/`5.5`/`6` keep full headers. (Newly exposed `Table 5.4` merged header `D7:AE7` tracked as `R6-M-01`; `context()` truncation edge cases tracked as `R6-M-05`.) |
| `R5-H-05` | Confirmed fixed — `_headers()` numbers colliding value headers and `_year_rows()` promotes numeric year rows so earlier-column edits are no longer overwritten. (New `_year_rows()` false-positive and merged/partial issues tracked as `R6-H-01` and `R6-M-03`.) |
| `R5-H-06` | Confirmed fixed — queried tables' `context()` passages omit data rows (no row 1..8 double-reporting), 40-char `reads_as_text()` flips produce `[]` instead of phantom added/removed sheets, and `compare.changes()` iterates deterministically in document order with `MAX_SHEET_CHANGES = 20`. (New closing-item sort inversion and global cap miscount tracked as `R6-M-06`.) |
| `R5-M-01` | Confirmed fixed — `_pairs()` pairs equal duplicate-label rows first and numbers repeated/empty keys `(row N)` cleanly; blank vs missing cells produce 0 diff; `original_available` is checked on both versions; `write_changes()` catches table-diff failures and keeps passage changes. |
| `R5-M-02` | Confirmed fixed — `mentions()` matches whole-word phrases without a 6-word cap (~13 ms for 50x1,000 values), `phrase()` strips 1–2 digit footnotes while preserving years, `SUMMARY_WORDS` filters single-word summary labels, and `reads_as_text()` requires `max(2, len(rows) // 2)` filled rows. |
| `R5-M-03` | Confirmed fixed — `CSV_NUMBER` strips whitespace and caps at 15/15 digits, `is_number()` handles `OverflowError`/`NaN`/`sNaN` safely, and `_merged_origin()` scopes to table rows/columns (`XFD10000` + `A1:XFD1048576` runs in 0.7 ms). |
| `R5-M-04` | Confirmed fixed — `promoted()` right-fills upper promoted rows and folds pre-promoted headings; `records()` clears inner carried labels on outer headings and strips `row_group` and carried labels from `total` rows. |
| `R5-M-05` | Confirmed fixed — `store.py:_create()` batches multi-row `INSERT` up to `INSERT_VALUES = 5000` (`size = max(1, ...)` handles >5,000 SQL cols), and `card()` / `_listing()` are offloaded via `asyncio.to_thread`. |
| `R5-M-06` | Confirmed fixed — `visualization-viewer.tsx:40, 82-84` gates `detail.error` and `detail.data` by `here && !!family?.length`, and `chatroom-view.tsx:353` keys `<VisualizationViewer key={requestedView} ...>` on `requestedView`. |
| `R5-M-07` | Confirmed fixed — `visualization-viewer.tsx:57, 69` derives `unlisted` from `initialId` so `"An earlier version"` remains selectable after switching versions. |
| `R5-M-08` | Confirmed fixed — `evaluation/decision_cases.json` aligns with broadened `table_data` and `Analysis.table_data` includes `"When unsure, answer true."`. |
| `R5-L-02` | Confirmed fixed — all 8 invariants/quirks (`runtime.py:111`, `stream.py:243`, `service.py:274`, `engine.py:173,176`, `resolve.py:1`, `api.ts:75,78`, `auth.tsx:25`, `configure_postgres.py:91`) are accurately restored in one sentence each. |
| `R5-L-03` | Confirmed fixed — `user-dialogs.tsx` shares `blocked` across button `disabled` and `onSubmit`, `word.ts:17` verified exact across all widths 1..8000 (0 rounding diffs / 0 empty slices), `new-chat.tsx:36-46` ignores empty `?document=`, and `graphQuery()` is shared across all 3 callers. |
| `R5-L-04` | Confirmed fixed — `AGENT_SYSTEM`, `DescribeTable`, `STRUCTURE_SYSTEM`, and Mem0 `json.dumps(text)` (verified against installed `mem0ai==2.2.1` `parse_messages` and `generate_additive_extraction_prompt`) match runtime behavior. |
| `R5-L-06` | Confirmed fixed — `sandbox.py:60-61` escapes `'` in `ATTACH`, `agent.py:145-146, 183, 188` marks unknown `DescribeTable` aliases `broke=True` and guards `call["id"] or ""`, `structure.py:89-92` handles empty/digit slugs, `sandbox.ts:63` cleans up `<script>` on error, and `embedding.py:30` uses `titles is None`. |
