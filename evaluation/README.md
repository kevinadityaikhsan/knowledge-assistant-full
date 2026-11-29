# Public document corpus

`corpus.json` records source URLs, editions, licenses, SHA-256 checksums, file sizes and physical page counts. The seven originals total 122 converted pages. They are uploaded without answer keys.

| Space | Sources | Purpose |
|---|---|---|
| School operations - England | Department for Education attendance responsibilities, behaviour guidance, medical guidance and DOCX templates; 2018/19 absence statistics in PDF/XLSX | Responsibilities, exceptions, forms, cross-document answers and comparisons |
| Public financial reports | UMC annual report 2019, printed page 24, distributed by TAT-DQA through T2-RAGBench | Numerical reasoning and charts grounded in a real report table |

School files retain Crown copyright and are used under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/), subject to its exclusions for logos and third-party material. The [DfE medical collection](https://www.gov.uk/government/publications/supporting-pupils-at-school-with-medical-conditions--3), [attendance guidance](https://www.gov.uk/government/publications/working-together-to-improve-school-attendance) and [2018/19 absence release](https://www.gov.uk/government/statistics/pupil-absence-in-schools-in-england-2018-to-2019) identify the publishers and editions. Statistics from 2018/19 and guidance from later years serve different purposes; answers must preserve those dates.

The financial excerpt is attributed to United Microelectronics Corporation and to Zhu et al., *Towards Complex Document Understanding by Discrete Reasoning* (ACM Multimedia 2022). [TAT-DQA](https://github.com/NExTplusplus/TAT-DQA#license) and [T2-RAGBench](https://huggingface.co/datasets/G4KMU/t2-ragbench) declare CC BY 4.0 for their datasets; underlying report assets retain their own rights. The excerpt is unchanged and contains one physical page, corresponding to printed page 24. Cases with `dataset_id` retain the T2 question identifier; other questions are source-based evaluation cases.

`golden.jsonl` checks answers and cited evidence; `kg_golden.json` checks graph facts and identity; `decision_cases.json` checks routing; `visualization_cases.json` checks visual generation and edits. Answer cases distinguish required `sources` from `optional_sources`, which permit supported context without requiring citations in an abstention. Spreadsheet sources include a worksheet name and cached cell values, verified by `check_documents.py`. Expected answers use the displayed precision and distinguish percentages, percentage-point differences, zero and unrecorded values. Conflicting source labels remain explicit.

Citation pages are one-based physical pages of the uploaded PDF. DOCX converts to 14 pages and XLSX to 18 pages using the Compose Gotenberg configuration. Recheck these mappings when changing conversion settings. Native spreadsheets supply row evidence and source-cell citations; the converted PDF is a preview. Worksheet/page counts must agree. Formulas use cached results without recalculation, and missing/error values cannot be silently treated as zero. Complete-range calculations read the original workbook rather than a retrieved sample.

Run `uv run evaluation/check_documents.py` for offline integrity checks. `run.py` creates missing named spaces through the admin API and indexes missing originals before evaluation; it and `kg_eval.py` make paid model calls. Estimate the selected indexing and judge workload before running them. Model familiarity with public sources is not evidence of retrieval quality: inspect page support, unrelated follow-ups and unsupported-question abstention as well as answer accuracy.

Cell-labelled cases require the correct worksheet and coverage of every expected cell across returned citation ranges, in addition to document/page agreement.

## Visual answers

`visual_answers.json` defines the visual-answer review cases and their expected forms, focus, facts and source cells. Follow-ups run in the same chat as their preceding questions. Branching conversations replay the preceding questions in a fresh chat.

Run `node apps/web/scripts/evaluate-visualizations.mjs --live --baseline` against the baseline stack with the public corpus already indexed. Use `--case=absence-breakdown` to select a case and include its conversation context. The run uses a dedicated chat account with a USD 1 daily limit and the evaluation gateway key for screenshot judging. It deletes the evaluation chats and deactivates the account when it exits.

Each run writes `review.html`, both viewport screenshots and `result.json` under `.work/visualization-evaluation/`. The review page accepts your rubric scores in the browser. The JSON records saved answers, visual state when available, layout and evidence findings, answer-model turns from the stream, latency, tokens and cost. Number matching uses available citation snippets and saved figure values, so a missing match calls for review against the source.

Run `node --test apps/web/scripts/visual-answer-report.test.mjs` for offline checks of the reports and evidence comparisons.
