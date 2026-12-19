# AGENTS.md

Knowledge Assistant: a Next.js web app, a FastAPI + LangGraph API with an indexing worker, an embedding service, and the services around them in Docker Compose. `docs/architecture.md` describes the system; `docs/document-to-answer.md` draws the path from a document to a cited answer; `apps/api/notebooks/indexing_pipeline.ipynb` runs one PDF and one question through the app's own code and prints every step; `docs/technical-documentation/main.html` is the engineering guide to its execution paths, assembled from its chapter files, diagrams and styles with `python docs/technical-documentation/build.py`; `postman/knowledge-assistant.postman_collection.json` is the API contract.

## Layout
- `apps/api`: API and worker, one image with two commands. Python 3.13, uv.
- `apps/embedding`: embedding service. Python 3.13, uv; the lock file targets Linux only (CPU PyTorch), so run it in Docker.
- `apps/web`: Next.js 16. Read `apps/web/AGENTS.md` before changing it.
- `evaluation/`: public document corpus, golden set and MLflow evaluation runner; scripts declare their dependencies inline and run with `uv run`.
- `infra/`: service images, configuration, bootstrap scripts and dashboards. Rebuild images when their source changes and restart services when mounted configuration changes; `mongodb/initdb` and `postgres/initdb` run only on an empty data volume.

## Commands

| Task | Command |
|---|---|
| Settings | `python scripts/configure_env.py` fills `.env` with generated passwords and keys |
| Start the app services | `docker compose up -d` (web app at http://localhost:3000) |
| Same, with API auto-reload | `docker compose -f compose.yaml -f compose.dev.yaml up -d` |
| Start the tools | `docker compose --profile observability --profile analytics up -d` |
| API lint | `cd apps/api && uv run ruff check && uv run ruff format --check` |
| API unit tests | `cd apps/api && uv run pytest` |
| End-to-end tests (stack running) | `cd apps/api && uv run pytest -m integration` |
| Python lint, every directory | `uvx ruff@0.16.10 check . && uvx ruff@0.16.10 format --check .` |
| Corpus, settings, comment and guide checks | `uv run evaluation/check_documents.py && python scripts/test_configure_env.py && uv run scripts/check_comments.py && uv run scripts/test_check_comments.py && python docs/technical-documentation/test_build.py && python docs/technical-documentation/build.py --check` |
| Offline evaluation checks | `uv run evaluation/test_client.py && uv run evaluation/test_run.py && uv run evaluation/test_kg.py` |
| Visual scorer checks (API image built) | `docker compose run --rm --no-deps -v ./evaluation:/evaluation:ro -w /evaluation --entrypoint python api test_visual_checks.py` |
| Transcription scorer checks (API image built) | `docker compose run --rm --no-deps -v ./evaluation:/evaluation:ro -w /evaluation --entrypoint python api test_ocr_checks.py` |
| Extraction scorer checks (API image built) | `docker compose run --rm --no-deps -v ./evaluation:/evaluation:ro -w /evaluation --entrypoint python api test_extract_checks.py` |
| Version comparison scorer checks (API image built) | `docker compose run --rm --no-deps -v ./evaluation:/evaluation:ro -w /evaluation --entrypoint python api test_change_checks.py` |
| Statement scorer checks (API image built) | `docker compose run --rm --no-deps -v ./evaluation:/evaluation:ro -w /evaluation --entrypoint python api test_statement_checks.py` |
| Table scorer checks (API image built) | `docker compose run --rm --no-deps -v ./evaluation:/evaluation:ro -w /evaluation --entrypoint python api test_table_checks.py` |
| Monitoring checks (MLflow image built) | `docker compose --profile observability run --rm --no-deps -v ./infra/mlflow:/checks:ro -w /checks --entrypoint python mlflow-init -m unittest test_monitoring test_online_scoring` |
| Evaluation (stack and observability running) | `uv run evaluation/run.py`; `--effort low\|medium\|high` fixes the answer effort and `--case <id>` runs only that case |
| One PDF to a cited answer, every step printed (stack running, paid) | run `apps/api/notebooks/indexing_pipeline.ipynb` on the `apps/api/.venv` kernel |
| Web dev server | `docker compose stop nginx web`, then `cd apps/web && npm run dev` |
| Web lint, types, production build and browser tests | `cd apps/web && npm run lint && npx next typegen && npx tsc --noEmit && npm test` |

## Principles
- **User journey first:** Software is worth what it lets a person get done. Every feature starts from the person who will use it: their goal, what they know and how they ask, what they see and wait for, and what they do next. That journey states what the design below must guarantee, and a change is finished once it has been tried as that person meets it, in the app and in their own words, slips included. Work that no user can notice states what else it serves, such as safety, cost or upkeep.
- **System design first:** Every flow, piece of logic and process starts from its design: what it must guarantee, what limits it and how its work grows with the data. A clever design rests on an insight into the problem, such as a structure, an order or a bound it already has, that gives the guarantee with less work, and it stays easy to explain and to check. Working through every case by force is accepted only where it is the simplest way to the guarantee at a stated scale. Question each decision against methods of a different kind, not only variants of the first idea, before building it.
- **Fewer things:** It is futile to do with more things that which can be done with fewer. Before building, challenge the request and the plan, the user's included: find the mechanism that already does the job, the smallest change that reaches the goal and what the change lets you remove. A new model call, decision question, setting, field, module, dependency or code path needs a reason the existing ones cannot serve, stated before it is built. Say so first when a request or plan adds more than its goal needs, with the simpler way.
- **Proven libraries first:** A job a library already does is done with that library: one proven in wide use, actively maintained and popular, configured as its authors intend. Custom code is the last resort, written only when no such library meets the need, with the reason stated before it is built.
- **Sound requests:** Check every request before acting on it, the user's included: try it on real and extreme cases, and look at its effect on accuracy, data, cost and users. When it would do harm or rests on a misunderstanding, say so first with a concrete example and a better way to reach its goal. Build the better way when it clearly serves that goal, ask when the choice is the user's, and never follow a request blindly or drop it silently.
- **Shift left:** Notice every anomaly the moment it appears, however slight, such as an odd value in a trace, a warning, an unexpected count or a test that passes for the wrong reason, and trace it to its cause before building further. A flaw found late has usually spread into everything built on it.
- **Root causes:** Fix a defect where its cause lives, together with every path that shares that cause, not where the symptom appeared. Each fix comes with a test that fails without it.
- **Robust by construction:** Prefer designs whose correctness doesn't depend on timing, on repeated attempts, or on matching text to recover an identity. The server states identities and the client never infers them. A shared rule has one definition. Work that must finish runs where cancellation can't cut it short.
- **No silent failures:** An answer or an indexed document is complete, or it fails with a reason. A temporary failure is retried in order. Work that can wait records what is missing and is finished later, and a result with a part missing says so to its reader.
- **Right tool for each task:** Code does what can be computed or checked exactly, such as arithmetic, text matching, parsing and file structure. Jev, the decision model, judges one question of meaning at a time among stated options and reports its confidence. A language model writes text and makes the decisions that need a whole document or conversation read at once. No word list or hand-tuned heuristic makes a final judgment of meaning, because it breaks silently on documents it was not written for.
- **Split as the last resort:** A model call keeps every duty its prompt describes for as long as its cases pass. A call is split only when one of its duties keeps failing after every other method has been tried and measured, such as a clearer concept, other input, another setting or another model, and the split stays only if its cases show better quality or robustness than the call it replaces. Combining calls rests on the same evidence.
- **From the origin:** Define a thing by what it fundamentally is and derive its cases from that definition, never the reverse. A prompt states the concept a judgement rests on, in words that apply to any case, and carries no example, local term or instance taken from a case. Code, data models, schemas and the knowledge pipeline model the general concept, and a special case is handled as an instance of it rather than as a branch of its own. A fault is fixed by a rule that holds for every case. A concept of graded membership, such as relevance or scope, is defined by its central case and the line that separates it from its nearest neighbour, as it has no essence to state. A definition stays operational, as precise as the cases it covers, and is measured like any other change.
- **Evidence first:** Check a finding from a review, report or audit against the code, a reproduction or the running stack before changing anything, and choose the fix the evidence supports, whatever the finding proposed.
- **Accuracy first, then efficiency:** A choice is first made on accuracy; among choices equally accurate, the one using fewer calls, tokens and seconds wins. Compare candidates on both and state both results. A saving that loses accuracy is refused, and each saving kept has a test that holds it.
- **Measured choices:** Choose a method, model, input or setting by measuring the candidates, including ones outside the current design. Each component a model decides for has one set of 10 cases, flowcharts 5, and each decision Jev makes 5, chosen to differ from each other and of medium to high difficulty, with each expected result written before anything runs. Two more slots for each component hold cases that are swapped freely for what its set does not ask. No other case is run on a paid model, in a design experiment or comparison either. A live run covers only the cases that fail, once for each change and planned from recorded traces first. The cases that pass are rerun once, when no case fails any more and the change is final, except that a Jev decision's set is rerun whole after a change until all 5 pass. Check the harness and the scorer as hard as the candidates, and explain every unexpected result before building on it.
- **Perfect is the enemy of good:** A task that in-depth research shows no available technology solves gets the best effort, and work on it stops there. The research covers the libraries, products and published methods made for that task, and names what each leaves unsolved. `docs/validation.md` then records the limit and that evidence, a reader whose answer it can affect is told, and the task reopens only when a solution appears. Being hard, or failing once, never qualifies.
- **Validated features:** [docs/validation.md](docs/validation.md) states what each feature promises its reader, the checks that hold the promise and what is still unmeasured. A feature is done once its entry names such checks, and a change to the feature updates its entry.
- **Fresh start:** The repository reads as if it were built fresh: no migration, upgrade or compatibility code for earlier development states. A one-off change to existing data is done by hand and described as an operation.

## Code organization
The [README](README.md#where-things-are) maps the folders. Every change leaves the structure as clear as a fresh design would be:
- **Place:** Code goes in the folder that owns its subject, next to what it works with. Look for an existing function first, and extend it at its cause so every caller benefits.
- **One job per module:** Its name says the job and its first line states it. A module that needs a second job, or passes 600 lines, is split by subject.
- **Front door:** Data is cleaned, checked and converted once, where it enters, and never again at each place that reads it.
- **Nothing left behind:** A change removes what it replaces in the same change: code, parameters, branches, prompts, tests, settings and docs. A module or function reduced to a remnant moves to where it belongs.
- **Review before completion:** Read the whole diff as a newcomer. Check that names still describe their contents, that no rule is stated twice, that no patch hides a cause, and that `tests/test_architecture.py` passes.

## Conventions
- **IT IS WHAT IT IS:** Code, comments and documentation describe current behavior, configuration and constraints as a fresh implementation. Keep conversation context, development history, before/after comparisons and justifications for development changes out of repository content. Explain current invariants and operational limits where needed. Before completing each task, review every added or edited line against this rule. Feature plans belong in `docs/future-work.md`, or in their own `docs/plans/<topic>.md` when large.
- Python: type hints on all functions, absolute imports only, ruff with line length 100 and max complexity 10, from the root `ruff.toml`.
- Numbers follow [docs/numbers.md](docs/numbers.md): one exact value, read in the notation its source proves and shown with its source's decimals in English notation, whatever the answer's language. `apps/api/tests/test_numbers.py` covers each case, and a new source of numbers adds its own.
- Comments and docstrings only where the code can't say it, such as a reason, an invariant or an outside system's quirk: one sentence on one line, stating what is, without semicolons. A deliberate shortcut is a `shortcut:` comment whose sentence names its limit and what to change. `uv run scripts/check_comments.py` checks every tracked code, script, SQL and configuration file.
- Tests cover changed logic and its failure boundaries. Paid model calls in development, to OpenAI or TypeSafe, run only when asked for and after an estimate of their calls, tokens and cost.
- API: base path `/api/v1`; errors `{"error": {"code", "message", "details"}}`. An endpoint change updates the Postman collection in the same change.
- Model aliases, Jev's task aliases included, live in `infra/litellm/config.yaml`; their prices live in `apps/api/src/knowledge_assistant/usage/pricing.py`, and both change together. A model missing from the price list inside the pinned LiteLLM image carries its price in the config too.
- Usage and cost fields are returned to their owner and to admins.
- Secrets live in `.env`, which stays out of version control; `.env.example` lists every variable.
- Docs describe the current state. `docs/architecture.md`, `docs/document-to-answer.md`, and the engineering guide's chapters when an execution path changes, change together with the code; rebuild `main.html` after editing a chapter.
- `docs/` holds only committed documentation, named in lowercase with hyphens, with plans in `docs/plans/`. Root files keep their conventional names, such as `README.md` and `AGENTS.md`. Local working files, such as review reports, live in the ignored `.work/`.

## Prompt quality
- Review every prompt change against [the prompt quality standard](docs/prompt-quality.md) before completion, including schema descriptions, decision criteria, tool descriptions and imported guidance.
- Inspect the complete assembled request and its consuming code. Keep instructions separate from untrusted task data and describe only capabilities the runtime exposes.
- Verify representative success, missing-evidence, ambiguity and adversarial cases through the normal entry points. Use offline checks for request construction and authorized live evaluations for model behavior. Report the boundary of each result.
- Re-review after fixes for conflicting instructions, duplicated rules, task-specific examples that bias unrelated tasks and conversation-history leakage. Record pending behavioral evaluations in `docs/future-work.md`.
