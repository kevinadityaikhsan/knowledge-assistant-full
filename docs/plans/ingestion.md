# Plan: document ingestion, edition history and workbook discovery

PDF-like and Word-like documents are converted to PDF by Gotenberg and transcribed page by page by OCR. Excel-like files are read from their original cells into DuckDB tables. On those two routes, this plan adds:
- clauses and tables kept whole across page breaks;
- review of a new edition's changes before it is published, with an auditable history;
- an indexed discovery layer for workbook tables;
- the throughput to index a company's documents;
- more of the workbook formats companies use.

[visualization.md](visualization.md) plans grounded figures and the capability module. It also delivers, ahead of the figures that use them, four pieces of evidence work:
- the Word revision check at upload;
- one table per region of a sheet, keyed by region through passages, tables and edition comparison;
- company number formats;
- separate row and column visibility.

## 1. Clauses and tables across pages

Chunks are cut per page ([chunking.py](../../apps/api/src/knowledge_assistant/indexing/chunking.py)).
- **Page furniture.** Lines repeated at the top or bottom of three or more pages, compared with digits masked, are page furniture. They stay out of chunk text and the edition comparison, so joins and differences look past them. A footnote belongs to its page and stays.
- **Joins.** A page's last unit joins the next page's first when the transcription marks a cut-off sentence. It also joins when the next page opens with rows that continue the same table: the same columns, and either no header row of their own or the same header repeated.
- **Page offsets.** A joined chunk records where each page begins. A clause then cites the page it starts on, and the edition differ gives each sentence its own page, where `sentences()` in [changes.py](../../apps/api/src/knowledge_assistant/indexing/changes.py) gives every sentence its chunk's first page today.
- **Tests:**
  - a clause and a table continued across a break;
  - unrelated tables on successive pages, which stay apart;
  - a repeated header and footer;
  - a footnote unique to its page.

## 2. Edition review and history

A file with the same name as an indexed document is a new edition of it. Today it is approved once and indexed in full. It is then compared with the previous edition near the end of indexing and published, and the previous edition's passages and files are removed.

**States of a new edition:**
1. `pending_review` until the first approval. For an admin's own upload, confirming the replacement in the upload dialog is the first approval.
2. `queued` and `processing` while it is prepared: transcribed and chunked, or read into cells and tables, then compared with the active edition.
3. `prepared`, waiting for the review of its changes on the document page.
4. `queued` and `processing` again after the publish approval: extraction, graph building and publication. The previous edition is then archived.
5. `indexed`, or `rejected` when the reviewer declines at step 3, which discards the prepared edition and keeps the active one.

**Rules:**
- Each approval records the active edition its comparison used. If another edition publishes first, the prepared edition is compared again and waits for a new review.
- The unique index `one_indexing_version` ([mongo.py](../../apps/api/src/knowledge_assistant/clients/mongo.py)) covers `prepared` as well, so one edition per name is in flight.
- A document with no earlier edition keeps today's flow.

**History.**
- Replacing an edition keeps its files, and deleting the document removes every edition's.
- Every format's upload is kept. Spreadsheet originals stay downloadable as today, and the others are kept for the record.
- `PDF_STATUSES` in [documents/service.py](../../apps/api/src/knowledge_assistant/documents/service.py) gains `replaced`, and the citation card offers a replaced workbook's original as well. Archived editions open for readers who can open the active edition, and stay out of retrieval.
- Each edition stores, as a storage artifact, the full computed difference from its predecessor: every differing passage, unclipped, with its page in both editions.
- Beside it, the edition stores the reviewed list of meaningful changes: the model's one-sentence summaries, with quotations checked in code. It also stores a coverage record:
  - whether the review read every differing passage;
  - whether the tables were compared, cut, not applicable, unavailable or failed.
- The status history records who uploaded each edition, and who approved each step and when.
- The document page lists the editions newest first, each with its changes.

**Prerequisites:**
- the shared markup rule and region-keyed table comparison from [visualization.md](visualization.md), so that an operator change such as "10%" to "> 10%" reaches the comparison and each table region is compared with its own;
- three table-comparison fixes: a row becomes a year header only when it reads as a header rather than as data, merged and partial year rows count as year headers in both versions alike, and the closing "more changes" item keeps page order and counts only real changes;
- stage outputs stored between steps (section 4), so publishing reuses the prepared transcription.

**Required cases:**
- a deleted clause from a different page of the old edition;
- more differing passages than the review reads, and a coverage record that states it;
- a table moved within its sheet in a new edition, with one value changed, so only that region reports a change;
- a failed table comparison;
- two approvals racing, a retried publication, and a rejected prepared edition;
- an edition published while another waits as `prepared`;
- an archived edition opened by an authorized reader, and refused once access is revoked.

**"What changed" in chat.** It answers from the stored changes of an active edition in the room's scope. It cites the active edition's pages, and opens the archived edition's page for the previous wording. A choice in the Jev analysis routes to it.

## 3. Workbook discovery

The table agent works in three steps ([agent.py](../../apps/api/src/knowledge_assistant/tables/queries.py)). It reads short briefs of at most six candidate tables, describes the tables it chooses, and queries them with SQL.

To find the candidates, every question loads every table card in scope from the document records, embeddings included, and ranks them in Python. Past 100 workbooks, table questions answer from passages alone.

**Cards in Neo4j, as the discovery layer:**
- **Card nodes.** Each table region's card is a node beside its document's chunks. Node properties are primitives and arrays, so the node holds only searchable fields and IDs: the title, worksheet, header text, row labels, group names and embedding, and the document, space and region IDs.
- **Full cards.** The full card is a row of a `_cards` table in the workbook's DuckDB file, read for the chosen tables, so MongoDB holds no cards.
- **Indexes and scope.**
  - A vector index and a full-text index cover the cards. Space and document scope apply inside each lookup, before its limit.
  - The chunk full-text query applies its limit before the space filter today (`FULLTEXT_QUERY` in [search.py](../../apps/api/src/knowledge_assistant/retrieval/search.py)), and the same rule fixes it.
- **Candidates.** A question runs one bounded lookup. `names()`, `mentions()` and cosine similarity re-rank its candidates as today, so exact row-label lookups keep matching, and the top candidates become the briefs. The same lookup tells the table routing when a question names a stored row label.
- **Lifecycle.**
  - Card nodes are written inactive while the document indexes.
  - `set_searchable()` and `remove_document()` in [graph_store.py](../../apps/api/src/knowledge_assistant/knowledge/graph_store.py) cover them.
  - Graph rebuilds replace facts and mentions only (`replace_knowledge()`), so cards survive them.
- **Queries.** DescribeTable reads a chosen card, and RunSql opens only the chosen workbooks' DuckDB files.
- **Budgets.** The candidates, card bytes, model input and workbook bytes fetched are each measured separately. A query fetches its whole workbook database, which splits per table if the measurements call for it.

The model's context stays bounded by the briefs, one card per DescribeTable call and the query results, however many workbooks a space holds.

**Gate:**
- The target table in the 200th workbook is found when one lookup's limit of stronger matches sits outside the room.
- A rare row label in a wide workbook is found.
- A similarly named table in another space stays out of the candidates.
- A workbook whose cards passed 16 MiB indexes.
- Publishing, withdrawing and rebuilding keep exactly the eligible cards.
- The measured budgets hold as the corpus grows.

## 4. Throughput

- **Stage outputs reused.**
  - Each stage's output is stored with the document's artifacts, keyed by a hash of the exact request that produced it: input, context, model and prompt revision.
  - A retry, and the publish step after preparation, reuse every completed unit, which is a unit whose output is stored.
  - The summary is part of each extraction request (`context()` in [knowledge.py](../../apps/api/src/knowledge_assistant/indexing/knowledge.py)), so it is reused with them.
  - A call the provider accepted without a stored output has an unknown outcome. It is recorded, and counts against the retry budget.
- **Chat first on the encoder.**
  - The embedding service serves chat, indexing and Mem0 from one queue of eight places ([main.py](../../apps/embedding/main.py)). Query requests go first and keep reserved places.
  - The encoder serves a waiting query between the texts of a running document request. A query therefore waits for at most one text, and document requests progress whenever no query waits.
  - Encoding texts of similar length together, and a GPU host for deployment, are measured on the corpus.
- **Fenced workers.**
  - Each claim carries an ownership token, and heartbeat, stage and graph writes from an older token are refused ([worker.py](../../apps/api/src/knowledge_assistant/worker.py)).
  - Graph data carries its attempt, and publishing activates only the current attempt's data.
  - More workers then run, with claims rotating across spaces so that one bulk upload leaves room for others. Concurrent model calls across workers stay within the provider's rate limits.
- **Entity merging.** In-document pairs are scored with matrix products in blocks, each keeping its groups' nearest neighbours, so memory stays bounded. NumPy is declared as a dependency, and the space lookups run as one batched query ([resolve.py](../../apps/api/src/knowledge_assistant/indexing/resolve.py)).
- **Conflict coverage.** Candidate pairs are ordered by similarity, and the document records when the pair limit cut the list ([conflicts.py](../../apps/api/src/knowledge_assistant/indexing/conflicts.py)).
- **Extraction model.**
  - Knowledge extraction is the largest indexing cost.
  - Before a large ingestion, the evaluation corpus is indexed once per extraction configuration, each into its own evaluation spaces, with each run's indexing usage recorded.
  - [kg_eval.py](../../evaluation/kg_eval.py) gains a space selector, and scores each graph with the same gold set and judge. Scoring one graph twice measures only the judge.
  - The `extract` alias and its price in [pricing.py](../../apps/api/src/knowledge_assistant/usage/pricing.py) change together if fact recall, grounded precision, merges and cross-document links hold.
- **Limits.**
  - Office files and images are converted by Gotenberg inside the upload request, and PDFs skip conversion.
  - Raising the page limit for converted formats first moves their conversion to the worker, with a visible state for a conversion that fails. A higher size limit streams uploads to storage.
  - The limits rise once stage outputs are reused and workers are fenced.

## 5. Workbook formats

The reader keeps raw values with their displayed text. It marks hidden sheets, rows and columns, and uncached formulas. It detects `,`, `;` and tab delimiters, and guards expanded size and cell counts. Regions, number formats and visibility are in [visualization.md](visualization.md). On top of those:
- **Uncached formulas.** An uncached formula is a missing value in SQL tables and figures, and the card notes its column.
- **Chart sheets.** Preview pages map to sheets in workbook order. Worksheets are read from their cells, and chart-sheet pages go through OCR as passages. The mapping is tested with hidden, empty and chart sheets in one workbook.
- **CSV encoding and decimals.**
  - A CSV that does not decode as UTF-8 is read as cp1252, and the document records it.
  - A column's decimal commas parse when its values are unambiguous. Otherwise the column stays text, and its card states the limit.
  - Both are verified against the source values.
- **`.tsv` and `.xlsm`.** `.tsv` goes through the CSV reader. `.xlsm` is read as static values, once the preview conversion is checked to run no macro.
- **Large text sheets.** Each passage of a text-like sheet repeats the sheet's opening rows and footnotes (`_chunk()` in [spreadsheets.py](../../apps/api/src/knowledge_assistant/documents/spreadsheets.py)). Indexing declares an encoder budget per document, and a lighter repeated context is measured before any limit rises.

## 6. One acceptance test across formats

- **The test.** One allowance schedule appears in a PDF, a Word file and a workbook. The question asks which amount applies, to whom, for which period and under what exception. Each format gives the same supported answer, with a citation the reader can open.
- **Controls:**
  - a scanned copy of the PDF;
  - a Word file with an unaccepted deletion, which upload refuses;
  - a semicolon CSV with decimal commas;
  - an `Rp` accounting format.
- **Fixtures.** The fixtures are synthetic and live with the tests. The table-region, Word-revision and citation fixtures from [visualization.md](visualization.md) join them.
- **Reports.** The test runs before each milestone. It reports citation accuracy, time and cost per format, on held-out documents as well as the synthetic ones.

## 7. Delivery

**I1: the baseline, then whole clauses.**
- *Work:* the acceptance test recorded as the baseline, then page furniture, joins and page offsets.
- *Gate:*
  - A clause and a table continued across pages are each cited with both pages.
  - A clause that starts on the second page cites that page inside a joined chunk.
  - Unrelated tables on successive pages stay apart.

**I2: workbook discovery.**
- *Work:* cards in Neo4j, and scope inside the chunk full-text lookup.
- *Gate:* the gate in section 3.

**I3: throughput.**
- *Work:* stage reuse, encoder priority, fenced workers, entity merging and conflict coverage, then the extraction-model evaluation.
- *Gate:*
  - A worker stopped during extraction resumes without repeating a completed call.
  - Two workers never both publish or delete one document, including a claim that expires during a write.
  - Chat runs during a bulk upload, and its encoder wait stays within a declared budget.
  - Merge time and memory are reported for the largest document.

**I4: edition review and history.**
- *Work:* the states and rules, archived editions, full differences and coverage, the history on the document page, and the "what changed" answer in chat.
- *Gate:* the cases in section 2 pass, and the routing to the "what changed" answer is measured on held-out topic switches.

**I5: workbook formats and limits.**
- *Work:* section 5, with a worksheet context that keeps its title, column summary and whole notes within 6,000 characters and counts toward the evidence limit, then the raised limits.
- *Gate:*
  - The acceptance test passes in every format, and each new behavior has a fixture that fails without it.
  - A 300-page document indexes beside a small upload in another space, with upload latency, worker time and memory recorded.
  - A late failure resumes without repeating completed calls.

Each milestone updates [architecture.md](../architecture.md), the engineering guide's chapters and the Postman collection with the code. Paid runs stay small, and use an evaluation account with its own cost limit.

## 8. Measures

| Area | Method | Pass condition |
|---|---|---|
| Fidelity | The acceptance test and per-format fixtures | The same answer and an openable citation in every format. Clauses continued across pages are whole and cite their own page, and company number formats render as specified. |
| Edition review | Endpoint tests through upload, both approvals, rejection and races | Changes are ready before the second approval. Every edition opens from the history for authorized readers, and coverage is stated whenever a list was cut. |
| Discovery | Corpora of 10, 100 and 200 workbooks across several spaces | Target tables are found beyond 100 workbooks and behind out-of-scope matches. Candidates, card bytes, model input and workbook bytes stay within budget. |
| Throughput | Recorded stage usage per format, with sample counts | Cost and time per page by stage, reused units per retry, chat's encoder wait during indexing, and merge memory. A gain counts when repeated runs show it. |
