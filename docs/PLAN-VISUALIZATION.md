# Plan: grounded native figures and capabilities

Chat figures are drawn from evidence the answer already holds:
- The answer model chooses what to show by pointing at a numbered source.
- The API binds the numbers, the workbook's displayed text and the citations, and saves the figure before showing its content.
- The browser draws the figure natively in the transcript, in plain SVG and CSS with the app's theme tokens.
- Generated interfaces in the sandbox remain the tool for explanations whose structure is the answer, such as a branching procedure.

The presentation, capability and testing patterns come from [CopilotKit/OpenBot][head] at `c7d0380`, and slice 5's from its main branch at `3a802e3`. The workbook and Word evidence that figures depend on is fixed first, in this plan (section 10). The rest of document ingestion, edition history and the "what changed" recipe are planned in [PLAN-INGESTION.md](PLAN-INGESTION.md).

## 1. Patterns from OpenBot

| OpenBot pattern | In this plan |
|---|---|
| Fixed gallery components are frontend tools, and the model writes only their arguments ([registry][gallery], [charts][charts]). | A figure tool's arguments are references to evidence, and the server binds every number (section 3). |
| Components render in the host page with theme tokens, inside one frame that holds the title, actions and sources ([frame][frame]). | One `FigureFrame` for figures and sandbox views (section 6). |
| Markdown by default and a component when asked for or clearly better. The prose never repeats a card or names a tool ([bot-prompt.ts][prompt]). | The answer rules (section 7). |
| The server decides which tools a run is offered, and a skill is instructions plus tool references ([skills.yaml][skills], [tool_runtime.py][runtime]). | One capability module, and recipes for tasks with their own evidence step (section 4). |
| Component definitions live with their preview fixtures, a fake model provider tests the harness, and guard tests enforce conventions ([conversation contract][contract], [app guidelines][guidelines]). | The working practices (section 9). |
| A component call with arguments the component doesn't take is answered to the bot, which can call again ([#2251][correction]). | One correction turn for a refused figure call (slice 5). |
| A native, sortable table renders rows the bot read ([table][table]). | A table kind bound to query-result cells (slice 5). |

## 2. Delivery

- **Transport.** The installed runtime's generative-UI middleware handles only `generateSandboxedUi` tool calls and passes other events through. The AG-UI client stores any `ACTIVITY_SNAPSHOT` as an activity message, and replaces its content when a snapshot with the same ID follows.
- **A placeholder at the call's position.** When the answer model starts a figure call, the API sends an `ACTIVITY_SNAPSHOT` with pending content. It carries a server-issued `messageId` and `activityType: "knowledge-figure"`, and the activity part is recorded at that point in the answer. The browser reserves the figure's height there, so text that follows the call streams below it.
- **Content after the commit.**
  - When the graph finishes, the stream materializes the call, checks the figure's sources against the room, and saves the answer with its ordered parts (`run.save()` in [stream.py](../apps/api/src/knowledge_assistant/chat/stream.py)).
  - Only then does it send a second `ACTIVITY_SNAPSHOT` with the same `messageId` and the figure's content, before the completion event.
  - A refused materialization or a failed source check ends the placeholder as a one-line status, and the prose stays.
- **One visual per answer.**
  - The first visual call to start is the answer's visual. A later call is never sent to the browser, and the API logs that it was dropped.
  - `ToolStream` in [generation.py](../apps/api/src/knowledge_assistant/chat/generation.py) accepts up to three calls today.
  - Only a sandbox call that reached the browser enters `tool_call_ids`, which the acknowledgment handler in [router.py](../apps/api/src/knowledge_assistant/chat/router.py) matches exactly against the browser's tool results.
- **Declared renderers.** The browser lists the activity types it draws in the run's forwarded properties, checked against an allowlist. The `generateSandboxedUi` client tool declares the sandbox, and the plain SSE route receives prose.
- **Design guidance.** Only the sandbox tool uses the MCP design guidance (`authoring_context()` in generation.py), so figures stay available while that server is down.
- **Pending view.** The pending answer dispatches activities by `activityType`, and renders a figure-only answer like any other. `hasVisualContent()` in [native-visualization.tsx](../apps/web/src/features/chat/native-visualization.tsx) tests sandbox fields, so it applies to sandbox views.
- **Figure-only answers.** A figure call can arrive without prose. The figure then stands with its built title, caveats and source shortcut. The prompt asks for the takeaway in prose before the call, and live evaluation counts figure-only answers.
- **Reopening.** Opening a saved figure checks its own sources against the room.

## 3. The evidence a figure is drawn from

The table agent's query results become numbered sources (`_source` in [agent.py](../apps/api/src/knowledge_assistant/tables/agent.py)). Each result's typed form lives in a run-local lookup keyed by the final source numbers, apart from the sources themselves, because `evidence()` in [generate.py](../apps/api/src/knowledge_assistant/visualizations/generate.py) copies every field of a source into the saved `visualization_sources`. The chat graph runs without a checkpointer, so the lookup ends with the run.
- **Identity:** the source's number in the answer.
- **Columns, in result order:** each with its stored column, header path and kind (label, raw value, displayed text or `_row`).
- **Rows** as returned, at most 100, with `truncated`.

**What is saved.** The figure's bounded content, and the citation fields of the sources that the figure uses or the prose cites. Retrieved sources that neither uses stay out, so withdrawing one leaves the figure available.

**The supported query shape is a direct projection from one offered table.**
- The parse tree that `Workspace.tables()` walks ([sandbox.py](../apps/api/src/knowledge_assistant/tables/sandbox.py)) maps each plain column reference to its stored column, under any alias.
  - A literal aliased to a stored column's name returns the same columns and rows, so only the parse tree tells the two apart. The literal gives no lineage.
  - Two select items under one alias are refused.
- The stored column letter (`card()` in [store.py](../apps/api/src/knowledge_assistant/tables/store.py)) and the same table's physical `_row` give each value's cell address.
- A value comes from a stored value column, labelled with the same row's `<name>_shown`. A category comes from a label column or `row_group`, read from the same row as its value.
- The materializer reads `row_kind` and `row_hidden` for each `_row` from the stored table, so a query that leaves them out still has them. Total and subtotal rows and hidden rows enter a figure only when the question asks for them, and the caveats name them.
- `row_group` holds a heading's text (`records()` in [structure.py](../apps/api/src/knowledge_assistant/tables/structure.py)), so a figure cites the value cell and shows the heading's text.
- Results from expressions, aggregates, joins, CTEs and subqueries answer in prose.

**The aggregate boundary.** A chart of an aggregate, such as total spend by department, answers in prose with its verified SQL. Slice 2's evaluation records how often a requested chart meets this boundary. A verified aggregate figure (slice 4) carries its query, population, unit and supporting range, and has no single-cell address.

**Scope of a result.** A `LIMIT` or a narrower filter returns a short result as well, so `truncated: false` leaves the population open. The figure states its row count, and its limit when the parse tree has one.

**Test oracle: Table 1.1 of the pupil absence workbook.** The value cells' number format is `0.0`, so the displayed text has no percent sign.

| Category (heading cell) | Value cell | Raw value | Displayed |
|---|---|---:|---|
| State-funded primary schools (B21) | I28 | 4.02882 | `4.0` |
| State-funded secondary schools (B32) | I39 | 5.4899 | `5.5` |
| Special schools (B43) | I50 | 10.1274 | `10.1` |

- The measure is named by the labels C27 "Percentage of sessions missed due to (2):" and D28 "Overall absence", and the period by I8 "2018/19". The label states the unit, and the figure shows the cells' own text.
- The difference at displayed precision, 6.1 percentage points, is computed in SQL by the table agent, as its prompt requires, and stated in the prose.
- Negative controls, each of which must fail:
  - the headings swapped with the numbers kept;
  - another period's column (H);
  - percent scaling applied twice;
  - another row's displayed text (I29, `2.9`);
  - the same values selected as literals under the stored columns' names.

**Company workbook fixture.** A synthetic workbook holds:
- two tables stacked on one sheet, and two named tables side by side;
- an `Rp` accounting format, and a General number;
- a hidden row, and a hidden column on a visible row;
- a subtotal row and a total row;
- a missing value and an uncached formula.

Each of its questions draws the right figure, or none.

## 4. Capabilities and recipes

**One capability module lists the answer model's tools.** Each entry holds:
- its name, a description of what it is for and what it is not for, and its argument schema;
- its delivery: a server snapshot for figures, or a client stream for the sandbox;
- `eligible(state)`, and `materialize(call, state)`, which returns an activity or a stated refusal;
- the guidance that enters the prompt while the tool is offered, the sandbox's including the MCP design reference;
- the IDs of the evaluation cases that cover it.

`ToolStream`, `authoring_context()` and `activity()` read the module. A run is offered the intersection of the browser's renderers, the eligible evidence and the request, at most three tools. The module arrives with its second entry, the bar figure. Its arguments are:
- a source number;
- the category column and the value columns;
- an ordering, which either names the series that sorts the bars or keeps the result's order.

**Text inside figures.**
- A bar figure's title is built from the measure label and period, and its caveats from the result: row count, limit and truncation.
- The takeaway lives in the prose.
- A matrix's row and column labels come from the model, and carry only numbers that appear in their verified clauses.

**Recipes.** A task with its own evidence step is a recipe. A recipe holds:
- a slug, and a title and summary for people;
- instructions, sent as labelled task data in the human message, as OpenBot's [`_as_conversation`][runtime] does;
- its evidence step and allowed tools;
- what to tell the reader when evidence is missing, as in OpenBot's [expense review][expense];
- its evaluation cases.

A choice in the Jev analysis ([analysis.py](../apps/api/src/knowledge_assistant/chat/analysis.py)) selects the recipe without an extra model call, and its routing is measured on held-out topic switches. A `/` override in the composer follows when measured routing misses call for one. The first recipe, "what changed", is in [PLAN-INGESTION.md](PLAN-INGESTION.md).

## 5. The activity and its storage

- **Content.** It is discriminated by `kind`: bar, then matrix, then line when an ordered-series case shows its value. A bar holds:
  - its title, measure label, period and caveats;
  - every category of the result, with cell references and citation numbers;
  - its series, with raw values and displayed text;
  - its presentation settings: the ordering and the categories shown.
- **Bounds.** 100 categories by 5 series, one per chart colour token, and 32 KB, and one visual per answer. The saved content is the figure's only persisted copy of its data.
- **Light listings.** The room's visualization list and a view's version list project figure content out (S4-1 and S4-2 in [STRUCTURE.md](STRUCTURE.md)).
- **Typed response.** `GET /messages/{id}/visualization` gets a response model for sandbox content, figure content and the read-only shape with activities withheld. It is checked against the fixture the browser test renders, and the Postman collection changes with it.

## 6. Web

- **One frame.** `FigureFrame` carries the title, status, Adjust, Expand and Download for figures and sandbox views. The four-frame retention cache applies to sandbox frames.
- **The bar figure.**
  - Ranked horizontal bars from a visible zero baseline, in plain SVG and CSS with theme tokens.
  - Two or more series group per category, with a legend in the series tokens.
  - A negative value extends left of the baseline, and zero draws an empty bar with its label. A missing value, an uncached formula included, is labelled as missing.
  - A table toggle shows the same values as a semantic table.
- **Dispatch** by `activityType` in [pending-message.tsx](../apps/web/src/features/chat/pending-message.tsx), [visualization.tsx](../apps/web/src/features/chat/visualization.tsx) and [visualization-viewer.tsx](../apps/web/src/features/chat/visualization-viewer.tsx).
- **Sources.**
  - The answer's citation list keeps one entry per used source, and includes the figure's sources when the prose cites none.
  - Each bar, and each row of the table view, shows its own cell address ("Table 1.1, I28").
  - A citation opens the sheet's page in the PDF preview and offers the original workbook beside it, as [citation-card.tsx](../apps/web/src/features/chat/citation-card.tsx) does.
  - Fullscreen views and exports carry the document, worksheet, cell addresses, period, measure label and caveats.
- **Export.** html-to-image captures the host element for the existing PDF, PNG and Word encoders ([download.ts](../apps/web/src/lib/generative-ui/download.ts)), and leaves out the controls.
- **Local controls.** Sorting, the categories shown and the table toggle save through the existing control state, with no model call.

## 7. Prompts and edits

- **Guidance** names kinds of answer and enters the prompt for the tools on offer.
- **Answer rules.**
  - Markdown by default, and a figure when asked for or clearly clearer.
  - The prose states the takeaway and caveats before the figure call, and leaves the figure's values to the figure.
  - Plain words, without tool names or raw errors.
- **Edits.**
  - A new ordering or a different subset of the saved categories changes the presentation settings, so a category dropped earlier comes back without new evidence.
  - A category outside the saved result, or a new period, population or document, gathers fresh evidence through the `visualization_data_change` decision.
  - Both stay in the selected view's family.
- **Review.** Each prompt change is checked against [prompt-quality.md](prompt-quality.md) and covered by a contract test.

## 8. Policy comparisons

The first case is the golden question `attendance-severe` ([golden.jsonl](../evaluation/golden.jsonl)): severe against persistent absence. Pages 7 and 8 of the attendance guidance each hold one table of duties by actor.

- **Each cell is a verified clause under its heading.**
  - The model gives, for each cell, the shortest quotation that states the point, its passage number, and the heading it sits under. For a table passage, that is the column and row headers of the cell that holds it. For prose, it is the section heading above it.
  - The server checks that the passage contains the quotation under that heading. A quotation under a different heading, or one whose heading cannot be established, leaves the cell unverified.
  - The cell displays the whole sentence or table cell that contains the quotation, with its heading. So a condition in the same sentence, and the actor it applies to, stay visible. Paraphrase belongs to the prose.
- **Unverified cells.** A cell without a verified clause reads "Not verified from the selected passages", since the selected passages are a retrieval subset. A contradiction is two verified clauses that disagree.
- **One markup rule.**
  - Quotation checks and the edition differ each strip `>` anywhere in the text (`squash` in [identity.py](../apps/api/src/knowledge_assistant/knowledge/identity.py), `sentences()` in [changes.py](../apps/api/src/knowledge_assistant/indexing/changes.py)), so `Rate > 10` and `Rate 10` compare as equal.
  - One shared rule treats a `>` at the start of a line as a blockquote marker, unless a number or `=` follows it, and keeps every other comparison operator. Quotation checks, the edition differ and the matrix all use it.
  - Tests cover a genuine blockquote, a `> 10` at the start of a line, an inline `Rate > 10`, and an edition change from `10` to `> 10`.
- **Meaning.** Containment proves where a clause came from. Entailment is tested through cases:
  - a wrong paraphrase of a correct quotation;
  - *must* in place of *should*, a dropped condition, and an exception such as "unless approved";
  - a quotation placed under another actor's heading;
  - English and Indonesian questions;
  - two documents, and missing evidence.

## 9. Working practices

1. **Definitions with fixtures.** An API test writes each figure kind's fixture from the real materializer. Playwright renders it at 390 and 1440 px in both themes, with keyboard use, reduced motion and text zoom.
2. **Contract tests at the provider boundary.** [test_prompt_contracts.py](../apps/api/tests/test_prompt_contracts.py) gains a local fake OpenAI-compatible server. It asserts tool schemas, `parallel_tool_calls`, the token limit and message roles for:
   - a fresh question and a selected-view edit;
   - a topic switch and missing evidence;
   - an unavailable design server.
3. **Prompt rules backed by cases.** Each rule has a decision, visualization or golden case that fails without it, and its reason in [prompt-quality.md](prompt-quality.md).
4. **Guard tests on the new surfaces.** Figure code uses theme tokens only, and user-facing strings name no internal tool.
5. **Typed client.** The web app's types come from FastAPI's OpenAPI schema once the responses are typed models, and Postman stays the runnable contract.
6. **Streaming Markdown experiment.** Streamdown replaces react-markdown in the answer if citations, entity links and the image rule behave as today, and streamed tables stop jumping.

## 10. Delivery

**Evidence first.** A figure presents its evidence with authority, so evidence that can be wrong while looking right is fixed before the slice that draws it. IDs are from [AUDIT.md](AUDIT.md).

- **Before slice 2, on the table path:** `R6-H-02` (CTE scope in citations), `R6-M-02` (workspace teardown), `R6-M-01` (Table 5.4's merged header), `R6-M-04` (the retry route that decides whether table SQL runs) and `R6-L-01` (layout edge cases). `R6-M-07` (layout performance) lands with the layout work below.

- **Before slice 2, in workbook reading:**
  - *Two tables on one sheet.*
    - Today a table stacked below another is read as more rows of the first, under the first table's headers.
    - Named table ranges, which the reader collects (`table_definitions()` in [spreadsheets.py](../apps/api/src/knowledge_assistant/documents/spreadsheets.py)), become one table each. An unnamed sheet splits at a blank band where the region beyond it starts with its own header row, and otherwise stays one table. Layout reads each region's own cells.
    - A region's identity, its worksheet and range, keys everything that keys by worksheet today. That means the context passages (`contexts` in [pipeline.py](../apps/api/src/knowledge_assistant/indexing/pipeline.py), `chunks()` in spreadsheets.py), the SQL tables and cards, and the edition comparison (`_tables()` in [compare.py](../apps/api/src/knowledge_assistant/tables/compare.py)).
    - Each region gets its own context passage, with its range, notes and footnotes. The sheet's text outside its tables keeps its passages.
  - *Card size.* Until the cards move to Neo4j ([PLAN-INGESTION.md](PLAN-INGESTION.md)), a byte guard on the serialized cards keeps the document record within MongoDB's limit. It trims sample values first, and states the cut.
  - *Company number formats.*
    - Multi-section, quoted-literal, `[$Rp-421]`-style locale and scaled formats render with the separators of the locale the format names. They are tested on real company format strings.
    - `Cell` records whether its format rendered, General included, and a figure declines a value whose format did not.
  - *Visibility.* `Cell.hidden` combines row and column visibility today. Records carry `row_hidden` beside `row_kind`, cards mark hidden columns, and the table agent's prompt describes both.
  - Indexed workbooks are re-indexed once these land, as an operation.

- **Before slice 3:**
  - *Word revisions.*
    - A tracked deletion renders as plain text in the preview that OCR reads, in the body, headers, footers and notes.
    - Upload refuses a .docx whose `word/document.xml`, headers, footers, footnotes or endnotes hold insertions, deletions or moves. The check bounds the package's expanded size before parsing, as the workbook reader does, and reads the parts with defusedxml.
    - A stated error asks for revisions to be accepted or rejected in Word, and the Postman collection records it.
    - Comments are absent from the preview, which a fixture keeps checking.
    - The upload guidance asks for revisions in a `.doc` file to be resolved before upload.
  - The shared markup rule (section 8).

- **With slice 1:** the viewer-selector item of `R6-L-03`.

**Slice 1: vertical slice.**
- *First:* record the baseline. Run the visualization cases and Table 1.1 through the sandbox, recording time to first figure, completion tokens, cost and live frames. Upgrade CopilotKit before the slice if its newest release clears the advisories listed in [future-work.md](future-work.md).
- *Work:* one fixed figure from a recorded result, through the real writer and route. It covers the placeholder, the committed snapshot, saving, reload, replay, the version viewer, source withdrawal and export. The typed response and the listing projections come with it.
- *Gate:*
  - A figure-only answer and a text, figure, text answer each keep their order live, on reload and on replay.
  - A forced save failure, a disconnect right after a save, a withdrawn source and two injected tool calls each end as specified. The activity's identity, order and access, and the acknowledgment count, are checked in each.
  - An unused result carrying a distinctive value is absent from the stored message and from the next edit request.
  - Withdrawing an unrelated source leaves the figure available.
  - The PDF, PNG and DOCX exports open with the right title, values and source.
  - Replay and export make no model call, and the sandbox diagram case passes through the same viewer.

**Slice 2: live workbook comparison.**
- *Work:* typed results with lineage, the capability module with two entries, eligibility, guidance, presentation edits and contract tests.
- *Gate:*
  - The oracle passes and every negative control fails.
  - The company workbook fixture draws the right figure, or none, for each of its questions.
  - These draw nothing: unknown source numbers, sources that are not query results, another room's references and model-written labels.
  - A group-by question answers in prose, and the evaluation records how often requested charts meet the aggregate boundary.
  - On the baseline cases, the figure arrives earlier and with fewer completion tokens.

**Slice 3: policy matrix.**
- *Work:* the matrix kind, the clause and heading check, and the `attendance-severe` case.
- *Gate:*
  - The right actor, modality, scope and citations, in English and Indonesian.
  - A quotation placed under another heading stays unverified, and a clause with an exception shows it.
  - Failed checks show as not verified, and branching procedures stay in the sandbox.

**Slice 4: breadth.**
- *Work:*
  - a line figure when an ordered-series case shows its value, with missing periods drawn as gaps;
  - verified aggregate figures, when slice 2's boundary records call for them;
  - recorded decisions on A2UI and the typed client.
- *Gate:* each addition passes its case, and each decision is recorded with its evidence.

**Slice 5: corrections, tables and comparisons.** The same answer drawn more often, and fewer numbers or clauses retyped by the model.
- *Work:*
  - **One correction turn.** A refused figure call goes back to the answer model as a tool result stating the reason and the result's columns with their kinds. The model may make one corrected call with figure tools only, never the sandbox. The correction turn streams no text, has its own small output limit and counts toward the run's usage. The corrected figure keeps the original placeholder's ID, so no second placeholder appears, and a second refusal ends it as today.
  - **A table kind.** `showTable` draws the rows of one query result: up to 8 label and value columns, each value with its displayed text and cell, at most 100 rows. It reuses the bar's lineage, totals and hidden-row rules, sorts in the browser through the saved control state, scrolls sideways on a phone, and copies as tab-separated text. A single value is answered in prose. The answer rules say to list stored rows through it rather than retype them in a Markdown table.
  - **Tables and comparisons without a visual request.** The analysis's presentation decision gains a fourth choice, `table`, for a table of rows or a side-by-side comparison of what documents state, decided in the same analysis call. A `table` turn offers the table while the run holds a typed result and the matrix while it holds passages, with no sandbox, no design reference and the answer's own effort. A prose turn offers no tools. A visual turn with typed results offers the sandbox, the bar and the line when a result has two or more value columns, or the sandbox, the bar and the table otherwise.
  - **Streamdown experiment.** Working practice 6, decided by three measures: citations, entity links and the image rule behave as today; the build stays clean with no new high advisory; and a streamed Markdown table shifts the layout less than with react-markdown.
- *Gate:*
  - A refused call corrected in one turn draws its figure, a second refusal ends as refused, and replay makes no model call. An offline test with a fake provider covers both, and the live cases record how often a correction is used.
  - The table draws `workbook-local-authority` (Darlington, cells D14, AD14 and AE14) from its cells, and its negative controls fail as the bar's do.
  - "Compare in a table" over pages 7 and 8 of the attendance guidance draws the verified matrix without Visualize, in English and Indonesian.
  - A single value and a definition answer in prose with no tools offered, checked at the provider boundary and live.
  - The analysis decision cases cover the `table` choice alongside `none`, `create` and `edit`.
  - Streamdown is adopted or declined with its measurements recorded in [future-work.md](future-work.md).

**Slice 6: complete answers and presentation-ready figures.** From five live demo sessions: an answer that announced a figure and drew none, matrix cells that kept one duty of several, and figures that read as engineering output.
- *Work:*
  - **A figure the answer describes is drawn.** A run offered figure tools that drew no visual gets one low-effort follow-up with figure tools only: the model receives its own answer as data and either calls the figure that answer describes or makes no call. The figure guidance asks for the call in the same answer that refers to it, and every visual tool, the sandbox included, keeps the takeaway in prose.
  - **Every duty in a matrix cell.** A cell holds several verified points, one per quotation, merged when two quotations land in one point, shown as a list with its source once per cell. Quotations that cannot be verified are counted in a caveat. The guidance asks for each distinct point of a cell as its own quotation.
  - **Titles, headers and caveats people read.** Built titles drop footnote markers such as "(2)", a label ending in a colon joins the next one, and a heading prefix shared by every value column becomes a subtitle rather than repeating in each header. The row count is stated only when a limit or truncation makes it matter.
  - **Provenance on demand.** By default a figure's caption states its worksheet and cell range, such as "Table 1.1 · cells I28:I50", and each value's address appears on hover, focus and in the data. A Cells control, saved with the view, shows every address inline, and exports follow it.
  - **Figure craft.** The line legend shows each line's name and latest value, a pointer or arrow keys read out a period's values, and axis steps are 1, 2 or 5 times a power of ten. Table numbers are right-aligned under a header band, and a one-row table has no sort control. Bars keep their readout on hover and focus.
  - **Office-ready copies.** Copy table writes an HTML table and tab-separated text, so it pastes as a formatted table into Word, Outlook and Docs and as columns into spreadsheets, for tables, matrices and the table views of bars and lines. A CSV download sits beside PDF, image and Word.
- *Gate:*
  - An offline test whose first turn returns prose with no call draws the figure on the follow-up, and a second empty turn leaves the prose as it was.
  - "Compare in a table" over pages 7 and 8 shows each of the schools' five persistent-absence duties that the model quotes, every one verified.
  - The five demo queries render at 390 and 1440 px in both themes with no footnote markers, repeated prefixes or row-count caveat, and screenshots are checked by eye.
  - A pasted table keeps its columns in a word processor (HTML) and in a spreadsheet (tab-separated text), checked in a browser test.

Each slice updates [architecture.md](architecture.md), the engineering guide's chapters and the Postman collection with the code. Paid runs use an evaluation account with its own cost limit.

## 11. Measures

| Area | Method | Pass condition |
|---|---|---|
| Grounding | API tests with the oracle, its negative controls and the company workbook fixture | Values, categories, period, measure label and cell references match the workbook. A reference from another room, a replaced source or a model-written label draws no figure. |
| Agent behavior | Provider-boundary contract tests, then authorized live turns | The run offers only eligible tools, and system messages hold no task data. The prose leaves the figure's values to the figure and names no tool. Figure-only answers and aggregate-boundary hits are counted. |
| Browser and export | Playwright on API fixtures, and [evaluate-visualizations.mjs](../apps/web/scripts/evaluate-visualizations.mjs) reading values inside figures | Long labels, grouped series, and missing, zero and negative values hold, with focus, zoom and reduced motion, at 390 and 1440 px in both themes. Exports hold the selected version and its sources. |
| Cost and speed | Recorded inputs for layout, first correct paint and memory in a long chat. Paired live turns for renderer choice, output tokens, calls, cost and latency. | Reports carry sample counts and separate browser time from retrieval, SQL and generation. Choosing the renderer adds no model call. A gain counts when repeated runs show it. |

[head]: https://github.com/CopilotKit/OpenBot/tree/c7d0380ec83e45faef1e7575c839e9e8b0364b62
[gallery]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/app/src/lib/copilot/gallery-registry.ts
[charts]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/app/src/components/gallery/charts.tsx
[frame]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/app/src/components/gallery/frame.tsx
[prompt]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/shared/bot-prompt.ts
[skills]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/examples/fintech/skills.yaml
[runtime]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/agent-langgraph-agui/src/tool_runtime.py
[expense]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/examples/fintech/catalog/expense-review.yaml
[contract]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/agent-langgraph-agui/tests/test_conversation_contract.py
[guidelines]: https://github.com/CopilotKit/OpenBot/blob/c7d0380ec83e45faef1e7575c839e9e8b0364b62/docs/app-guidelines.md
[correction]: https://github.com/CopilotKit/OpenBot/commit/b452754
[table]: https://github.com/CopilotKit/OpenBot/blob/3a802e3/app/src/components/gallery/table.tsx
