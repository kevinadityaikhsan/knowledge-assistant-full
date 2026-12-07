# Visual agent on the CopilotKit standard catalog

Replaces the answer agent's Visualize, CompareClauses and sandbox tools with one visual agent that writes A2UI surfaces from CopilotKit's standard catalog. The server fills the data and checks it before anything renders.

## Flow

```mermaid
flowchart LR
  q([Question]) --> a["Answer agent<br>prose, RunSql"]
  a -- "ShowVisual: point, query keys, source numbers" --> v["Visual agent<br>CopilotKit guide and catalog"]
  v -- "A2UI operations" --> s["Server<br>fills data, checks honesty and catalog"]
  s -- "refusal with reason" --> v
  s -- "generative-ui-surface activity" --> a
  a --> r([Answer sentence, visual, details])
```

1. The browser's `CopilotKitProvider` gets `generativeUI={{ ui, theme }}`: `ui` is `standardUI` without Map, Svg, media and forms that submit, and `theme` maps the `--a2ui-*` variables to the app's colours. The provider sends the catalog in `forwardedProps.copilotkit.ui`, and CopilotKit's runtime adds its own A2UI guide (`buildGenerativeUIPrompt`) to the run's context.
2. The answer agent writes the answer sentence, queries tables with RunSql, then calls `ShowVisual` with the point to show and the query keys and source numbers it rests on. After the visual it writes the details, never repeating the visual or naming its place. An answer holds one visual, and one that ends without the visual the user asked for is asked for it once.
3. The visual agent reads CopilotKit's guide and catalog from the run, the brief, the queried rows with a profile of each value column (smallest, largest, spread against their size, kind) and the cited passages. A query whose value columns are periods is also offered with a row per period, for a line, and one value by two labels with a column per second label, for stacked bars and grids. It writes one surface as A2UI operations, binding chart data with `{"@path": "/q1"}` and table rows with a row template rather than copying numbers.
4. The server checks the surface and fills its data:
   - every component and prop against the catalog schema the run carries;
   - every bound path to a query the answer ran, filled in the data model with each value at the decimals its source shows, as plain text for charts (`4.0`) and grouped text for tables (`6,642,757`);
   - every number written into the surface against the queries and passages;
   - honest charts: a bar or area axis that includes zero, bars whose spread is visible at that scale, a pie or donut of at most six parts, and stacked series that never include their own total.

   A failed check returns its reason and options, and the visual agent corrects it once; a second failure leaves the answer in prose.
5. The server emits the surface as one `generative-ui-surface` activity snapshot in CopilotKit's format (`createSurfaceWriter`), at the place of the call, and stores its operations with the answer. History and replays send the same snapshot, and the browser validates it again before it renders.

## Follow-up edits

A message that changes the latest visual gets the tables its queries read again under the same aliases, so the answer re-queries what the change needs, and gives the visual agent that surface's operations as its baseline. It writes a new surface, since a chat surface is not changed by a later reply.

## Removed

- The answer prompt's Visualize, CompareClauses and diagram rules, and the tools themselves.
- `visualizations/charts.py` and `design.py` drawing rules, the ECharts renderer and dependency, and the clause matrix renderer with its filter and Verbatim/Scannable switch.
- The sandbox (`generateSandboxedUi`, Open Generative UI) with its saved control state, its endpoint and the frontend-tool acknowledgement path, `open-intelligent-ui`, the `mcp` library, Chart.js, d3 and dagre.
- Visuals stored with earlier answers, by hand, keeping their text.

Kept: the server's query checks, Jev's visual-expected decision, the Visualize toggle, citations in prose only, and tracing with a span for the visual agent.

## Checks

- Offline: the surface checks, data filling and profile on cases from at least three documents and both languages; the answer and visual prompts as assembled; the browser rendering of stored surfaces at 1280 px and 390 px in both themes.
- Live, within the agreed budget: the same five questions as the earlier check, compared with today's screenshots.

## Quality bar

Each change is judged on the cases in `evaluation/visual_answers.json`, rendered at 1440 and 390 px in both themes by `apps/web/scripts/evaluate-visualizations.mjs`.

| Measure | How it is read | Pass |
|---|---|---|
| Answers the question | Your rating of each rendered answer, with a rubric judge between your reviews | Every case rated as answering |
| One point | The prose's point is the visual's most prominent feature | Every drawn case |
| Compact | Visible text blocks and repeated values or sources, from the DOM; answer height at 1440 × 900 | No value or source shown twice; a single visual fits one viewport with its prose |
| Grounded | The surface's numbers come from a query or a cited passage, and the prose's from those, the question or the visual | No untraceable number |
| Follow-ups | Scripted conversations reach the intended visual | Every conversation |
| Speed and cost | Answer-model turns, visual-agent calls, first token, total time, input tokens and cost per answer | One visual-agent call for most visuals, and no answer slower or dearer than it was with the earlier visual path |

The judge and your ratings use one rubric, 0 to 5 on each line: answers the question as asked; makes the prose's point the most visible thing; can be read in five seconds; nothing is repeated or unneeded; no chart errors (wrong form, cut bars, unreadable labels, wrong units).

## Principles

| Principle | Basis |
|---|---|
| **The question and the data decide the form.** The visual agent picks the form from the point and each column's profile, and the server refuses a form that misleads. | Saket, Endert and Demiralp: which chart works depends on the task. |
| **One place computes.** SQL selects and computes the data, and code reshapes it; the visual only encodes the result. | Data Formulator 2 separates transformation from encoding. |
| **Words and picture make one point.** The prose's point is the visual's most prominent feature, and the prose never repeats the visual. | Kim, Setlur and Agrawala: when caption and chart disagree, readers take away the chart's most prominent feature. |
| **Declare, then check.** The server checks the surface against the data and the catalog, and a failed check returns its reason. | AGENTS.md: code checks what can be checked exactly. |
| **Compact by default.** Draw when it helps; everything else is one action away. | Hearst and Tory: about 40% preferred no charts in chat, and most who wanted charts wanted context. |
| **Judge what people see.** Cases are judged on rendered answers. | The VisEval rubric; CoDA's visual evaluator. |

## References

- Saket, Endert and Demiralp, [Task-Based Effectiveness of Basic Visualizations](https://arxiv.org/abs/1709.08546)
- Wang et al., [Data Formulator 2](https://arxiv.org/abs/2408.16119)
- Kim, Setlur and Agrawala, [Towards Understanding How Readers Integrate Charts and Captions](https://hci.stanford.edu/publications/paper.php?id=429)
- Hearst and Tory, [Would You Like A Chart With That?](https://www.tableau.com/research/publications/would-you-chart-incorporating-visualizations-conversational-interfaces)
- [VisEval: A Benchmark for Data Visualization in the Era of Large Language Models](https://arxiv.org/abs/2407.00981)
- Chen et al., [CoDA: Agentic Systems for Collaborative Data Visualization](https://arxiv.org/abs/2510.03194)
