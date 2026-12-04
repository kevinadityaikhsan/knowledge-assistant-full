# Plan: visual answers

A visual answer replies to a question about document data with a chart, when a chart is the clearest way to show the answer. It has three visible parts:
- one or two sentences that answer the question;
- one chart that makes the same point visible;
- one caption line naming the measure, its unit and the source.

The data table, cell addresses, the query, downloads and earlier versions are one action away. A single value, a definition, a rule or a yes-or-no answer gets prose, with the number in bold, unless the user asks for a chart or a table.

This plan replaces the visual layer of the answer loop. These stay as they are:
- retrieval and table discovery;
- the DuckDB workspace and typed results with cell lineage;
- the activity protocol;
- clause verification;
- sandbox diagrams;
- the ECharts renderer with theme tokens.

## 1. The bar

Every stage is judged on the cases in section 6, rendered at 1440 and 390 px.

| Measure | How it is read | Pass |
|---|---|---|
| Answers the question | Your rating of each rendered answer, with a rubric judge between your reviews | Every case rated as answering |
| One point | The prose's subject is the emphasized or first-ranked mark, read from the saved visual state | Every drawn case |
| Compact | Visible text blocks and repeated values or sources, from the DOM; answer height at 1440 × 900 | No value or source shown twice; a single view fits one viewport with its prose |
| Grounded | Chart numbers come from a query result. Prose numbers come from the result, the facts (3.5), the question or a cited passage. | No untraceable number |
| Follow-ups | Scripted conversations reach the intended visual | Every conversation |
| Speed and cost | Answer-model turns, first token, total time, input tokens and cost per answer | Two answer-model turns for a single view when the table brief suffices; median time and input tokens below today's (single views: 13.6 to 17.4 s, and up to 108,000 input tokens for a workbook chart) |
| Size | Lines in the visual path; characters of the visual tool's schema | The section 4 budgets hold; the schema stays under 3,000 characters (14,016 today) |

## 2. Principles

| Principle | Basis |
|---|---|
| **The question decides the chart.** The call states the task (compare, trend, share, breakdown, table) and the focus, and the form follows. | Saket, Endert and Demiralp: which chart works depends on the task. nvBench 2.0: most real requests are ambiguous until their task is explicit. |
| **Code decides the design.** Column types and the task choose the form, scale, order, emphasis and labels. The model never chooses colors, axes or sort order. | Flint: a compiler derives design from semantic types. DracoGPT: model design preferences diverge from guidelines from human-subject studies. |
| **One place computes.** SQL selects and computes the data, over workbook tables and over tables read from passages. The visual only encodes the result. Code computes every difference, ratio and rank the prose uses. | Data Formulator 2 separates transformation from encoding. AGENTS.md: computation runs in code. |
| **Words and picture make one point.** The prose's subject is the emphasized mark. | Kim, Setlur and Agrawala: when caption and chart disagree, readers take away the chart's most prominent feature. |
| **Declare, then check.** The server checks the result against the declared task and focus. A failed check returns its reason and the options the data offers. | RADAR validates declared inputs against observations. The agentic visual analytics survey counts a reviewer only when its verdict changes the next step. |
| **The visual is conversation state.** A follow-up edits the current visual's query or encoding. | Evizeon resolves follow-ups against the current view. Data Formulator 2 iterates from an existing chart. |
| **Compact by default.** Draw when it helps. Show the comparison set with the focus emphasized. Everything else is on demand. | Hearst and Tory: about 40% preferred no charts in chat, and most who wanted charts wanted context. |
| **Judge what people see.** Cases are judged on rendered answers. | The VisEval rubric; CoDA's visual evaluator. |

## 3. How a visual answer is made

```text
question
 -> analysis (Jev): scope, language, intent, effort, follows_visual
 -> retrieval: passages and table cards; Markdown tables in passages become passage tables
 -> answer loop (terra), with the tools the scope supports:
      DescribeTable, RunSql   explore a table or look up a value
      Visualize               the visual answer
      CompareClauses          a clause matrix from passages
      generateSandboxedUi     a process or flow diagram
    Visualize, on the server:
      run the SQL -> type the result -> check it against the call
      -> design -> facts -> reply with what was drawn and the facts
    last turn: the prose, written from the facts
 -> save, then show
```

### 3.1 What the data means

Each column has one type from a closed set. Types replace free-text units and every unit and title heuristic.

| Type | Meaning | What follows from it |
|---|---|---|
| `percent` | a percentage | bars from zero; differences in percentage points |
| `count` | a number of things | bars from zero; sums allowed |
| `amount` | money, with its currency | bars from zero; sums allowed; the currency in the caption |
| `measure` | another quantity with a unit, such as days or an index | the unit in the caption |
| `mixed` | the unit changes by row | a chart uses rows of one unit |
| `period` | an ordered time label: year, term, month | natural order; the trend axis |
| `ordinal` | ordered categories, such as age bands | natural order |
| `category` | unordered labels | sorted by value in comparisons |
| `text` | running text | never on an axis |

- **Workbook columns.**
  - The table structure step (`tables/structure.py`) returns, per column, its type and a short label for people: sentence case, no footnote marks, for example "Overall absence rate". It also returns the unit for `amount` and `measure` columns.
  - For a table with a `mixed` column, every stored row carries its unit (`row_unit`). The structure step reads it from the label or heading that names the row's measure.
  - Cards carry all of it. Indexed workbooks are indexed again once, as an operation.
- **Passage tables.** OCR writes tables as Markdown (`indexing/ocr.py`). Each Markdown table in a retrieved passage is read into a table:
  - The header row names the columns.
  - A `%` in a header or its cells makes `percent`; a currency code or symbol makes `amount`; year or term headers name periods.
  - Numbers are read with the separators the table uses consistently; a table that mixes them stays text. Parentheses mean negative, and a lone dash means missing. Each cell keeps its displayed text.
  - A row whose label names a total (Total, Jumlah, All ...) is a total row. A column holding a cell that isn't a number stays text.
  - Passage tables join the answer's workspace as read-only tables `p1`, `p2` and so on. They are cited by their passage, and briefs list them beside workbook tables.
- **Query results.**
  - A projected column keeps its stored type and cell lineage, as today.
  - `SUM`, `AVG`, `MIN` and `MAX` of one typed column keep its type, and `COUNT` is `count`.
  - Any other expression takes the type the call declares for it, or `measure` without a unit.

### 3.2 The call

`Visualize` takes:

| Field | Meaning |
|---|---|
| `question` | The question this visual answers, resolved from the conversation |
| `task` | `compare` (values across items), `trend` (values across ordered periods), `share` (parts of a whole), `breakdown` (the parts of one item) or `table` (rows to read) |
| `sql` | One read-only SELECT over the offered tables |
| `x` | The column naming the items or the periods |
| `y` | One to five value columns |
| `series` | Optional: a column whose values become separate series |
| `focus` | Optional: the items or series the question is about |
| `form` | Optional, only when the user named one: `bar`, `line` or `table` |
| `types` | Optional: the types of computed columns |

An overview (3.9) passes `views` instead: two or three of these. The query becomes a numbered source, as `RunSql` results do.

The reply to the model is either one line saying what was drawn plus its facts (3.5), or a refusal from the checks (3.3). A refused call gets one corrected call. A second refusal ends without a visual, and the prose says what the documents hold.

The guidance that offers `Visualize` holds the draw rule (3.6), the task meanings and the prose rule, and nothing about colors, axes or layout.

### 3.3 Checks

Each check returns its reason and the options the data offers, so the corrected call can act on it.

| Check | Reply |
|---|---|
| The query fails | The DuckDB error and the table's columns |
| A declared field is not in the result | The result's columns |
| A focus item is not among the items | The closest labels in the result |
| A comparison, share or breakdown has fewer than two items | The options the table holds. Example: "The filter leaves Special schools only. Table 1.1 holds its parts, authorised and unauthorised absence, so a breakdown can draw them. Or keep the three school types with Special schools as the focus." |
| A trend skips periods the table holds between its first and last period | The missing period columns |
| Value columns of different types, or `mixed` rows of different units | Draw one unit, or two views |
| Total or subtotal rows among the items | They are drawn as a reference, not as peers, unless the question is about them |
| Hidden rows or columns | Left out unless asked, as today |
| More than 12 items in a chart, or more than 50 rows in a table | The largest ten are kept and the caption says "10 of N", or the query is limited |
| The parts of a share don't add up to their whole | Draw a comparison instead |
| One label on two items | Add the column that tells them apart |

### 3.4 Design

`visualizations/design.py` turns the task, the types and the result's shape into a render spec. The spec holds the form, the items in order, the series, the emphasized marks, value labels, the axis range, reference lines, the caption and the saved title. It follows the dataviz skill's form table and mark specs. The browser draws the spec and makes no design decision of its own.

| Task and shape | Form |
|---|---|
| `compare`: one value column, 2 to 12 items | Horizontal bars from zero, largest first, with the value at each bar's end and no value axis. Periods and ordinal items keep their order. |
| `compare`: 2 or 3 value columns of one type | Grouped bars. Period columns use one hue, light (earliest) to dark (latest). |
| `compare`: two periods per item | Dumbbell: before and after for each item |
| `trend`: 3 or more periods, 1 to 5 series | Line, y-range fitted to the data. Up to four series get end labels with name and last value; two or more series also get a legend. Series that sit far apart, compared with how much each moves, are drawn as small multiples. |
| `share`: one whole, up to 6 parts | Ranked bars of the parts, largest first, "Other" last |
| `share`: several wholes or periods | Stacked bars, one per whole or period |
| `breakdown` | Ranked bars of the parts, with the whole as a reference line or in the caption |
| `table`, or a request for a table | Labels left; numbers right-aligned in their displayed text; 12 rows, the rest on demand |

Rules for every form:
- **Emphasis.** When there is a focus, its marks take the accent color and the rest the neutral. Without one, a single series takes one color. Series that are entities keep their color across follow-ups.
- **Labels.** Bars show their value at the tip, and lines label their ends. Numbers appear in the cells' displayed text. Text uses text tokens, never the series color.
- **Axes and grid.** Bars always start at zero; lines fit the data. A chart has one axis, never two. Gridlines are solid hairlines.
- **Caption.** "{label} ({unit}) · {scope or period} · [n] {document}, {table or page}", plus a caveat from the checks when one applies.
- **Saved title.** Built from the label, the items' header and the period, for example "Overall absence rate by school type, 2018/19". It names the visual in lists, the viewer and exports. The chat card shows no title, because the answer above it says what it shows.
- **Size.** About 28 px per bar row, 220 px for a line chart. The card never scrolls on its own.

### 3.5 Facts for the words

After design, code computes the facts the prose may use, at displayed precision:
- `compare`: each item's value; the largest and smallest; the focus's value and rank; its difference from and ratio to the others (in percentage points for `percent`);
- `trend`: per series, the first and last value, the change, the highest and lowest period, and the change in the last period;
- `share`: each part's share and the largest part;
- `breakdown`: each part's value, and its share of the whole when the whole is known.

The facts go to the model in the call's reply and are saved with the visual. The prose:
- leads with the answer in one or two sentences;
- adds one sentence only for a caveat the reader needs;
- never describes the chart, and repeats no value the chart labels beyond the key one.

A check lists prose numbers found in neither the result, the facts, the question nor a cited passage, and the evaluation counts them.

### 3.6 When to draw

The answer model draws in three cases:
- the Visualize control is on;
- the question asks, in any words, for a chart, graph, table, visual or overview;
- the answer compares three or more values or follows three or more periods.

It does not draw for a single value, a definition, a rule or a yes-or-no answer. With the Visualize control on and nothing to chart, the prose says why. The rule lives once, in the guidance that offers `Visualize`, and decision cases cover it.

### 3.7 The visual as conversation state

Each visual saves its state: question, task, query, the tables it read (document, table and alias), `x`, `y`, `series`, `focus`, form, and its first 30 item labels.
- History describes the latest visual by this state, not by its title alone.
- Jev's analysis answers `follows_visual`: does the latest message refer to or change the visual in the latest answer?
  - When it does, the visual's tables are offered again under the aliases its query uses, and the loop receives the state as `current_visual`.
  - When it doesn't, nothing of the visual carries over.
- A follow-up edit is a new `Visualize` call. Its message links to the previous visual through the existing parent and root fields, so the viewer shows versions.
- Sometimes two readings of a request lead to different answers, the checks leave both open, and the conversation picks neither. The reply then asks one short question naming both, and draws nothing.

### 3.8 The card

- **Visible:** the chart and its caption line.
- **Actions:** Table or Chart, Copy, Download (PNG, PDF, Word, CSV) and Expand. They show on hover and keyboard focus, and stay visible on touch screens.
- **Expand:** the larger view, cell addresses, the query, versions, and Adjust for an older visual. Exports add the saved title above the chart.
- **Removed from the card:** the title, subtitle, unit line, notes, separate source line, Categories filter and Cells toggle.
- **Sources:** the answer's citation list keeps one entry per source, and the caption's `[n]` points into it.
- **Accessibility:** the chart's accessible name is the saved title, its description is the facts, and every chart keeps its table view and keyboard reading.

### 3.9 Overviews and clause matrices

- **Overview.** A request for a dashboard or overview calls `Visualize` with `views`: two or three calls of the same shape.
  - Each view carries a short title that states its point, and a number in that title must be among the view's facts.
  - A view of a single value is a stat tile: label, value, and an optional change against a named period.
  - Views sit side by side when the card is at least 900 px wide, and stack below that.
  - No tabs, filters or cross-highlighting.
- **Clause matrix.** `CompareClauses` keeps today's arguments and clause verification (`visualizations/matrix.py`). It is drawn in the same card, with a caption line.

### 3.10 Model calls

Analysis and evidence review stay as they are. A single view takes two answer-model turns, `Visualize` and then the prose, when the table brief suffices. It takes three when a table must be described or a check refuses. The brief of the two best candidate tables includes up to 30 row labels each, so the first call can name rows. Today, a single view takes about four turns.

## 4. Changes in the code

**API**
- New `visualizations/charts.py`: the `Visualize` contract, binding through `TableSession`, the checks, the facts and the visual state.
- New `visualizations/design.py`: the design rules, as pure functions.
- New `tables/passages.py`: reads Markdown tables in passages into typed tables.
- `tables/structure.py` and `tables/store.py`: types, labels, units and `row_unit` in place of free-text units.
- `tables/queries.py`:
  - briefs with types, labels and row labels;
  - passage tables in the session;
  - typed computed results.
- `chat/generation.py`:
  - the tools `Visualize` and `CompareClauses`, and the draw rule;
  - the effort bump, `TOOL_LOOP_RULE` and the early-exit heuristics go.
- `chat/analysis.py`: the `follows_visual` question.
- `chat/memory.py`: the visual state in history.
- Delete `visualizations/visual.py`.

**Web**
- `features/chat/visual-card.tsx` draws a render spec. `lib/chart-options.ts` maps each form to ECharts options and leaves label layout to ECharts.
- `frame-controls.tsx` becomes the action group.
- `lib/figures.ts` holds the render spec types.
- Deleted: the KPI row, the multi-block layout, the Categories popover, the notes and caveat stack, and the per-kind label-width arithmetic.

**Budgets**
- `answer.py`, `design.py` and `passages.py` together stay under 800 lines; `visual.py` is 1,393 today.
- `visual-card.tsx`, `chart-options.ts` and the action group stay under 450 lines; `visual-card.tsx` and `frame-controls.tsx` are 875 today.
- A stage that needs more says why in its gate.

**Contracts and docs.** These change with the code:
- `architecture.md` and guide chapter 05;
- the Postman visualization response;
- the prompt ownership table in `prompt-quality.md`;
- `future-work.md`.

Saved visuals from earlier builds are not converted; the test chats that hold them are deleted by hand.

## 5. Delivery

**Stage 0: the bar, before any product code.**
- *Work:*
  - Write `evaluation/visual_answers.json` with the cases in section 6. Each case gives the question or conversation, the expected task, focus, form (or no visual) and key facts.
  - Extend `evaluate-visualizations.mjs` to record, per case:
    - screenshots at 1440 and 390 px;
    - visible text blocks, repeated values and sources, and answer height, from the DOM;
    - the saved visual state and any untraceable prose numbers;
    - turns, timings, input tokens and cost;
    - a rubric judge's scores on each screenshot.
  - The script also writes a review page with every case's screenshots, for your ratings.
  - Run it once on the current branch as the baseline, with an evaluation account that has its own cost limit.
- *Gate:* you agree that the cases and measures express your bar, and the baseline is recorded.

**Stage 1: what the data means.**
- *Work:* types, labels, units and `row_unit` from the structure step, then the operation that indexes workbooks again; passage tables; typed query results; briefs.
- *Gate:*
  - Table 1.1's year columns are `mixed`, and every row carries its unit, percent or count.
  - Every one of today's 20 free-text units maps to a type.
  - The UMC page reads as a table of four parts and a total, in percent, for 2017 to 2019.
  - Indonesian "1.234,5" reads as 1234.5, and a malformed table stays text.
  - No model call is added at answer time.

**Stage 2: the single visual answer.**
- *Work:* `answer.py`, `design.py`, the `Visualize` tool and its guidance, the draw rule, the card, and the deletions in section 4.
- *Gate:*
  - The single-view and no-visual cases meet the bar against the baseline.
  - The grounding oracle in Table 1.1 passes, and its negative controls fail: headings swapped, another period's column, percent scaled twice, another row's displayed text, literals under stored column names.
  - Every form renders at 390 and 1440 px in both themes, with keyboard use and the table view.
  - The budgets hold.

**Stage 3: conversation.**
- *Work:* the visual state in history, `follows_visual`, carried tables, the check options for edits that leave one item, and the clarifying question.
- *Gate:* the follow-up conversations reach their intended visual in English and Indonesian, and a topic switch carries nothing over.

**Stage 4: overviews and matrices on the same core.**
- *Work:* `views`, stat tiles and their layout; `CompareClauses` in the card.
- *Gate:*
  - The overview fits one viewport at 1440 × 900 below its prose, with every number traceable.
  - The matrix cases keep every point verified.
  - You accept both.

**Stage 5: only when the evaluation calls for it.**
- A judge inside the answer loop, with charts rendered on the server, if the checks miss problems the judge finds in more than one case in ten.
- A one-click chart on numeric prose answers, if you want charts more often than the draw rule gives them.
- Flint as the design layer, once it reaches 1.0 and its ECharts output meets the card's rules.

Each stage updates the docs and contracts with its code. Paid runs use an evaluation account with its own cost limit and delete what they create.

## 6. Evaluation cases

| # | Request | Expected |
|---|---|---|
| 1 | Chart the overall absence rate in 2018/19 for state-funded primary, secondary and special schools, from Table 1.1 | `compare`: three bars, largest first |
| 2 | Follow-up to 1: Show only special schools and sort largest first | `breakdown` of special schools: authorised and unauthorised absence, with the overall rate as the whole |
| 3 | Follow-up to 2: Show it as a table | The same rows as a table |
| 4 | Chart how the overall absence rate changed from 2014/15 to 2018/19 for the three school types | `trend`: the change the prose describes is visible; the combined row is a reference |
| 5 | Follow-up to 4: Only special schools | `trend`, one series |
| 6 | Darlington's number and percentage of persistent absentees from Table 9, in a table | `table`: one row, with no value repeated in the prose |
| 7 | Visualize UMC wafer sales by application across 2017, 2018 and 2019, making the percentages easy to compare | `compare` or `share` from the passage table, total row left out |
| 8 | Follow-up to 7: Only 2019, largest first | `compare`: four bars |
| 9 | Compare in a table what schools and local authorities do for persistently and severely absent pupils | Clause matrix, every point verified |
| 10 | Create a dashboard for pupil absence data | Overview: stat tiles and two views in one viewport |
| 11 | What was the overall absence rate for special schools in 2018/19? | Prose, no visual |
| 12 | What is persistent absence? | Prose, no visual |
| 13 | Chart pupil absence by month | Prose naming the periods the documents hold |
| 14 | Bandingkan tingkat ketidakhadiran sekolah dasar, menengah dan sekolah luar biasa tahun 2018/19 dalam grafik | Case 1 in Indonesian |
| 15 | After case 1: What does the attendance guidance say about part-time timetables? | Prose, with nothing of the visual carried over |
| 16 | A chart from Table 1.1, which mixes count and percent rows | Rows of one unit, or a refusal naming the units |

The judge and your ratings use one rubric, 0 to 5 on each line:
- answers the question as asked;
- makes the prose's point the most visible thing;
- can be read in five seconds;
- nothing is repeated or unneeded;
- no chart errors (wrong form, cut bars, unreadable labels, wrong units).

## 7. Not in this plan

- Multi-agent pipelines with personas, and code-writing plot agents. They take about fifteen model calls per chart, and free plotting code bypasses the server's grounding.
- Vega-Lite or Flint as dependencies. ECharts stays, and stage 5 reconsiders Flint at 1.0.
- Split panes, cross-filtering, drill-down popovers, analytical lenses, tabs, insight pills, and delta badges outside stat tiles.
- Scatter, area, pie, waterfall and map forms.
- `run_python`.

## 8. Working rules

1. Each change starts from a case or test that fails without it.
2. A stage deletes what it replaces; old and new paths never run side by side.
3. A defect is fixed where it starts:
   - units in the type step;
   - wrong rows in the checks;
   - emphasis in the design rules.

   Never in the renderer, and never with a prompt sentence where code can decide.
4. A prompt sentence needs a case that fails without it ([prompt-quality.md](../prompt-quality.md)).
5. A visible element needs a reason stated in a gate.
6. Each stage reports its net lines in the visual path.

## References

- Chen et al., [CoDA: Agentic Systems for Collaborative Data Visualization](https://arxiv.org/abs/2510.03194), with [its repository](https://github.com/google-research/agentic-visualization)
- Luo et al., [Exploring Agentic Visual Analytics: A Co-Evolutionary Framework of Roles and Workflows](https://arxiv.org/abs/2604.15813)
- Wang et al., [Flint: A Semantics-Driven Data Visualization Intermediate Language](https://arxiv.org/abs/2607.20775), with [its repository](https://github.com/microsoft/flint-chart)
- Wang et al., [DracoGPT: Extracting Visualization Design Preferences from Large Language Models](https://arxiv.org/abs/2408.06845)
- Kim, Setlur and Agrawala, [Towards Understanding How Readers Integrate Charts and Captions](https://hci.stanford.edu/publications/paper.php?id=429)
- Hearst and Tory, [Would You Like A Chart With That?](https://www.tableau.com/research/publications/would-you-chart-incorporating-visualizations-conversational-interfaces)
- [nvBench 2.0: Resolving Ambiguity in Text-to-Visualization through Stepwise Reasoning](https://arxiv.org/abs/2503.12880)
- Hoque, Setlur, Tory and Dykeman, [Applying Pragmatics Principles for Interaction with Visual Analytics](https://www.tableau.com/en-gb/research/publications/applying-pragmatics-principles-interaction-visual-analytics)
- Wang et al., [Data Formulator 2](https://arxiv.org/abs/2408.16119)
- [Fail Loudly: An Auditable Runtime for Agentic Data Analysis](https://arxiv.org/abs/2609.32528)
- Saket, Endert and Demiralp, [Task-Based Effectiveness of Basic Visualizations](https://arxiv.org/abs/1709.08546)
- Lundgard and Satyanarayan, [Accessible Visualization via Natural Language Descriptions](https://arxiv.org/abs/2110.04406)
- [VisEval: A Benchmark for Data Visualization in the Era of Large Language Models](https://arxiv.org/abs/2407.00981)
