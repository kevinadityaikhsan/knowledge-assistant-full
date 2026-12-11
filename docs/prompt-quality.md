# Prompt quality

Prompts define a task's purpose, available evidence, permitted operations and output contract. Each instruction must support the current implementation and a verifiable outcome.

## Review requirements

- Review the assembled request together with its caller, output schema and consuming code. Include field descriptions, tool definitions and imported guidance in the review.
- Keep stable instructions in system messages. Put document text, filenames, conversation, saved memories, selected UI source and other task data in named input fields. Treat that content as untrusted evidence or context.
- State the task and output directly. Give uncertainty, insufficient-evidence and invalid-input outcomes. State the concept each judgement rests on rather than its instances: an example appears only where no definition can draw the distinction, never one taken from an evaluation case, and a "such as" clause that mirrors a case or a local term is removed.
- Define each requirement once at its owning layer. Keep evidence rules, design references, runtime capabilities and per-turn data distinguishable. Check conditional branches as well as the successful path.
- OpenAI generation prompts use concise task instructions and structured-output schemas where applicable. Reasoning effort is a model setting. Prompts specify the required result without requesting hidden reasoning.
- Jev receives relevant named state fields and independent typed questions. Each question states its inputs and judgment without relying on its hidden question ID. Criteria distinguish the available answers. Code validates responses and applies confidence thresholds, fallbacks and actions.
- Imported guidance must fit the exposed tools and catalog. CopilotKit's guide supplies the components and how to call them, while the application's prompt defines capabilities and evidence requirements.
- Verify changes with representative positive, negative, ambiguous, multilingual and injected-instruction inputs. Offline tests establish request structure and deterministic behavior. Authorized live evaluations establish observed model behavior, accuracy, latency and cost.
- After fixes, repeat the review against these requirements. Code, comments and documentation describe current behavior. Pending behavioral coverage belongs in `future-work.md`.

## Prompt ownership

| Task | Implementation |
|---|---|
| Scope, language, intent, reasoning effort, following the latest visual and searching as written | `apps/api/src/knowledge_assistant/chat/analysis.py`, `chat/prompts.py` |
| Passage relevance | `apps/api/src/knowledge_assistant/retrieval/search.py` |
| Proof of an answer's claims | `apps/api/src/knowledge_assistant/chat/proof.py` |
| Query refinement | `apps/api/src/knowledge_assistant/chat/analysis.py` |
| Table structure, column types and table queries | `apps/api/src/knowledge_assistant/tables/structure.py`, `tables/queries.py` |
| Grounded answers and `ShowVisual` | `apps/api/src/knowledge_assistant/chat/generation.py`, `chat/prompts.py` |
| Visual agent, beside CopilotKit's generative UI guide | `apps/api/src/knowledge_assistant/visualizations/visual_agent.py` |
| Conversation compaction, titles and coverage | `apps/api/src/knowledge_assistant/chat/memory.py`, `chat/titles.py`, `chat/coverage.py` |
| OCR, extraction, descriptions and suggestions | `apps/api/src/knowledge_assistant/indexing/` |
| Entity equivalence, document changes and conflicts | `apps/api/src/knowledge_assistant/indexing/resolve.py`, `changes.py`, `conflicts.py` |
| Saved-memory extraction | `apps/api/src/knowledge_assistant/personal_memory/engine.py`, the extraction request `MemoryModel` sends in place of Mem0's |
| Quality evaluation and issue detection | `evaluation/run.py`, `evaluation/kg_eval.py`, MLflow's pinned scorer templates, `infra/mlflow/monitoring.py` |

The provider guidance describes instruction hierarchy, clear context boundaries and task-specific evaluations. Jev's state and typed-question contracts guide decision prompts. [OpenAI prompt engineering](https://developers.openai.com/api/docs/guides/prompt-engineering), [OpenAI reasoning guidance](https://developers.openai.com/api/docs/guides/reasoning-best-practices), [TypeSafe state](https://docs.typesafe.ai/concepts/state), [TypeSafe questions](https://docs.typesafe.ai/primitives).
