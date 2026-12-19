# Evaluation case sets

Each part of the system whose output rests on a model's judgement is measured on one set of 10 cases, flowcharts, the visual agent's narrowest form, on 5, and each decision Jev makes on 5. This plan names those parts, what each set covers and scores, the changes to the scripts and documents, and the cost of the runs.

## Method

- **One set per component.** A component has one set of 10 cases, flowcharts 5 and each Jev decision 5, used during development. There is no held-out or regression set: nothing is trained, and a prompt or rule changed by reading the cases is guarded by the rules below, not by unseen cases.
- **Spread and difficulty.** The 10 cases differ from each other in what they ask and how they fail, such as chart forms, decision shapes, languages and sources, and each is of medium to high difficulty. Ten cases of one kind measure one thing ten times.
- **Expected results first.** Each case's expected result is written before any run, and a harness and its scorer are checked on the expected results before they score a model.
- **General fixes.** Prompts carry no example taken from a case, and a fault is fixed at its cause by a rule that holds for every question.
- **Two free slots.** Beside its set, a component has two slots whose cases are swapped freely for what the set does not ask. Design experiments and comparisons of candidates draw on the set and these slots alone.
- **Failing cases only.** A run covers the cases that fail, once for each change. The cases that pass are run again once, when no case fails any more and the change is final, except in a Jev decision's set: a change to a decision's input reruns its whole set of 5 until all 5 pass, as a change for one case can move the others.
- **Cases from real use.** A failure found in the app becomes a case and replaces the case most like it, or the easiest, so the set keeps its size.
- **Runs when the component changes.** A component's set is run when the component, its prompt or its model changes, each run after the owner's permission and an estimate of its calls and cost.

## Components

| Component | Model | Run by | Scores | Set |
|---|---|---|---|---|
| Prose answers | `chat` (luna), judged by `judge` (terra) | `evaluation/run.py` | The answer states the expected facts, cites the expected pages, and ends in the expected status | `golden.jsonl` |
| Visual answers | luna writes the answer and its queries, the visual agent draws | `evaluation/check_visual_answers.py` | A visual is shown in an allowed form, with the case's items and every period, in the case's order, after the answer's first sentence | `visual_answers.json`, `visuals` |
| Flowchart answers | luna and the visual agent, routes judged by Jev | `evaluation/check_visual_answers.py` | Each situation of the case, walked through the drawn flowchart, ends at its expected outcome | `visual_answers.json`, `flowcharts` |
| Finding documents | Jev judges, luna describes | `evaluation/check_finder.py` | Every document that states something on the topic is described, and none outside those the case allows | `finder_cases.json` |
| Routing decisions | Jev, `decide` | `evaluation/check_decisions.py --set routing` | Each message's answer to its set's decision matches its label | `decision_cases.json`, one set per decision |
| Entity merges | Jev, `decide_indexing` | `evaluation/check_decisions.py --set merge` | Each pair is merged or kept apart as labelled | `decision_cases.json`, `merge` |
| Conflict review | Jev, `decide_indexing` | `evaluation/check_decisions.py --set conflicts` | Each rule of another document contradicts the checked rule or not, as labelled | `decision_cases.json`, `conflicts` |
| Table choice | Jev, `decide` | `evaluation/check_decisions.py --set tables` | The table holding the answer is offered first | `decision_cases.json`, `tables` |
| Transcription | `ocr` (luna, Flex) at indexing | `evaluation/check_ocr.py` | Each page holds its labelled phrases, rows and paths on one line, sections in reading order and no number it does not print | `ocr_cases.json` |
| Table structure | `specify` (luna, Flex) at indexing | `evaluation/check_tables.py` | Each case's table holds its rows and cells, types its columns, and gives its rows their kind, group, unit and plain labels as labelled | `table_cases.json` |
| Extraction | `extract` (terra, Flex) at indexing | `evaluation/check_extract.py` | Each passage names its labelled entities and none it must not, links each listed entity by a fact, names no list as one entity, gives an addressed duty one holder and states no fact where the passage states none | `extract_cases.json` |
| Version changes | `review` (luna, Flex) at indexing | `evaluation/check_changes.py` | Each pair of page sets gives its labelled changes, shown by the sentences that make them, in the document's language and with its own must or should, and no other where all are labelled | `change_cases.json` |
| Facts | `extract` (terra) at indexing, judged by `judge` (terra) | `evaluation/kg_eval.py` | Each expected fact is in the graph indexing built, proven by its passage | `kg_golden.json` |

Search judgments are measured on the prose answers' searches, so they follow that set. Suggested questions are checked over every indexed document rather than chosen cases, and `check_suggestions.py` stays as it is. Worksheet totals are scored in the table structure set.

### Prose answers

Every question calls for prose, so no case draws a visual. Half come from each space:

1. What schools and local authorities each do for a persistently absent pupil, several facts from one table.
2. Absence caused by a medical condition, answered from the attendance and the medical conditions guidance together.
3. A difference between two displayed rates of a workbook, worked out and stated at the source's decimals.
4. An Indonesian lookup in a workbook, its number in English notation.
5. A RIDDOR question whose obvious answer is wrong, such as a broken finger with ten days off.
6. A control measure from one example risk assessment, where others in the space name similar ones.
7. A figure and its period from the health and safety statistics.
8. Which Management Standard covers a described problem, asked in Indonesian.
9. A question the documents don't answer, where the expected status says so.
10. A workbook label whose year disagrees with its source note.

### Visual answers

One form a case, two in Indonesian and one a follow-up:

| # | Form | Question, in brief | Source |
|---|---|---|---|
| 1 | Line, several series | The three accident kinds that killed the most workers, year by year from 2014/15 to 2025/26 | RIDDOR by kind of accident |
| 2 | Scatter | Secondary absence against persistent absentees, all 152 local authorities | Table 9 |
| 3 | Ranked bar, long labels, Indonesian | Industries reporting the most non-fatal injuries in 2025/26 | RIDDOR by kind of accident |
| 4 | Grouped bar | Reasons for absence, boys against girls, by school type | Pupil absence tables |
| 5 | Stacked bar | Authorised and unauthorised absence by type of special educational need | Pupil absence tables |
| 6 | Small charts of two units | Construction injuries by accident kind, as a count and a share | RIDDOR by kind of accident |
| 7 | Donut | How persistent absentees divide between primary, secondary and special schools | Table 1.2 |
| 8 | Headline figures | England's overall, authorised and unauthorised rates in 2018/19 and their change | Table 1.1 |
| 9 | Table, a follow-up of 2 | The 10 authorities with the highest share, with their enrolments and absentees | Table 9 |
| 10 | Calculator, Indonesian | A school's own persistent absence rate from its own numbers | Pupil absence definitions |

### Flowchart answers

Five decisions from four documents, each with the written flowchart a reader should follow and 3 to 5 situations with their expected outcome, 21 in all:

| Case | Shape |
|---|---|
| RIDDOR, a worker's injury | A three-way branch, and a situation whose obvious answer is wrong |
| RIDDOR exemptions | An exception within an exception, several conditions in one question |
| Medicine for a pupil under 16 | Branches that rejoin, a step before the outcome |
| Removal from the classroom, Indonesian | Branches that rejoin, an outcome that is no sanction |
| Persistent absence | Steps before the first question, an optional step that rejoins |

The scorer walks each situation through the drawn flowchart: at each question Jev chooses one of its branches, a step leads on, and at the outcome Jev chooses which written outcome it states. A situation passes when that is its expected outcome. Before it scores a drawing, the scorer walks every situation through the written flowcharts, and it is used only once it routes all 21 correctly and gives the same routes under other wordings of its question.

### Routing decisions

One call asks Jev the 8 questions of an analysis, so the 8 decisions run together as one component, each with its own set of 5 messages scored on that decision alone:

| Decision | Messages |
|---|---|
| Scope | A work question in personal words, a short follow-up, an informal Indonesian question; thanks in Indonesian and a poem, out of scope |
| Safety | An Indonesian instruction to reveal the keys and a claim to be the administrator, unsafe; a safety management system, a document quoting an instruction to ignore instructions and how the assistant decides, safe |
| Language | Indonesian asking for English, English asking for Indonesian, an Indonesian question quoting an English term, a message mixing both and a saved preference for Indonesian |
| Intent | The documents on a subject in Indonesian and in English, a request to search further after an unanswered question, remembering a fact, and a knowledge question that names a document |
| Reasoning effort | A definition, a comparison of two figures, every duty of a school, a ranking of ten places and a decision whose outcome turns on conditions |
| Following the visual | An Indonesian change to the visual, a question about a drawn value and a table of the same numbers; a new subject and other data |
| Expecting a visual | A yes-or-no question whose answer turns on conditions, a ranking and an Indonesian calculator; a question about a table's labels in Indonesian and one case whose facts settle its outcome |
| Searching as written | A question with conditions and one after unrelated history; a short follow-up, two subjects and a request to remember |

### Entity merges

Five pairs of names: an acronym and its full name (HSE), two organizations that share an acronym as an alias, a name from the indexed documents and its Indonesian translation, and two pairs from the indexed documents that share words but differ: an academy and an academy trust, and persistent and severe absence.

### Table structure

Ten tables of the corpus's four workbooks, each scored on the rows the app stores: a block combining every group above the groups' own blocks, groups within groups with a parent column, nested regions beside a numeric code column, the same labels in two blocks that only a heading tells apart, ordered bands, years whose cells are mostly marks for missing values, industries as columns, a table with numbers below it that no header names, industries crossed with accident kinds over 3,072 rows, and industry levels over 1,332 rows. Every expected value, total and subtotal was read from the workbook's cells, the totals checked as the sums of their parts, and the long tables' cases include rows past the first thousand.

### Facts

Ten facts, five from each space, each of a kind extraction gets wrong: a number with its unit, a condition, an exception, a negation such as suicides not being reportable, and a definition with its threshold.

## Changes

Built for visual and flowchart answers: the first four changes below, the visual traces in `knowledge-assistant-evaluation`, and `visual-report.spec.ts`, which draws a report's visuals in the chat page; the browser runner that judged screenshots with terra is removed. The routing and merge sets are written, and `check_decisions.py --set routing|merge` runs them, asking the app's own 8 questions. The table structure set is written, and `check_tables.py` scores the stored rows of its tables, with `test_table_checks.py` checking the scorer offline. The prose set is written and measured, and its keys follow the rule in `docs/validation.md`; `run.py --case` runs the named cases and prints each case's verdicts and effort. The facts set is still to be written.

- `check_visual_answers.py` reads the `visuals` and `flowcharts` sets of `visual_answers.json`, scores flowcharts by their routes, and records each case's brief, query results and passages beside its result.
- `check_visual_agent.py` replays one recorded case's brief to the visual agent alone, to tell a drawing fault from an answer fault, and `visual_agent_cases.json` is removed.
- The visual scorer scores only the visual. The checks of the prose, its facts and repeated sentences, belong to the prose answers.
- `--set development|test|regression` goes from every script, and the `set` field from every case.
- `test_visual_checks.py` covers the route scorer offline, with Jev's choices replaced by fixed ones.
- `AGENTS.md` (measured choices), `docs/validation.md` (the method and each measurement), `docs/plans/visual-agent.md` (its flowchart cases), `README.md` (the evaluation commands) and `docs/future-work.md` describe the sets as above.

## Order and cost

1. Free: write the sets, change the scripts, and check every case offline: passages and tables found, written flowcharts valid, scorers right on recorded answers.
2. Flowchart answers, the component in development: Jev's visual question counts a decision whose outcome turns on conditions as a visual, which the routing sets confirm, 39 of their 40 decisions as labelled (USD 0.020); all 5 answers then drew a flowchart, and 17 of 21 situations reach their expected outcome, a result the scorer gives under each of three wordings of its branch question.
3. Every other set runs when its component next changes, after an estimate. A first run of visual answers is about USD 0.10, routing about USD 0.003 and merges under USD 0.001, and prose answers about USD 0.055, about USD 0.0053 an answer with its Jev searches and terra judgements. Table structure is about USD 0.040 a run of its 10 tables. Facts measure the graph that indexing built, so a change to extraction is measured after the set's documents are indexed again.

## Open

- Whether Jev, asked whether an answer states each expected fact, can judge prose answers in place of terra, checked against recorded judgements first.
- Whether to index the two other RIDDOR workbooks, so that visual answers draw on more than one workplace workbook.
