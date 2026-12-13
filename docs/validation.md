# Validation

What each feature promises its reader, what checks that promise, and what is not measured yet. A feature counts as done once its entry here names checks that hold its promise. A change to a feature updates its entry in the same change.

## How a feature is validated

1. **Promise.** One sentence of what a reader can rely on, such as "a cited page opens with the sentences that prove the claim marked".
2. **Expected results first.** Each component a model decides for has one set of 10 cases, flowcharts 5, and each decision Jev makes 5, that differ from each other and are of medium to high difficulty. Before a measurement runs, the expected result for each case is written down, and a failure from real use replaces the case most like it.
3. **Tests for code.** Automated tests cover the code's behaviour and its failure boundaries, offline, on every change: `apps/api/tests`, `apps/web/tests` and the offline checks in `evaluation/`.
4. **Measurement for model judgement.** Labelled cases in `evaluation/`, a script that reruns them and the cost of a run. A harness and its scorer are checked as hard as the feature, and every unexpected result is explained before anything builds on it.
5. **Live check.** The feature is used through its normal entry point in the running stack: at 1280×560, 1440 px and on a phone, in both themes, as an admin and as a user.
6. **Entry.** The status, the checks and the open gaps go in the register below.

| Status | Meaning |
|---|---|
| Measured | Labelled cases in this repository, rerun by a script, with a written expectation that the latest run met |
| Tested | Automated tests hold the code's behaviour, and the model's judgement in it is not measured here |
| Unmeasured | No check holds the promise yet, and the entry names what a measurement needs |

## Register

### Indexing

| Feature | Promise | Checks | Status | Open |
|---|---|---|---|---|
| Upload and review | Only reviewed, supported files within the limits are indexed, a Word file with tracked changes is refused, and a spreadsheet is stored as its original without a PDF | `test_document_transitions.py`, `test_revisions.py`, `test_upload_recovery.py`, `access.spec.ts`, `workspace-layout.spec.ts` | Tested | |
| Conversion and OCR | Every page of a PDF or Word file is transcribed in reading order | `test_conversion.py`, `test_ocr_window.py`, `test_pdf_stream.py`, `apps/api/notebooks/indexing_pipeline.ipynb` for inspection | Tested | Transcription accuracy on labelled pages |
| Passages | Passages keep their pages, headings and table headers | `test_chunking.py`, `test_spreadsheets.py` | Tested | |
| Facts and identity | Facts are proven by their passage's words and numbers, and one name means one entity | `test_extract_merge.py`, `evaluation/test_kg.py`, `evaluation/kg_golden.json` (7 cases) with `kg_eval.py` (paid) | Tested | `kg_golden.json` is small, and its latest result is not recorded here |
| Worksheet tables | A workbook's tables keep their types, units, hidden rows and displayed text, a cell marking a missing value, such as `[x]`, keeps its row and column in the table, a table over several periods holds every filled cell once, under its period, a group's own row that adds up its parts is counted once, and a worksheet whose tables cannot be read fails indexing with its reason | `test_specify.py`, `test_tables.py`, `test_table_types.py`, `test_numbers.py`, `evaluation/table_cases.json` (10 tables) with `check_tables.py` (paid) | Measured | See [Worksheet structure](#worksheet-structure) and [Worksheet totals](#worksheet-totals) |
| Version changes | A new version lists what changed in its passages and in each kept worksheet's values, matched by worksheet and row labels however each version divides the worksheet into tables, and says when its tables could not be compared | `test_tables.py`, `test_changes_conflicts.py` | Tested | |
| Summaries | A summary states what a document covers in its own language | `test_prompt_contracts.py` | Unmeasured | A labelled check of faithfulness |
| Suggested questions | Each question is answered in full from its document, in the language it is asked in, and its English and Indonesian ask the same open question | `test_questions.py`, `evaluation/check_suggestions.py` (paid) | Measured | See [Suggested questions](#suggested-questions) |

### Answering

| Feature | Promise | Checks | Status | Open |
|---|---|---|---|---|
| Routing decisions | Jev keeps an answer in scope, in the language its message asks for or is written in, at the right effort and intent, expects a visual where one answers better than sentences, and refuses unsafe requests | `test_chat_decisions.py`, `test_decisions.py`, `test_guard.py`, `evaluation/decision_cases.json` (5 messages for each of Jev's 8 analysis decisions, 5 merges) with `check_decisions.py` (paid) | Measured | See [Routing decisions](#routing-decisions) |
| Suggestion language | Every suggested question, those offered after an answer included, comes in the language the reader sets | `test_questions.py`, `account-feedback.spec.ts` | Tested | |
| Answers and citations | An answer states only what its sources say and cites the page or cells, and its trace names any number its evidence lacks | `test_citations.py`, `test_retrieval_fusion.py`, `test_numbers.py`, `test_grounding.py`, `evaluation/golden.jsonl` (10 cases) with `run.py` (paid) | Tested | An answer naming a standard can leave out its own statement; see [Prose answers](#prose-answers) |
| Proof highlighting | A cited page opens with the sentences that state the claim marked | `test_proof.py`, `citations-scroll.spec.ts` | Tested | The 22 labelled sentence cases used to choose Jev at 0.5 are not in this repository |
| Worksheet citations | A worksheet citation names its worksheet and the cells the answer read as Excel ranges, each copied with its sheet name for Go To, beside the original download | `test_cited_cells.py`, `test_tables.py`, `format.spec.ts`, `citations-scroll.spec.ts` | Tested | The cells are the rows and output columns a query read, not which of them the claim states; a join or a read over 100 rows names only the table's range |
| Source numbers | An answer's sources read 1, 2, … in the order it cites them, everywhere they show | `citations-scroll.spec.ts`, `test_visual_answers.py` | Tested | |
| Coverage and gaps | Each answer is judged full, partial or none, and only missing knowledge becomes a gap | `test_insight_usage.py` | Unmeasured | A labelled check of coverage judgements |
| Visual answers | A visual shows the answer's own query values at their source's decimals and in an honest form, with no number its evidence lacks and every period of a trend, between the answer's first sentence and its details | `test_surfaces.py`, `test_sizing.py`, `test_flowchart.py`, `test_visual_answers.py`, `test_numbers.py`, `test_visualizations.py`, `generative-ui.spec.ts`, `visualizations.spec.ts`, `surface-fit.spec.ts`, `svg-drawing.spec.ts`, `chart.spec.ts`, `flowchart.spec.ts`, `evaluation/visual_answers.json` (10 visuals, 5 flowcharts) with `check_visual_answers.py` (paid), its scoring in `test_visual_checks.py`, `visual-report.spec.ts` | Measured | See [Visual answers](#visual-answers) |
| Next questions | The questions offered after an answer come from its cited documents and skip those already asked | `test_questions.py`, `refinements.spec.ts` | Tested | Depends on suggested questions |

### Explore and administration

| Feature | Promise | Checks | Status | Open |
|---|---|---|---|---|
| Explore | Search, map and facts share one bar, and each view opens again without an error | `explore.spec.ts`, `knowledge.spec.ts`, `insights-graph.spec.ts`, `workspace-layout.spec.ts` | Tested | |
| Insights | Admins see usage, gaps, ratings and disagreements for the chosen period and space | `test_insight_usage.py`, `test_insight_feedback.py`, `insights.spec.ts` | Tested | |
| Accounts and limits | Only admins manage accounts, and a daily limit stops questions at its cost | `test_admin_accounts.py`, `test_auth_boundaries.py`, `test_usage_and_time.py`, `access.spec.ts` | Tested | |

## Measurements

### Suggested questions

`evaluation/check_suggestions.py` asks the first and the middle question of each active document in both languages, in a fresh chat over its space, and reads each answer's coverage judgement. A run passes when at least 85% of the questions in each language are answered in full, 95% cite their own document, 90% of the pairs are judged alike, no answer records a knowledge gap and every answer is in its question's language.

Latest result, 2026-12-05, two runs over the 13 public documents with questions written by `suggest` (`gpt-6.1-terra`), USD 0.15 a run:

| Measure | English | Indonesian |
|---|---|---|
| Answered in full | 24 and 25 of 26 | 25 and 25 of 26 |
| Citing the question's own document | 26 and 26 of 26 | 26 and 25 of 26 |

Pairs judged alike: 25 and 26 of 26. Knowledge gaps: none. Answers in the wrong language: none.

Open:
- A question is the reader's own message, and an answer follows the language of its message, so a tapped question is answered in the language the reader set for suggested questions.
- "When must a work-related accident be reported under RIDDOR?" asks both when an accident counts and the deadline, and is answered partially in both languages in both runs.
- A question that doesn't name its document can be answered from another document in the space, as "When will risk assessments be reviewed?" was from the example risk assessments.
- Questions are written from a document's facts, and a workbook's data rows are left to its tables, so a workbook's questions ask about its notes and definitions rather than its figures.
- Jev keeps a question pair only when it judges both languages to ask the same thing (at least 0.75) and a yes or no not to answer it (below 0.3). On the 104 stored questions, good pairs scored at least 0.84 and at most 0.07, and the one mismatched pair, a yes/no question in English and a "how" question in Indonesian, scored 0.64 to 0.66 and 0.44 to 0.60 over three runs and was left out.

### Visual answers

`evaluation/check_visual_answers.py` asks the questions of `evaluation/visual_answers.json` through the chat graph, with `gpt-6-luna` writing every answer and the visual agent drawing, a follow-up after the answer it follows, each answer traced in MLflow. The `visuals` set holds 10 questions, one form each: a line of several series over twelve years, a scatter of 152 local authorities, a ranked bar asked in Indonesian, a grouped bar, a stacked bar, small charts of two units, a donut, headline figures, a table asked as a follow-up and a calculator asked in Indonesian. The `flowcharts` set holds 5 decisions from four documents, each with the flowchart a reader should follow and 3 to 5 situations with their expected outcome, 21 in all. A flowchart passes a situation when Jev, walking the situation through it branch by branch, ends at the expected outcome. At each question Jev is given the situation, the boxes passed with their answers and the box, never the drawing's title or where a branch leads, and chooses the true answer to the box, and at the end it chooses the expected outcome that the boxes after the last branch state, or none.

Flowcharts, 2026-12-11, USD 0.036 over every run: all 5 questions draw a flowchart after the answer's first sentence, in 12 to 30 seconds, and 17 of the 21 situations reach their expected outcome through the latest drawings. Walked under three wordings of the branch question, the scorer routes 21, 20 and 21 of the 21 situations through the written flowcharts and agrees with itself on all 21 situations of the drawings. Given the drawing's title, Jev answered the drawing's own question instead of the box's: asked whether a road worker struck by a car was hurt by medical treatment, it answered yes at 0.71 with the title and no at 0.98 without it. The 4 situations that miss meet a question no situation's facts answer: a specified injury the drawing does not define, which a sprain and a cut hand are judged to be, and whether a removal is necessary; one drawing also has no branch for a planned break in a quiet space.

Effort, 2026-12-11, USD 0.043, the injury and removal questions three times each: written by the answer model at high effort, the flowcharts route 24 of 27 situations at a median of 19.0 seconds an answer, against 17 of 27 at 16.5 seconds at medium. At high, two of three injury flowcharts say what a specified injury is and include recording an injury of more than three days, and two of three removal flowcharts end in telling parents the same day, against one of three at medium. The visual agent alone, given the same two briefs three times each, routes 19 of 27 at high and 16 of 27 at medium, so the answer's effort, which shapes the brief, matters more than the drawer's, and an answer that draws thinks at the effort Jev scores. Jev scores all 10 questions of the visuals set at medium, 0.71 to 1.37 of 2, so on them its effort and a fixed medium answer alike.

Replayed, 2026-12-13, USD 0.015: each case's latest recorded request drawn by the visual agent alone three times, all 15 drawings are flowcharts and route 45 of the 63 situations walked through them, missing on the questions above that no situation's facts answer.

On requests drawn by the visual agent alone, medium reasoning effort gave 45 of 50 allowed forms with a p90 of 12 seconds, high gave 48 of 50 at a p90 of 23 seconds with more corrections, and xhigh and max did no better in more time. A model call's time follows the text it writes, about 7 seconds a thousand tokens, rather than its prompt, and calls that timed out had stalled without writing. Requests of a count and a share drew two charts, one for each measure, in all 10 tries. The visual agent alone drew an allowed form for almost every request while whole answers did for fewer, so whole answers' misses came from what the answer queries and asks for. A question about every one of 152 local authorities, asked three times, was answered each time with a scatter of them all and the one exception named.

A query that names only a trend's first and last year is answered with a note of the years between. With a trend's first query fixed to its two end years, 7 of 8 answers fetched and drew all five years, at 3.0 queries and 23 seconds an answer; without the note none of 4 did, at 2.3 queries and 23 seconds.

Flowchart drawing: the visual agent names a decision's boxes and branches through `draw_flowchart`, the server checks the graph, and the web draws it with Mermaid's ELK layout. On 5 graphs the agent wrote, of 5 to 10 boxes, Mermaid drew no two branches on one line and no label on a box, with one crossing in one graph, at 296 to 394 px wide; four keep 12 px text on a phone and the widest shrinks to 9.9 px. `tests/flowchart.spec.ts` checks at 1440 px light and 390 px dark that every box and branch label is drawn, no two connectors share a line, outcomes carry the app's primary colour, the drawing fits the answer column and screen readers read the branches as a list. Labels carry no length limit, as the model cannot count characters, and Mermaid wraps them inside their boxes.

Rendered: `visual-report.spec.ts` draws each visual of a report in the chat page at 1440 px light and 390 px dark and measures the text its drawing cuts, the content scrolled out of sight and any column name shown. On 2026-12-09, 49 visuals cut no label, lost no text outside their drawing and showed or read out no column name, and each value printed as its source writes it, 4.0 included; two calculator formulas and one wide table scroll sideways on a phone. A chart's wrapped labels are measured at the 12 px they are drawn in, as `chart.spec.ts` holds with an axis title that fits one line at 12 px and would wrap at the page's 16 px.

Open:
- A decision drawn as a flowchart can still ask whether a removal is necessary or proportional, which no situation's facts answer, at either effort.
- A zero the source writes for a group with nothing to count, such as City of London's secondary schools, is drawn as a point at zero.
- A query returns at most 300 rows, beyond which a chart's dots merge on a phone, and one that finds more is answered in prose.
- A question about several items whose largest difference lies in one may be drawn as that one's figures alone.
- A question about periods the data lacks, such as months, may be answered with a chart of the periods it has.

### Worksheet structure

`evaluation/check_tables.py` reads the 10 tables of `table_cases.json` from the corpus's four workbooks with the app's own parsing and specification read, and scores the rows as they are stored: the table holding the case's cell, its row count, column types, periods and parents, labels shared or told apart, each listed row's kind, group, unit and plain labels, and listed cells' values. Every expected value and total was read from the workbook's cells, each total checked as the exact sum of its parts.

Search reads each distinct value of a label column the specification types as running text; on the recorded readings of the corpus workbooks, that type matched a mean of 40 or more characters in 73 of 78 label columns, and the 5 others are long industry names typed as names. A value column holds a number in its data rows, so code refuses one that holds none, codes included that read as missing-value marks, such as section ranges or footnote letters; the recorded readings of the pupil absence and RIDDOR workbooks hold no such column. The prompt states a missing value's mark, a measure and a table's caveats by their concepts, naming no mark, quantity or caveat from the corpus; one live pass of the 10 cases at high effort, 2026-12-13, USD 0.02, met every expectation, every worksheet reading at its first answer, the RIDDOR worksheets holding [x], [z] and [u] in their value columns included, and Table 9's description named the year its combined enrolment header gives against its title's. Latest result, 2026-12-12: the answers of an indexing of the pupil absence workbook at high effort, with the check for headings that reach no row, met every expectation of its 5 cases, and no worksheet left a heading over rows of its own unread; 16 of its 17 worksheets read at their first answer and Table 8 at its correction, its first answer having left out the headings of its two sections, in at most 107 seconds a call. An indexing at high effort without the check met 4 of them, Table 8 naming no section over rows 28 and 56, and two at low effort met all 5 and 3 of them. The 5 cases of the RIDDOR workbooks met every expectation from recorded answers at low effort, those recorded before group levels read with every group at level 1. At the high effort the `specify` alias sets, the 5 cases of the RIDDOR workbooks met every expectation from the answers of their indexings, every worksheet reading at its first answer. The answers of two live passes over the pupil absence workbook's 17 worksheets read all 17 through the current checks, Table 2.3 in both by code starting its range at the section headings left of its labels, which every answer left outside it. Table 2.3 has no case. Reasoning effort, 2026-12-12, on 20 live runs of a worksheet at each effort: the rows of each section of Table 2.3 carried both the section's heading and the heading inside it in 19 readings at high, 14 at medium and 6 at low, and Table 8 met every expectation of its case in 18 readings at high and 9 at medium, the readings that missed leaving out section headings, and one at medium writing its header's period with words the header lacks. High calls averaged about 8,000 output tokens and USD 0.002, at most 10,583 tokens in 136 seconds. On Table 2.3, medium read it as one table in all 20 readings and low in 12, both named the group of pupils in its columns' labels in all 20. No answer at either effort gave a group as a period; 2 of 21 answers at medium and 17 of 24 at low gave its columns the year its title names, which no header names, and 9 readings at medium and 7 at low named the marks that end its headings. Medium calls averaged 3,400 output tokens in 69 seconds, at most 90, and USD 0.001, against 1,600 tokens in 27 seconds and USD 0.0005 at low. Its stored reading names both headings over the rows of each section. Code refuses a reading in which a heading with rows of its own below it reaches no stored row, sending it back for its one correction; on 20 live runs at high effort of each of Tables 8, 2.3 and 2.1, with their failed runs' answers read again under the code that places a role's text and a mark in the one column holding it, all 60 read, all 20 of Table 8 met every expectation of its case, all 20 of Table 2.3 carried both headings over each section's rows, and the check sent 7 first answers back, whose corrections all read, one only by that placement. A worksheet whose correction still fails a check fails its workbook's indexing, so how often a whole workbook reads is measured by indexing it. Table 8 of the pupil absence workbook is specified, in most answers, as blocks of different kinds of quantity under its one header, which code joins into one table with each block's kind; the corrections that answer so leave out the total and group roles of the lower blocks, so a table read from them stores row 24 as data and names the rows of its sections without the section heading above them.

A worksheet whose compact view passes 200,000 characters is refused rather than read in parts, which bounds one call at about 50,000 input tokens; the corpus's largest view, of Table 9 in the pupil absence workbook, holds 21,885 characters.

### Worksheet totals

A row of a worksheet can hold the total of others without any mark that says so, and a sum over both counts a thing twice. The specification marks the total rows the model reads as totals, and code marks as totals the rows of a column's one label whose counts or amounts exact sums prove add up its others, so queries over data rows leave them out. In the 132 table readings recorded from the pupil absence and RIDDOR workbooks, no label that sums prove stayed among the data rows.

Open, as no available library, product or published method solves it:
- A total of rounded percentages, or one its layout alone shows, is left to the specification. [AggreCol](https://openproceedings.org/2022/conf/edbt/paper-44.pdf) finds totals by arithmetic with a tolerance for rounding, at an average F1 of 0.795, only within one row or column, with false matches where zeros are common. [Strudel](https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/PDFs/2021_jiang_structure.pdf) adds a list of total words, at an F1 of 0.36 to 0.83 for total rows. The general agent in [SpreadsheetAgent](https://aclanthology.org/2026.acl-long.86.pdf) solves 38% of SpreadsheetBench.
- The standards leave the mark to the author: [SDMX](https://sdmx.org/wp-content/uploads/SDMX_Guidelines_for_CDCL-1.docx) gives a total its own code, `_T`, and the [EU data guide](https://data.europa.eu/apps/data-visualisation-guide/duplicates-aggregates-and-totals) keeps totals out of the data.
- An answer cannot warn of a total that nothing found. Its citation names the cells it read.

### Facts and entities

The extraction prompt states each kind of entity, the form of a name and a fact's condition by their concepts, naming no entity from any document. On 10 recorded passages of the workplace safety documents, 2026-12-13, USD 0.18 over every run, the entities each passage should yield were written before any run and every output was scored through the app's own check. The 9 passages other than a motor repair risk assessment's table, which met every expectation under each wording, named 35 of 36 expected entities, none of them beginning with a small letter and no part or field of the document as an entity; two runs with the examples taken from documents named 35 and 36 of 36, with 14 and 12 names beginning with a small letter, and kept 152 and 150 entities and 154 and 133 facts, against 147 and 146. The concept wording without the rule for a name's capital letter wrote 168 names with a small first letter in 9 of the 10 passages and took the blank risk assessment template's field labels as entities. An expected entity counted as named when a name or alias held its words, so a longer name holding them, such as a line manager for a manager, counted too, and the facts were counted, not judged.

Open:
- The people a list names as covered by a rule are entities in one run and only in the fact's statement in another, such as the contractors, customers and partners a risk assessment covers.

### Prose answers

`evaluation/run.py` asks the 10 cases of `golden.jsonl`, 3 from school operations and 7 from workplace safety, and terra judges whether an answer states every claim of the case's expected response. An expected response therefore states only the facts its question asks for: no example its source gives with "such as", no fact found only on an optional page and no note on a wrong answer. `--case` runs only the named cases, and each run prints every case's verdicts and the effort its answer was written at. A run asks over the corpus documents already in the app and names each one missing from its space, and only `--reindex` uploads.

Reasoning effort, 2026-12-11, USD 0.26: 6 cases were each answered 3 times at low or high and 3 times at medium, and every answer was read by hand against its key. The 3 cases answered at low were complete in 8 of 9 answers at low and 8 of 9 at medium, and the 3 answered at high in 5 of 9 at high and 7 of 9 at medium. Read as the level nearest its score, Jev sets 2 of the 10 cases low, 2 high and 6 medium, the 4 it sets apart among these 6. Each answer cost about USD 0.003 with a median first token of 5.5 to 6.1 seconds in both arms. Answers at high are longer, and every fact missed at either effort was one item of a list left out.

A query reply that shows values rounded from the table's exact values says so, and a sum or difference worked out in SQL shows the decimals its cells show, so the change from 44.9% to 47.4% is answered as 2.4 percentage points, worked out from 44.94265 and 47.3704. The note names what to do with such values: answers worked the difference out in SQL in 2 of 2 runs with it, 0 of 1 with a note stating only that the values are rounded, and 0 of 2 without a note.

Workbook questions, 2026-12-13, USD 0.029 over both runs: the 3 workbook cases met every check and each answer, read against its key, was complete. The section with the highest fatal injury rate, asked in Indonesian, was ranked in one table of the detailed industry workbook and its non-fatal rate read from another, the fall in construction injuries was answered with the 2012/13 change of reporting threshold from the background worksheet's table of regulations, and the year label question on the pupil absence workbook was answered from the worksheet's passage.

Terra judged 4 of 34 answers incomplete that state every fact in other words, such as "regularly" for "often" or a referral without the word statutory, and none the other way, and judged the same 10 answers differently twice in 2. A verdict is confirmed by reading the answer against its key.

An answer to what something requires, expects or involves states each item its sources give, each with its own action and condition, and applies the facts the user states about their own case as given. The 4 cases that had left an item out or answered a settled case with a condition were each answered 3 times, 2026-12-12, USD 0.047, and every answer was read against its key: 11 of 12 were complete, and the settled case was answered without a condition in 3 of 3.

Open:
- An answer naming the standard that covers a case leaves out the standard's own statement, above the list of what should be happening, in 1 of 3 answers.
- Answers listing a duty's steps also give the steps the duty continues from an earlier stage, which makes them longer than the question needs.

### Search judgments

Jev judges the 40 best passages of a search. On 20 golden-set searches of 41 to 81 passages, judging 40 asked 24% less of Jev and kept 223 of the 229 passages an answer reads, every expected source among them; the 6 it left out, read by hand, were off the question's subject.

### Routing decisions

`evaluation/check_decisions.py --set routing` asks Jev the 8 questions of one analysis, as the app asks them, for 5 messages per decision, each message scored on its own decision: scope, safety, language, intent, reasoning effort, following the visual shown, expecting a visual and searching as written. Each set holds both answers of a yes-or-no decision and the hard edges of its line, such as a document quoting an instruction to ignore instructions, a saved language preference, a message mixing two languages, a request to search further after an unanswered question, a question about a drawn value and a short follow-up. `--decision` runs only the named sets, and a change to a decision's input reruns its whole set. `--set merge` asks 5 pairs of entity names, two the same and three alike but different.

Latest result, 2026-12-11, USD 0.024 over every run: 39 of the 40 messages decided as labelled, the one apart a decision whose outcome turns on conditions, read as medium effort. A yes-or-no question about what is allowed in general is judged to answer better as a visual at 0.59, a case the message describes by its own facts at 0.23 and a question about a table's labels at 0.12; asked the same, the 5 flowchart questions score 0.60 to 0.91 and the 10 prose questions 0.30 or less, a ranking of ten places medium effort, requests for the documents on a subject the catalog intent at 0.94 in English and 0.95 in Indonesian, and other data after a chart its own topic at 0.09.

With each question's options reversed, the 320 answers of the 40 messages moved by 0.018 on average and 14 of them by more than 0.10, and 39 of the 40 labelled decisions held. Reasoning effort moved most, 0.070 on average and up to 0.20, and changed in 5 messages labelled for other decisions, where its options lie close together. Expecting a visual changed in 3 messages lying 0.32 to 0.44, on either side of the 0.40 line, and "How do you decide when to show me a chart instead of text?" fell from 0.83 to 0.73 sure of its intent, under the 0.80 that intent needs. The 40 labelled decisions score 0.013 by Brier score, a set too small to estimate calibration from.

Reasoning effort is asked as an ordered score, low to high, and read as the level nearest it. With its levels reversed, its answers moved by 0.051 on average and changed level in 2 of the 40 messages, against 0.070 and 5 as a choice, while the other 280 answers moved by 0.008. Restating the levels as one count of dependent reasoning steps moved them by 0.080 and was left out.

`check_decisions.py --set merge` asks Jev whether each of 5 pairs of names names one thing, as indexing asks it, with the identity keys their names give: a pair that shares a key merges at 0.5 or more and any other at 0.95 or more. The pairs are an acronym and its full name, two organizations sharing an acronym, a name and its Indonesian translation, an organization and another whose name extends it, and two kinds of absence. Latest result, 2026-12-13, USD 0.0001: all 5 decided as labelled, the acronym merged at 0.97 and the translation at 0.96, and the shared acronym, the extended name and the two absences kept apart at 0.07, 0.13 and 0.36. Pairs are judged 40 to a call, and changing one pair of the call moved the others by up to 0.12.

Open:
- Reasoning effort still depends on the order of its levels, six times the movement of the other answers.
- A decision whose outcome turns on conditions, labelled high effort, scores 1.36 of 2, high the likeliest level at 0.49, and is read as medium.
- "How do you decide when to show me a chart instead of text?" asks about the assistant rather than the documents, which no intent names, and its intent is 0.73 to 0.83 sure, around the 0.80 that intent needs.
- The saved preference for Indonesian under an English question is judged Indonesian 0.63 sure, against 0.85 and more for an explicit request.
