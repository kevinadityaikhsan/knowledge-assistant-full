# Simplification candidates

Parts of the system that do with more things what fewer could do, by the first principle in `AGENTS.md`: "It is futile to do with more things that which can be done with fewer." Each candidate states what the part does, what it costs, the evidence, the simpler way, what it would lose, how to check the change and a recommendation. Each waits for the owner's decision, and a decided candidate leaves this file: its change goes into the code, or the reason to keep it goes into the part's documentation.

The figures were read from the running stack on 2026-12-05. Memory is each container's resident memory on a 16 GB development machine, where Docker Desktop runs short of memory with the full stack.

| # | Candidate | Removes | Recommendation |
|---|---|---|---|
| 1 | Personal memory through Mem0 | 4 services, about 1,600 lines, 3 Python libraries, about 330 MB | Decide whether personal memory belongs in the product, then measure the simpler store |
| 2 | Superset and Trino beside Insights | 3 optional services | Keep only if used |
| 3 | Exports used only inside their own file | About 40 `export` keywords | Tidy when the files change |

## 1. Personal memory through Mem0

**What it does.** A reader can ask the assistant to remember a fact about them, such as their grade or their team, and see, edit or forget the facts on the Saved memories page. After each answer a background job extracts lasting facts from the question, and before each answer the facts most like the question are recalled into the decision context, within 3,200 characters. An account keeps at most 100 facts (`MAX_SAVED_MEMORIES`).

**How it is built.** The API sends every memory operation over HTTP to the `mem0` service, which runs the Mem0 library around the application's own memory code and calls back into the API's internal endpoints for the owner's settings. Mem0 keeps the facts in Qdrant, with dense vectors from the embedding service and sparse BM25 vectors from `fastembed`, and its history in SQLite on the `memory-data` volume. `mem0-init` prepares its Postgres database, and `mem0-ui` is Mem0's own dashboard on port 3002.

**What it costs.**
- Services: `mem0`, `mem0-init`, `mem0-ui` and `qdrant`, about 330 MB together, with their images, health checks, volumes and start order.
- Code: `apps/api/src/knowledge_assistant/personal_memory` (856 lines) and `infra/mem0` (756 lines, the server wrapper and the dashboard build).
- Python libraries: `mem0ai`, `qdrant-client` and `fastembed`.
- Upkeep: a second vector store beside Neo4j, a Mem0 version to follow, and a network path that goes from the API to Mem0 and back to the API.

**Evidence.** The store holds at most 100 short facts per reader, and an answer uses at most 3,200 characters of them. Ranking 100 vectors needs no database: it takes well under a millisecond in the API. Mem0's own value here is its extraction prompt and its handling of updates, and both run through the existing `memory` model alias.

**The simpler way.** Keep each reader's facts in a MongoDB collection with their embedding from the existing embedding service. Recall ranks the reader's facts against the question in the API. Extraction keeps its prompt and model call, writing to MongoDB, and the page keeps its API. The background job stays in the worker that already runs the other background work.

**What it would lose.** Mem0's built-in deduplication and update decisions, which would be written as one model call that receives the existing facts, and its dashboard, which the Saved memories page already covers for readers. Saved facts would be moved by hand once.

**A third way.** Drop personal memory. The chat already summarizes its own room, and the product answers from documents. This removes the page, the extraction call after every answer and the recall before it.

**How to check it.** Personal-memory tests (`test_personal_memory.py`, `test_memory_service.py`, `personal-memory.spec.ts`) keep their promises: ownership, forgetting, the cap and failure boundaries. A small labelled set of questions with and without saved facts, run through the `memory` alias (Luna), compares recall and extraction between the two stores.

**Effort.** Two to three days for the simpler store, half a day to drop the feature.

**Recommendation.** First decide whether personal memory serves the employees the product is for. If it does, move it to the simpler store. If it doesn't, drop it.

## 2. Superset and Trino beside Insights

**What it does.** The `analytics` profile runs Superset and Trino, with a setup job, for dashboards over the application data. They are off unless the profile is started.

**Evidence.** Insights inside the app shows admins usage, gaps, ratings and disagreements for a chosen period and space. Grafana shows the operational metrics, and MLflow shows traces and evaluations.

**The simpler way.** Remove the profile if no question is answered there that Insights, Grafana or MLflow can't answer.

**What it would lose.** Ad hoc SQL over the application data. A MongoDB query does the same for a developer.

**Recommendation.** Keep the profile only if you use it.

## 3. Exports used only inside their own file

About 40 names in `apps/web/src` are exported but used only in the file that defines them, such as `BUSY` in `features/chat/answer-runs.ts` and the label-layout constants in `features/graph/label-layer.tsx`. Dropping `export` makes each file's surface what other files use. Tidy them when the files change.

## Already lean

- Every setting in `settings.py`, every Python and web dependency, and every model alias in `infra/litellm/config.yaml` is used.
- No function in the API and no component in the web app is defined and never used.
- The two chat entry points, `POST /chatrooms/{id}/messages` for the public API and evaluations and `POST /agent/run` for the web app, share one answer pipeline, and the first is a five-line wrapper.
- Jev's language decision runs in the Jev call every answer makes. It chooses the language the prompt asks the answer to be written in, the fixed refusal and memory replies, and the notation code gives numbers in query results and visuals before the model writes, as `docs/numbers.md` requires.
