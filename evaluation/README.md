# Public document corpus

`corpus.json` records source URLs, editions, licenses, SHA-256 checksums, file sizes and physical page counts. The 23 originals total 280 converted pages. They are uploaded without answer keys.

| Space | Sources | Purpose |
|---|---|---|
| School operations - England | Department for Education attendance responsibilities, behaviour guidance, medical guidance and DOCX templates; 2018/19 absence statistics in PDF/XLSX | Responsibilities, exceptions, forms, cross-document answers and comparisons |
| Workplace health and safety - Great Britain | Health and Safety Executive guides on managing health and safety, RIDDOR reporting, first aid and work-related stress; a policy template, an example policy, a DOCX risk assessment template and six example risk assessments; 2026 summary statistics in PDF and RIDDOR injury tables to 2025/26 in XLSX | Duties, deadlines, comparisons across workplaces and charts over long injury series |

School and health and safety files retain Crown copyright and are used under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/), subject to its exclusions for logos and third-party material. The [DfE medical collection](https://www.gov.uk/government/publications/supporting-pupils-at-school-with-medical-conditions--3), [attendance guidance](https://www.gov.uk/government/publications/working-together-to-improve-school-attendance) and [2018/19 absence release](https://www.gov.uk/government/statistics/pupil-absence-in-schools-in-england-2018-to-2019) identify the publishers and editions. Statistics from 2018/19 and guidance from later years serve different purposes; answers must preserve those dates.

The [HSE copyright statement](https://www.hse.gov.uk/help/copyright.htm) places its publications under that licence, and INDG430 also prints its own notice that excludes advertising, endorsement and commercial use. The [RIDDOR tables](https://www.hse.gov.uk/statistics/tables/index.htm) mark 2025/26 as provisional; answers keep that label.

`golden.jsonl` checks answers and cited evidence; `kg_golden.json` checks graph facts and identity; `decision_cases.json` checks routing; `visual_answers.json` checks visual answers and their follow-ups; `check_suggestions.py` checks the documents' suggested questions against their own answers. Answer cases distinguish required `sources` from `optional_sources`, which permit supported context without requiring citations in an abstention. Spreadsheet sources include a worksheet name and cached cell values, verified by `check_documents.py`. Expected answers use the displayed precision and distinguish percentages, percentage-point differences, zero and unrecorded values. Conflicting source labels remain explicit.

Citation pages are one-based physical pages of the uploaded PDF, and a spreadsheet's pages are its worksheets in workbook order. DOCX page counts in `corpus.json` come from the Compose Gotenberg configuration; recheck them when changing conversion settings. Spreadsheets are never converted, and their native cells supply row evidence and source-cell citations. Formulas use cached results without recalculation, and missing/error values cannot be silently treated as zero. Complete-range calculations read the original workbook rather than a retrieved sample.

Run `uv run evaluation/check_documents.py` for offline integrity checks. `run.py` creates missing named spaces through the admin API and indexes missing originals before evaluation; it and `kg_eval.py` make paid model calls. Estimate the selected indexing and judge workload before running them. Model familiarity with public sources is not evidence of retrieval quality: inspect page support, unrelated follow-ups and unsupported-question abstention as well as answer accuracy.

Cell-labelled cases require the correct worksheet and coverage of every expected cell across returned citation ranges, in addition to document/page agreement.
