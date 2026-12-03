# Plan: a knowledge base that gives every answer its complete evidence

An answer is only as good as the evidence placed in front of the model. This plan builds how documents become knowledge and how a question finds it, so that the context for each answer is:
- **complete:** every passage, rule or value the question needs, across all documents in scope, including every item of a list;
- **precise:** little that does not bear on the question;
- **citable:** each piece points to the page or cells it comes from;
- **bounded:** within a token budget per question, a cost per page and the memory of the local stack.

**Fresh start.** Development starts on an empty stack, as an operation done by hand at the start of K1:
- The stack is stopped and every data volume is removed: MongoDB, Neo4j, Postgres, Qdrant, the memory service, RustFS, Prometheus and Grafana. Only `models`, the cache of the embedding model's public weights, is kept.
- The stack starts empty. Its bootstrap creates the first admin from `.env`, the LiteLLM keys and the MLflow setup.
- The spaces in [corpus.json](../../evaluation/corpus.json) are created, and the corpus originals in [evaluation/documents](../../evaluation/documents) are uploaded into them.

The same total clean runs again before K4's final runs, so the stack measured at the end holds only the final design's data. No code carries data or behavior over from the earlier index.

**Unchanged:** the OCR route for PDF and Word files apart from its chart rule (4.2), native workbook reading into DuckDB with the table agent and its table cards, upload review and the document lifecycle, Jev decisions, and the embedding model.

**New aliases:** `outline` on `gpt-6.1-terra` reads a whole transcription and returns the document's headings, their levels and its tables of contents. `describe` on `gpt-6-luna` writes document profiles, situating sentences and entity profiles. Both run on the Flex tier at temperature 0 without reasoning, each with a `-standard` twin that LiteLLM falls back to, and change together with their prices in [pricing.py](../../apps/api/src/knowledge_assistant/usage/pricing.py) and the Flex alias list in [llm.py](../../apps/api/src/knowledge_assistant/clients/llm.py). A Jev task, `verify`, judges the strength of every statement; it changes together with its price and the task list in [decisions.py](../../apps/api/src/knowledge_assistant/decisions.py).

**Relation to other plans:**
- This plan replaces section 1 of [ingestion.md](ingestion.md) (clauses and tables across pages), which the document structure in 4.2 covers.
- It also replaces the extraction-model evaluation in that plan's section 4, which K1 performs.
- Workbook cards in Neo4j (its section 3) stay in that plan. Here, workbook tables are found through the table agent as today.
- Edition review, workbook formats and the rest of throughput in that plan stay as written, with their passages and facts read as the passages and statements defined here.

## 1. The bar

Every phase is judged on the test collection in section 8.

**Question types.** The collection covers every type in both spaces:

| Type | Example | What the context must hold |
|---|---|---|
| Lookup | "How soon must parents notify the school of an unexpected absence?" | The rule, with its condition and deadline |
| Procedure | "What should staff say when calling an ambulance?" | Every step, in order |
| List | "What must local authorities do about persistent absence?" | Every item, from every document |
| Compare | "How do schools' duties differ for persistently and severely absent pupils?" | Both sides, with their conditions |
| Definition | "What counts as a persistently absent pupil?" | The definition and its threshold |
| Numbers | "Which region had the highest persistent absence rate in 2018/19?" | The table or cells, with period and unit |
| Overview | "What does the summary table of attendance responsibilities cover?" | The document's scope and main sections |
| Cross-document | "What do the absence statistics say about the pupils the attendance guidance calls persistently absent?" | Both documents and the link between them |
| Unanswerable | A question the documents do not answer | Nothing misleading, so the answer abstains |

**Measures:**

| Measure | How it is read | Pass |
|---|---|---|
| Evidence recall | Share of questions whose final context holds every required piece of evidence; any one of several acceptable pieces counts | ≥ 0.90 for lookup, procedure and definition; ≥ 0.85 for compare and cross-document |
| List completeness | Share of a list question's items present in the final context | ≥ 0.90 |
| Context precision | Tokens of context passages that hold labelled evidence, out of all context tokens | Reported per question type |
| Citation accuracy | Cited page or cells hold the cited statement | Every labelled case |
| Answer correctness | Share of a question's key facts the answer states, read by the judge | ≥ 0.90 on the answer subset |
| Abstention | Unanswerable questions answered as unsupported | Every labelled case |
| Retrieval latency | Question to assembled context, p50 and p95 | Reported per question type |
| Answer latency and cost | Question to complete answer, tools included; cost per answer | p50 ≤ 20 s; ≤ USD 0.06 per answer |

The retrieval measures read the context assembled before generation. Evidence the answer-loop tools fetch during generation counts in the answer checks.
| Indexing | Cost and time per page by stage; peak memory of the stack | ≤ USD 0.015 per page; peak ≤ 7.0 GB with the observability profile |

## 2. Why a new design

Findings on the earlier index of 4 school documents and 16 health and safety documents:
1. **The graph never reached the model.** Facts and entities only ranked passages, and the model received at most 12 passages, so a question whose answer spans more passages lost items. For one list question, 19 of 54 relevant facts reached the context.
2. **Passages ignored document structure.** Chunks were cut inside each page, so a clause continued across a page break was split, and a chunk carried only its nearest heading.
3. **Extraction saw one chunk alone, and names had to appear literally.** References across chunks could not resolve, and one duty-holder appeared as "Manager", "John Daly (Manager)", "We" and "Employer". 37–39% of duty facts had no role attached.
4. **The relation vocabulary fitted expense policies.** `approves` held no fact, the catch-all `related_to` held a fifth of all facts, and rules carried no modality.
5. **Entity resolution was type-bound and conservative.** Half the entities carried a single fact, and few were shared between documents.
6. **Sufficiency could not see what was missing,** and **retrieval was never measured.**

## 3. Principles

- **Passages are the evidence.** The model reads and cites passages, page ranges and cells. Every structured record points to the passage and quote it comes from, and is never evidence on its own.
- **Structure first.** A document keeps its section tree, and passages never cross a parent section.
- **Normalize within the document, then link across documents.** Each document's actors, pronouns and terms are fixed once, before entities are matched across the space.
- **One representation feeds everything.** Retrieval, the graph page, conflicts, suggested questions and the catalog read the same records.
- **A general schema.** Types and record fields describe documents in general, not one domain. They are tuned on the development space and validated on the held-out space.
- **Measured.** No phase ships unless it meets the bar on the collection, and every measure is reported with its sample size.
- **Samples first.** Every paid stage runs on 2 or 3 pages, and its output and cost are reviewed, before it runs on a whole document.
- **Bounded.** Token budgets per question, cost per page and peak memory are declared and checked.

## 4. Representation

### 4.1 Document profile
The profile is one `describe` call per document, made after OCR from text already transcribed. OCR itself stays one call per page.

The call reads the heading outline and the opening of every page, within 12,000 characters. It records:
- **kind:** policy, procedure, guidance, form or template, statistics, report or other;
- **pronouns:** each pronoun the document uses for a party, in its own language, such as "you", "we" or "Anda", with whom it refers to, for example employers;
- **actors:** the roles and organisations the document assigns duties to, each with the names it uses, such as "you", "the employer" and "employers";
- **reader:** the actor the document addresses as its reader and instructs, such as the employer in a guide written for employers;
- **scope:** who and what it applies to, its jurisdiction and its edition;
- **summary:** two or three sentences, which become the catalog description.

Code checks that every pronoun and the party it refers to occur in the text, that every other listed name occurs in the text, and that the reader is one of the kept actors. The Jev judge decides, one link at a time with the text around its use, whether each pronoun refers to its party, and whether each name that is not a form of the actor's own name names that actor, as in section 4.4. No list of pronouns or rule about shared words is built into the code.

The actor list is a seed. Section extraction adds the actors each section names, and resolution joins them, so a duty-holder first named on page 40 of a long guide is still found.

### 4.2 Structure
- Page furniture is removed first: running headers, footers and page numbers repeated at page edges.
- **Outline.** OCR transcribes each page alone, so its heading marks are often missing or inconsistent between pages. One `outline` call per document reads every line of the transcription, with table rows marked, and the bookmarks stored in the PDF, which Word heading styles become. It returns each heading's lines and level and each table of contents' lines. A table of contents, or bookmarks that nest the document's headings, decide the levels where the pages print headings alike.
- Code checks the outline before it is applied: a heading covers one to three consecutive text lines outside any table, and a table of contents is left out only when it holds no accepted heading and a heading follows it. Rejections are counted by reason. The accepted headings replace the transcription's own heading marks.
- Sections form a tree built from the accepted headings, with each section's heading path, level, order and page span. A section continued across a page break stays one section.
- Character offsets record where each page begins inside a section, so any span maps to its page.
- In a workbook, each worksheet region is a section, headed by its worksheet name and table title.
- **Charts.** A chart's transcription keeps its title, axes, legend and only the values printed on it, each with the category or period it labels. A series without printed values is described in words, so no number read from a line or bar position enters the text.

### 4.3 Passages
- Passages are cut inside a section, at paragraph, list and table boundaries, to about 1,800 characters.
- Small sibling subsections under one parent share a passage up to that size, each keeping its heading inline in bold, and the passage carries the parent's heading path.
- A table is kept whole up to that size. Beyond it, the table splits by rows and each part repeats the header.
- A passage spanning pages cites both pages.
- **Retrieval text:** for embedding and full-text search, a passage is prefixed with:
  - its heading path;
  - the document's one-line profile;
  - one sentence that situates it in the document, at most 50 words, kept only if K1 shows it raises evidence recall over the heading path and profile alone. `describe` writes it from the document profile, the heading outline and the passage's section, so its input stays bounded however long the document is.
- **Model text:** the answer model reads the passage with its heading path only.

### 4.4 Statements
- A statement is one self-contained proposition a passage asserts. Actors are written with their canonical names, and pronouns are resolved through the profile.
- Each statement carries its quote, passage, page and kind: rule, definition, measure, step, relation or fact.
- Statements are extracted per section, with the document profile and the section's passages in view, so references across passages resolve.
- The same call lists the entities its statements name, each with a type, its full name and the noun phrases the passages use for it, and a person with the role they hold. The document itself and its own tables, sections and appendices are not entities. Record fields name entities by those names.

**Records.** A statement's kind gives it typed fields:

| Kind | Fields |
|---|---|
| Rule | actors, modality (must, must not, should, should not, may, need not), action, object, condition, exception, deadline, limit, applies to |
| Definition | term, meaning |
| Measure | measure, value, unit, period, scope or breakdown, source table or cells |
| Step | procedure, order, actors, action |
| Relation | subject, relation (part of, uses, references, causes, prevents, replaces, related to), object |
| Fact | subject and the statement alone |

An approval is a rule, for example: actor *line manager*, modality *must*, action *approve*, object *expense claim*.

**Checks in code:**
- the quote occurs in the passage;
- every number in the statement and its fields occurs in the passage or its heading path.

**Judgments by Jev**, on the `verify` task, in one request per passage that holds only that passage, the document's pronouns and the passage's statements:
- **Faithfulness.** Whether the passage states everything the statement says: its parties, action, strength, conditions, exceptions, deadlines, limits and values, from the same sentence, list item or table row. A second question asks whether the statement leaves out a condition, exception, limit or scope the passage attaches, and only a confident yes to it rejects the statement. Only a confident yes to the first keeps it, so a value from another row, a changed strength or a dropped condition is rejected.
- **Strength.** For a rule, whether the passage gives the action a strength at all, and which of must, must not, should, should not, may and need not it gives, each defined by meaning and counting a lead-in, list heading, column header or heading that applies to the action. The same two questions ask which strength the statement's own wording claims. A rule whose two confident strengths differ misstates its source and is rejected, which catches a duty written down as a recommendation. The rule's modality is the passage's strength when both of its answers are confident; otherwise it has none, and its quote stays the evidence. No word list decides a strength.
- **Actors.** For each actor of a rule or step, whether the passage names that actor, by any of its names, as the one who does the action, and, when the actor is the profile's reader, whether the passage instructs its reader to do it. An actor neither answer confirms is removed, so no duty is attached to the wrong party.
- **Names.** In one request per entity, each name that is not a form of the entity's own name stays only when the judge, reading the text around its first use, confirms it names the same entity. Descriptions and anaphors such as "the regulator" or "these measures" are not names, since names join entities. A person's held role stays only when the text around the person's name says they hold it.
- **Thresholds.** Each yes/no answer is yes at or above its question's upper threshold, no at or below its lower one, and uncertain between, and an uncertain answer never keeps a statement, a strength, an actor, a name or a link. The thresholds start at TypeSafe's 0.7 and 0.3, a merge needs 0.95, and a strength needs its chosen option at a probability of 0.7. K2 tunes each on labelled development decision cases and checks it on held-out ones.
- Every judgment is logged with its question, probability and outcome, and rejections are counted by reason. A failed judge call fails the document's stage.

### 4.5 Entities
- **Registry.** One registry per space. Types: role, organisation, person, document, form, system, process and concept. Each entity has a canonical name and aliases.
- **People and roles.** A person is never merged with a role. A person *holds* a role ("John Daly" holds *manager*), and the role carries the duties.
- **Resolution:**
  - Within a document, resolution follows the profile's actors and aliases, and mentions sharing an identity key are one entity whatever type the model gave them, except that a person never joins a non-person.
  - Across the space, the candidates for each document entity are the space's entities that share an identity key with it or have a similar name embedding. A person is only ever a candidate for a person, and no other type rule applies.
  - The Jev judge, on the `merge` task, decides each candidate pair in a request of its own, reading both names, types and other names with their evidence: the text around the document entity's first use and the existing entity's profile. Every merge records the pair, its probability and its outcome.
- **Profile.** An entity has a profile of at most 120 words, written from its statements and refreshed when they change. The profile is embedded, and the graph page shows it.

### 4.6 Workbooks
- Table cards and the table agent stay as today.
- Titles, headers, notes and text-column values become statements through the same extraction, and rows stay with SQL.

### 4.7 Graph schema

| Node | Key properties | Indexes |
|---|---|---|
| Document | profile fields, status | id |
| Section | heading path, level, order, page span | document |
| Passage | text, retrieval text, page span, page offsets, kind | vector and full text on the retrieval text |
| Statement | text, kind, record fields, quote, page | vector and full text; actor, kind and modality |
| Entity | canonical name, type, aliases, identity keys, profile | vector on the profile; vector on the name and aliases for resolution; full text on names and aliases |

**Relationships:**
- **Structure:** a document has sections, a section has subsections and passages, and each passage links to the next in its section.
- **Knowledge:** a passage states statements, and a statement links to its actor, object, term or subject.
- **Links:** a person holds a role, and a document references another document when a statement names it.

## 5. Indexing pipeline

| Stage | Output | Model | Checks |
|---|---|---|---|
| ocr / parse | Page text, or workbook cells and tables | `ocr` as today | As today |
| structure | Furniture and tables of contents removed, section tree, page offsets | One `outline` call per document; the rest code | Outline spans checked, rejections counted; tests in section 9 |
| profile | Document profile | One `describe` call per document | Names occur in text |
| passages | Passages with retrieval text | Code, plus one situating sentence per passage on `describe` if K1 keeps it | Sentence length; no number absent from the passage |
| statements | Statements and records, per section | `extract` | 4.4 checks; rejections counted by reason |
| embed | Passage and statement vectors | Local encoder, alongside the model stages | — |
| resolve | Registry entries, merges, person-holds-role links | Jev judge | Merge log |
| profiles | Entity profiles for touched entities | `describe` | Profile cites only the entity's statements |
| write, conflicts, suggest, finalize | Graph written inactive, then published | As today, on records | Section 7 |

- **Development rounds.**
  - A round deletes the development space's documents and uploads them again, so each round transcribes anew. OCR costs about USD 0.0004 per page, about two cents for the development space.
  - Deleted records stay as history until the next total clean.
- **Extraction size.** Statements replace facts, and the profile replaces the summarize stage. Extraction runs per section, at most 8,000 characters at a time, so a long section splits at passage boundaries with the previous passage repeated as context.

## 6. Discovery: from question to context

**Query understanding.** The Jev analysis adds:
- the question type from section 1;
- the entities the question names, linked to the registry by alias, full text and vector, with a Jev check for close matches;
- the record kind and modality it asks for, such as "must not" or "may I".

**Candidates.** Generated in parallel, each bounded:
1. Passages by dense retrieval on the retrieval text.
2. Passages by full text on the retrieval text.
3. Statements by dense and full-text retrieval, mapped to their passages.
4. The linked entities' statements, filtered by record kind and modality, mapped to their passages.
5. Sections whose heading path matches, with their passages.
6. Workbook tables, through the table agent as today.

**Ranking.**
- Reciprocal rank fusion merges the generators' lists, and passages fill the context budget in fused order.
- The entity generator ranks passages by how close the linked entities' statements are to the question, not by how many entities a passage mentions.
- A cross-encoder reranker is future work, recorded in [future-work.md](../future-work.md).

**Records for list and compare questions.** For a list, compare or cross-document question that names entities or asks for a record kind, such as every deadline, a structured query returns every matching record in scope. It removes duplicate actions and objects, and places them in a records block. Each record line carries the citation number of its passage. Past the block's budget, records are grouped by document and section, the total is stated, and a tool fetches the rest.

**Context assembly.**
- The token budget is about 9,000 tokens:
  - passages, up to about 6,000;
  - records, up to about 2,500;
  - one profile line for each cited document, giving kind, edition and scope.
- A procedure question takes its section's passages in order when they fit.
- Passages are grouped by document and section, and citation numbers stay stable.

**Sufficiency and completeness.** The evidence review receives the question type and the record totals against those shown. A list question whose records do not all fit counts as incomplete, and gets a refined search or the tools below.

**Tools in the answer loop.** The answer model gets three bounded tools, at most three calls per answer:
- `search(query, scope)`;
- `records(entity, kind, modality)`;
- `open_section(section)`.

They sit beside the table and visual tools.

**Citations.** A passage cites its page or pages, a record cites its passage's page, and workbooks cite cells as today.

## 7. What the representation feeds

- **Graph page:**
  - entity profiles with their statements;
  - duties as actor by modality;
  - rules: requirements, prohibitions, deadlines and limits;
  - definitions as a glossary;
  - measures by measure and period;
  - each document's section map;
  - the path finder over entity relations.
- **Conflicts:** candidates are rules with the same actor, action and object in different documents but a different modality, deadline or limit, and definitions of one term that differ. The judge confirms each candidate.
- **Suggested questions and notable facts** come from a document's rules and definitions.
- **Catalog:** catalog answers read document profiles.

## 8. Evaluation

**Spaces:**
- **Development space:** School operations: the attendance responsibilities, the absence statistics in PDF and workbook, and the medical conditions templates, with *First aid at work* (INDG214) from the workplace-safety corpus, which K1's development studied. Prompts, thresholds and rules are tuned on its documents and questions, and development runs index only this space.
- **Held-out space:** Workplace health and safety, without *Managing for health and safety* and *First aid at work*. It is indexed when K1's indexing is final, and uploaded again only if a later phase changes indexing. It is measured at phase gates. Its results change no prompt, threshold or rule unless a development question shows the same failure. Its entities were studied while this plan was written, and the structure of thirteen of its documents was read from an earlier index, so it is held out from tuning, not unseen. No text from it informs a development decision.
- The behaviour and medical guidance and *Managing for health and safety* are indexed after K4.

**Collection:**
- About 40 questions on the development space and about 30 on the held-out space, covering the types in section 1. About 15% are in Indonesian.
- Each item holds:
  - the question and its type;
  - the required evidence, as quotes with their document and page, or worksheet and cells; several acceptable pieces may each satisfy one requirement;
  - every item of a list question, each with its evidence;
  - the key facts of a correct answer;
  - an unanswerable flag.
- **Drafting:** questions are written from the documents as people ask them, without naming tables or sections.
- **Labels:** each quote is verified in code against the indexed passages of its page, or the workbook's cells, after every development round. A transcription can word a page slightly differently from one round to the next, so quotes are short, distinctive phrases matched after normalizing whitespace, markup and punctuation, and a mismatch is corrected before the round's measures are read.
- **Review:** the collection is written for you to read, and your corrections update the drafting rules.
- **Earlier assets:**
  - The useful questions of `golden.jsonl` move into the collection.
  - `kg_eval.py` and `kg_golden.json`, which score facts, are retired in K1.
  - The statement audit in K1 replaces them.

**Harness:**
- `evaluation/retrieval_eval.py` runs inside the API image on the live stack. It drives the chat graph up to answer generation and reads the context that generation would receive. It reports the section 1 retrieval measures per question type and space.
- It records each question's analysis, and can replay it, so changes to retrieval are compared on identical analyses.
- Answer checks run [run.py](../../evaluation/run.py), changed to read the collection, on a fixed subset of about 20 questions, with an evaluation account and its own cost limit. The judge reads each answer against its key facts, and the checks delete the chats they create.

## 9. Resources

- **Memory:**
  - No model is added to the stack, which keeps its 1.9 GB of headroom.
  - Peak memory is measured with the full stack at each gate.
- **CPU:**
  - Passage tokens grow by about 15% with retrieval text.
  - Statements are short and encode in batches.
- **Cost:**
  - Indexing is estimated at about USD 0.010 to 0.015 per page with Flex: profiles and situating sentences on `describe`, and statements on `extract`. The outline measures USD 0.0001 to 0.0004 per page on Flex, twice that when a call falls back to the standard tier, and 12 to 23 seconds per document.
  - K1 measures the cost on samples before any whole document, and states the cost of indexing each space before it runs.
- **Tests:**
  - a section continued across pages;
  - unrelated tables on successive pages;
  - repeated headers and footers;
  - a document with no headings;
  - heading levels taken from a table of contents or bookmarks where the pages print headings alike, a heading split across two lines, and a table of contents left out;
  - a chart without printed values transcribed with no numbers, and a chart's printed labels kept with their periods;
  - a pronoun such as "you" resolved to the party the profile names;
  - a person holding a role;
  - statement strengths judged in English and Indonesian, including one given by a table's column header;
  - a list larger than the records budget.

## 10. Delivery

Each phase updates [architecture.md](../architecture.md), the engineering guide's chapters and the Postman collection with its code. Every new or changed prompt passes the review in [prompt-quality.md](../prompt-quality.md) before its gate.

**K1: indexing.**
- *Work:*
  - the fresh-start operation;
  - the `outline` and `describe` aliases;
  - the structure, passages with retrieval text, profiles, statements and records with their checks, the registry, resolution with people holding roles, and entity profiles;
  - every reader of the earlier facts switched to statements in the same change, with the earlier fact code deleted:
    - retrieval, conflicts, suggested questions and notable facts;
    - the facts and paths endpoints, the graph page's tables and its path finder, working on statements and completed in K3;
    - the graph rebuild command, deleted;
  - the collection and the harness, written while the code is built;
  - the evaluation assets switched together:
    - `kg_eval.py`, `kg_golden.json` and `test_kg.py` deleted;
    - [check_documents.py](../../evaluation/check_documents.py) checks the collection;
    - [AGENTS.md](../../AGENTS.md) and the README list the new commands;
  - both retrieval texts compared on the development space: heading path and profile alone, and with the situating sentence;
  - the extraction model compared, `gpt-6.1-terra` against `gpt-6-luna`, on samples of the development space.
- *Order:*
  1. Sample files of 2 or 3 pages, cut from the originals, are uploaded to a temporary space, reviewed with their cost, and deleted.
  2. One whole document.
  3. The development space.
  4. The held-out space, once, at the gate.
- *Gate:*
  - ≥ 95% of rule statements whose text names a duty-holder carry a role actor.
  - An audit of 100 sampled statements, read by me and reported to you, finds ≥ 95% faithful to their quotes.
  - Citations hold, and the tests in section 9 pass.
  - The cost per page meets section 1.
  - The situating sentence is kept only if it raises evidence recall.

**K2: discovery.**
- *Work:* query understanding, the six candidate generators, the records block, context assembly, the completeness review, and the answer-loop tools. [decision_cases.json](../../evaluation/decision_cases.json) gains cases for the new analysis questions and for the `verify` and `merge` judgments: faithfulness, including values from another row or period, stronger strengths, dropped conditions, list items split from one sentence and scope carried from a neighbouring paragraph; strengths, including expectations, advice against, possibilities, duties the text says do not exist, other languages and injected text; actors, including subjects in an earlier sentence and instructions to the reader; names, pronoun links and held roles, including abbreviations, translations, descriptions and anaphors; and merges with their evidence. The cases set each question's thresholds and decide whether a statement is judged alone or with its passage's other statements, run once with a stated cost.
- *Gate:* the section 1 measures pass on both spaces.

**K3: what the representation feeds.**
- *Work:* the graph page, conflicts, suggested questions, notable facts and catalog completed on records.
- *Gate:*
  - UI journeys pass at 1440 and 390 px in both themes.
  - Conflict cases with must against should, and with differing deadlines, are found.

**K4: hold.**
- *Work:* the total clean again, both spaces indexed once, then repeated runs for stability, and indexing time, cost and peak memory reported.
- *Gate:* the measures hold over repeated runs.

## 11. Decisions

1. **Reranker:** none in this plan. A small cross-encoder is future work.
2. **Situating sentence:** compared in K1 and kept only on evidence.
3. **Answer-loop tools:** on, bounded to three calls per answer.
4. **Spaces:** School operations with *First aid at work* for development; Workplace health and safety held out.
5. **Collection:** written for you to read.
6. **Alias:** `describe` on `gpt-6-luna`, Flex with a standard-tier twin, for profiles and situating sentences.
7. **Outline:** `outline` on `gpt-6.1-terra` without reasoning, reading the whole transcription and the PDF's bookmarks in one call, Flex with a standard-tier twin.

## 12. Risks

- **Over-merged entities** join distinct roles. Mitigations: people never merge with roles, every merge is logged, and the K1 audit checks merges.
- **Misread modality.** Mitigations: the strength judgments, logged with their sources, and the conflict cases.
- **A misread outline** nests sections wrongly or leaves text out. Mitigations: code accepts only checked spans and never leaves out text that holds a heading, rejections are counted, and `evaluation/check_outline.py` scores the outline against the hand-made outlines of the development documents in `evaluation/outline_cases.json`.
- **Questions written from the documents flatter retrieval.** Mitigations: questions are phrased as people ask them, and the held-out space.
- **Tuning leaks into the held-out space.** Mitigations: its questions run only at gates, and change nothing without a development question showing the same failure.
- **A thin development space.** Five documents, one of them a form template and one a workbook. Mitigation: the held-out space's fifteen documents test breadth at each gate.

## Research basis

- [Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval): context prepended to chunks before embedding and BM25 cut top-20 retrieval failures by 35% and 49%, and by 67% with reranking.
- [Dense X Retrieval](https://arxiv.org/abs/2312.06648): proposition-level indexing improved Recall@20 over passages.
- [When to use Graphs in RAG](https://arxiv.org/abs/2506.05690) and [GraphRAG-Bench](https://arxiv.org/abs/2506.02404): graphs help multi-hop and summary questions, and add noise on single-fact lookup.
- [Do We Still Need GraphRAG?](https://arxiv.org/abs/2604.09666): agentic search narrows the gap between dense retrieval and graph retrieval, and graphs keep an edge on multi-hop questions.
- [Aggregation Queries over Unstructured Text](https://arxiv.org/abs/2602.01355) and [PluriHop](https://arxiv.org/abs/2510.14377): top-k retrieval misses items of exhaustive questions, which structured records or iterative search recover.
- [Executable Governance for AI](https://arxiv.org/abs/2512.04408): obligations and prohibitions extracted with a schema, deterministic checks and a judge.
- [LINK-KG](https://arxiv.org/abs/2510.26486): coreference resolved before extraction avoids fragmented entities.
- [Synthetic and authentic query distributions in RAG evaluation](https://arxiv.org/abs/2609.14579): synthetic queries overstate Hit@5.
