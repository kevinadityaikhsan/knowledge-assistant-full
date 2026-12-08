# Validation

What each feature promises its reader, what checks that promise, and what is not measured yet. A feature counts as done once its entry here names checks that hold its promise. A change to a feature updates its entry in the same change.

## How a feature is validated

1. **Promise.** One sentence of what a reader can rely on, such as "a cited page opens with the sentences that prove the claim marked".
2. **Expected results first.** Before a measurement runs, the expected result for each development case is written down. Cases held out for evaluation never inform a choice and only measure the final one.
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
| Worksheet tables | A workbook's tables keep their types, units, hidden rows and displayed text | `test_tables.py`, `test_table_types.py`, `test_numbers.py` | Tested | |
| Summaries | A summary states what a document covers in its own language | `test_prompt_contracts.py` | Unmeasured | A labelled check of faithfulness |
| Suggested questions | Each question is answered in full from its document, in the language it is asked in, and its English and Indonesian ask the same open question | `test_questions.py`, `evaluation/check_suggestions.py` (paid) | Measured | See [Suggested questions](#suggested-questions) |

### Answering

| Feature | Promise | Checks | Status | Open |
|---|---|---|---|---|
| Routing decisions | Jev keeps an answer in scope, in the language its message asks for or is written in, at the right effort and intent, expects a visual where one answers better than sentences, and refuses unsafe requests | `test_chat_decisions.py`, `test_decisions.py`, `test_guard.py`, `evaluation/decision_cases.json` (31 cases) with `check_decisions.py` (paid) | Measured | See [Routing decisions](#routing-decisions) |
| Suggestion language | Every suggested question, those offered after an answer included, comes in the language the reader sets | `test_questions.py`, `account-feedback.spec.ts` | Tested | |
| Answers and citations | An answer states only what its sources say and cites the page or cells, and its trace names any number its evidence lacks | `test_citations.py`, `test_retrieval_fusion.py`, `test_numbers.py`, `test_grounding.py`, `evaluation/golden.jsonl` (21 cases) with `run.py` (paid) | Tested | The golden set is small, and its latest result is not recorded here |
| Proof highlighting | A cited page opens with the sentences that state the claim marked | `test_proof.py`, `citations-scroll.spec.ts` | Tested | The 22 labelled sentence cases used to choose Jev at 0.5 are not in this repository |
| Worksheet citations | A worksheet citation names its worksheet and the cells the answer read as Excel ranges, each copied with its sheet name for Go To, beside the original download | `test_cited_cells.py`, `test_tables.py`, `format.spec.ts`, `citations-scroll.spec.ts` | Tested | The cells are the rows and output columns a query read, not which of them the claim states; a join or a read over 100 rows names only the table's range |
| Source numbers | An answer's sources read 1, 2, … in the order it cites them, everywhere they show | `citations-scroll.spec.ts`, `test_visual_answers.py` | Tested | |
| Coverage and gaps | Each answer is judged full, partial or none, and only missing knowledge becomes a gap | `test_insight_usage.py` | Unmeasured | A labelled check of coverage judgements |
| Visual answers | A visual shows the answer's own query values at their source's decimals and in an honest form, with no number its evidence lacks, between the answer's first sentence and its details | `test_surfaces.py`, `test_sizing.py`, `test_flowchart.py`, `test_visual_answers.py`, `test_numbers.py`, `test_visualizations.py`, `generative-ui.spec.ts`, `visualizations.spec.ts`, `surface-fit.spec.ts`, `svg-drawing.spec.ts`, `chart.spec.ts`, `flowchart.spec.ts`, `evaluation/visual_answers.json` (33 cases) with `check_visual_answers.py` (paid), `evaluation/visual_agent_cases.json` (29 briefs) with `check_visual_agent.py` (paid) | Measured | See [Visual agent](#visual-agent) and [Answers with visuals](#answers-with-visuals) |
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

### Visual agent

`evaluation/check_visual_agent.py` draws 29 labelled briefs from real worksheet tables and passages: 10 development cases the prompt was tuned on, 10 held-out test cases on other worksheets and documents, and the 9 earlier cases as regression. A case passes when it is drawn in a form its label allows, and every drawn surface was also rendered and reviewed at phone width.

Latest result, 2026-12-09, with `gpt-6-luna` at medium reasoning effort and a 90-second call limit with one retry, on the app's catalog: the development, test and regression cases drawn 29 of 29 in one run, each with its first surface and in an allowed form. Earlier runs on 2026-12-08, with the catalog narrowed to the 15 components a surface had used, drew the test cases 20 of 20 in two runs and the regression cases 9 of 9. That narrower guide, a third shorter, drew the development cases 30 of 30 against 28 with the full one, 29 with the first surface against 27 and 28 in an allowed form against 26, over three runs each; the app keeps the full catalog, whose components a visual may need, and its own result is still to be measured. On the development cases medium effort gave 45 of 50 allowed forms with a p90 of 12 seconds; high gave 48 of 50 at a p90 of 23 seconds with more corrections, and xhigh and max did no better in more time. A model call's time follows the text it writes, about 7 seconds a thousand tokens, rather than its prompt, and calls that timed out had stalled without writing.

Flowcharts: the visual agent names a decision's boxes and branches through `draw_flowchart`, the server checks the graph, and the web lays it out with ELK's layered algorithm. On 27 graphs the agent wrote, ELK drew none with two branches on one line, crossing or a label on another branch's line, at a median width of 279 px that keeps 12 px text on a phone. On the three flowchart cases run three times each, all 9 were drawn as flowcharts with the first surface, in 3.6 to 8.1 seconds. Labels carry no length limit, as the model cannot count characters, and the web wraps them inside their boxes. Whole answers with a flowchart are still to be measured.

Open:
- The flowchart cases are three, and their own set of ten development and ten held-out decisions, each scored against a written graph, is still to be built.
- A scatter has no x-axis title, as CopilotKit's chart labels only the value axis.
- A zero the source writes for a group with nothing to count, such as City of London's secondary schools, is drawn as a point at zero.

### Answers with visuals

`evaluation/check_visual_answers.py` asks the questions of `evaluation/visual_answers.json` through the chat graph, with `gpt-6-luna` writing every answer: 10 development cases, 10 held-out test cases and the 13 earlier cases as regression, a follow-up after the answer it follows.

Latest result, 2026-12-09, one run of every set, each case scored for the items and periods its visual must hold, the order it asks for and any sentence written twice: the test cases 10 of 10 with a visual exactly when one was expected, in an allowed form, after the answer's sentence and with their facts, one of them writing a sentence twice. The regression cases 13 of 13 for the visual and its place and 12 in an allowed form: 02-breakdown shows special schools' overall absence without its authorised and unauthorised parts, which 03-as-table, its follow-up, carries into its table. Of the development cases, the five-year trend queries its first and last year alone, and the RIDDOR flowchart was refused twice, once for writing 8:30 where the source writes 8.30 and once for a step with two next boxes.

Rendered, 2026-12-09: the 49 visuals of that run and the visual agent's, drawn in the app at 1440 and 390 px, cut no label, lose no text outside their drawing, show or read out no column name and draw no two flowchart branches on one line, and each value prints as its source writes it, 4.0 included. Two calculator formulas and one wide table scroll sideways on a phone.

Open:
- "Show only special schools and sort largest first", after a chart by school type, is answered with special schools' overall rate where the case expects its authorised and unauthorised parts, and the table that follows inherits it.
- A question about periods the data lacks, such as months, may be answered with a chart of the periods it has.

### Routing decisions

`evaluation/check_decisions.py` asks Jev the 31 labelled chat cases and 6 entity merges. Three cases cover the answer language: an explicit request for English in Indonesian, an explicit request for Indonesian in English, and an Indonesian question quoting an English term. Six cover whether a visual is expected: a calculator asked for in English and in Indonesian, a trend, one figure, one figure worked out from numbers the message gives, and a formula.

Latest result, 2026-12-07, three runs with the same decisions in each, USD 0.0018 a run: the three language cases and the six visual cases right, merges without errors, and 21 of the 22 other cases accepted with their labels.

Open:
- "What should parents do when a child is unexpectedly absent?" is labelled `low` effort and judged `high` (0.64 to 0.68).
- "Dokumen apa saja yang tersedia tentang kehadiran sekolah?" has an intent below 0.80 sure and goes to the Luna fallback.
- The Indonesian question quoting an English term is judged Indonesian only 0.54 to 0.58 sure, against 0.70 and more for an explicit request.
