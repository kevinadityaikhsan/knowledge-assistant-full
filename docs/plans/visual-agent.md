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

1. The browser's `CopilotKitProvider` gets `generativeUI={{ ui, theme }}`: `ui` is `standardUI` without Map, media and forms that submit, and `theme` maps the `--a2ui-*` variables to the app's colours. The provider sends the catalog in `forwardedProps.copilotkit.ui`, and CopilotKit's runtime adds its own A2UI guide (`buildGenerativeUIPrompt`) to the run's context.
2. The answer agent writes the answer sentence, queries tables with RunSql, then calls `ShowVisual` with the point to show and the query keys and source numbers it rests on. After the visual it writes the details, never repeating the visual or naming its place. An answer holds one visual, and one that ends without the visual the user asked for is asked for it once.
3. The visual agent reads CopilotKit's guide and catalog from the run, the brief, the queried rows with a profile of each value column (smallest, largest, spread against their size, kind) and the cited passages. A query whose value columns are periods is also offered with a row per period, for a line, and one value by two labels with a column per second label, for stacked bars and grids. It writes one surface as A2UI operations, binding chart data with `{"@path": "/q1"}` and table rows with a row template rather than copying numbers.
4. The server checks the surface and fills its data:
   - every component and prop against the catalog schema the run carries;
   - every bound path to a query the answer ran, filled in the data model with each value at the decimals its source shows, as numbers for charts and grouped text for tables (`6,642,757`);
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
- Live: whole answers with `check_visual_answers.py`, on its 10 visuals and 5 flowcharts, with `check_visual_agent.py` replaying a failing answer's request to the visual agent alone.

## Design rules

How the visual agent turns a point and its data into a visual, each rule with its basis. A rule that code can check exactly is a server check; the rest are the visual agent's instructions. Chart parameters are CopilotKit's (`chartType`, `layout`, `stacked`, `yAxis`, `series` with `color`, `showValueLabels`, `showLegend`, `format`, `height`).

### Choosing the form

| The point is about | Form | Basis |
|---|---|---|
| One or two numbers | A sentence, or a headline figure: a Card with a Caption and a Title bound to one cell | Few: for a number or two, written language communicates best. |
| Exact values to look up, such as a listing asked for as a table | A table; a point that compares, ranks or follows values is charted from the columns that carry it, whatever else the query holds | Few: tables serve looking up individual values and precision, graphs serve patterns. |
| Comparing or ranking categories | Bars from zero, horizontal when labels are long or there are many bars; which categories changed most between two periods as bars of the change, ranked | Cleveland and McGill: position on a common scale and length are read most accurately; EU data visualisation guide and Morningstar on horizontal bars for long labels. |
| Values whose differences are small next to their size | A dot plot (scatter) or line with an axis fitted to the values, or each value's difference from a reference | Correll, Bertini and Franconeri: truncating a bar axis exaggerates differences; Cleveland dot plots encode by position, so they need no zero. |
| Change over periods | A line, at most about four to six series, over every period between the two the question names, which the answer model queries | FT Visual Vocabulary; CDC and EU guides on line counts. |
| Parts of one whole | Stacked bars for the parts of several wholes; a pie or donut for one whole of a few parts | Flourish after the FT Vocabulary; Talbot et al.: only the bottom segment of a stack shares a baseline, so stacking suits the whole, and grouped bars suit comparing the parts. |
| Comparing the parts across categories | Grouped bars on one baseline | Talbot et al. and Cleveland and McGill: aligned bars are read far more accurately than stacked ones. |
| Steps or rules without branches, or a comparison of passages | A list or a table of text | Few: text and tables carry what has no quantity. |
| A process that branches on conditions | A flowchart: the agent names its boxes and branches through `draw_flowchart`, and the web draws them top to bottom with Mermaid's ELK layout | FT Visual Vocabulary's flow category; ELK's layered layout keeps each branch on its own line. |
| Several series that each matter, more than about four to six | Small multiples: a `Grid` of small Charts with the same axis range | Tufte and the CDC and EU guides: one chart per series keeps each readable where one chart would tangle them. |
| A few key figures with their labels | Label and value pairs: a `Row` of a Caption and a value, or a `List` of key-value rows | CopilotKit's guide recommends these for label and value pairs; Few on numbers as text. |
| How a figure is computed from the reader's own numbers | A calculator: inputs bound to the data model, the formula shown with `Math`, the result computed with `calc` | CopilotKit's `Math` typesets the formula the passage states, so the reader can check the result. |

### Encoding

| Rule | Where | Basis |
|---|---|---|
| Bars and areas start at zero, and near-equal bars take another form | Server check | Correll, Bertini and Franconeri; Cleveland and McGill. |
| One unit per axis | Server check | One axis cannot read two measures. |
| Percentages already on a 0 to 100 scale are not drawn with `format: "percent"`, which reads values as fractions | Server check | CopilotKit's Chart schema: with percent, 0.4 shows as 40%. |
| Categories without a natural order are sorted by their first value, largest first; periods and ordered labels keep their order | Server, from the label column's type | EU guide and ONS service manual on sorting; Few. |
| Value labels where the reader needs the exact figures and the marks are few: one series of up to about eight bars, or one headline figure. Lines, scatters and charts of several series leave values to their tooltips and the axis. An unstacked bar of zero and a pie's slices are labelled unless value labels are turned off | Visual agent, and the web chart for zeros and pies | Think-cell and the EU guide: label directly when few points, fall back when labels crowd; Knaflic on decluttering. |
| Series and category labels keep the source's words, leaving out only words every label shares | Visual agent | A shortened label can name another category than the source's. |
| A legend only for two or more series, never alongside labels that already name them | Visual agent (`showLegend`) | Yellowfin and the EU guide: a legend or labels, not both; no legend for one series. |
| The series the point is about takes the accent colour and the others a muted one | Visual agent (`series[].color`) | EU guide and Knaflic on highlighting one series. |
| The title states what the visual shows; the answer's prose states the point once, and the visual makes that same point most visible | Visual agent and answer model | Kim, Setlur and Agrawala: readers take away the feature both caption and chart stress. |
| A drawing is at most 340 px wide and shrinks with the column (`width: "min(100%, 340px)"`), and every box and label lies inside its `viewBox` | Server check for the bounds, visual agent for the width | A wider drawing is clipped or its text shrinks to unreadable on a phone. |
| A `Card` only for an interactive panel such as a calculator; charts, tables and text need none | Visual agent | CopilotKit's guide. |
| Exact values stay reachable without hover: in the answer's prose for the key figure, and in a table when the reader needs many | Visual agent and answer model | WCAG 1.4.13 and the EU accessibility guidance: hover-only values exclude keyboard, touch and screen reader users; downloads have no hover. |

### Sources

- Cleveland and McGill, Graphical Perception (1984), summarised in [Heer and Bostock's replication notes](https://info3312.infosci.cornell.edu/slides/04-graphical-perception.html)
- Talbot, Setlur and Anand, [Four Experiments on the Perception of Bar Charts](https://www.tableau.com/research/publications/four-experiments-perception-bar-charts)
- Correll, Bertini and Franconeri, [Truncating the Y-Axis: Threat or Menace?](https://arxiv.org/abs/1907.02035)
- Kim, Setlur and Agrawala, [Towards Understanding How Readers Integrate Charts and Captions](https://hci.stanford.edu/publications/paper.php?id=429)
- Kosara and Skau, [Arcs, Angles, or Areas: Individual Data Encodings in Pie and Donut Charts](https://www.tableau.com/research/publications/arcs-angles-or-areas-individual-data-encodings-pie-and-donut-charts)
- Few, [Effective Chart Design](https://faculty.cc.gatech.edu/~stasko/7450/13/Notes/few.pdf) and Show Me the Numbers
- Financial Times, [Visual Vocabulary](https://github.com/Financial-Times/chart-doctor/blob/main/visual-vocabulary/README.md)
- EU data visualisation guide: [direct labelling](https://data.europa.eu/apps/data-visualisation-guide/direct-labelling), [number of series](https://data.europa.eu/apps/data-visualisation-guide/number-of-series), [sorting bars](https://data.europa.eu/apps/data-visualisation-guide/sorting-bars), [vertical versus horizontal bars](https://data.europa.eu/apps/data-visualisation-guide/vertical-versus-horizontal-bars), [accessible interactive visualisation](https://data.europa.eu/apps/data-visualisation-guide/accessible-interactive-data-visualisation)
- ONS service manual, [ordering in charts](https://service-manual.ons.gov.uk/data-visualisation/guidance/ordering-in-charts)
- Think-cell, [text, labels and legends](https://think-cell.com/en/order/academics/becoming-visual/1/textlabels)
- Storytelling with Data, [avoiding the spaghetti graph](https://www.storytellingwithdata.com/blog/2013/03/avoiding-spaghetti-graph)
- W3C, [Understanding SC 1.4.13: Content on Hover or Focus](https://w3c.github.io/wcag21/understanding/content-on-hover-or-focus)

## Quality bar

Each change is judged on the cases of `evaluation/visual_answers.json` with `check_visual_answers.py`, every drawn surface rendered at 1440 and 390 px with `visual-report.spec.ts`.

| Measure | How it is read | Pass |
|---|---|---|
| Answers the question | Your rating of each rendered answer | Every case rated as answering |
| One point | The prose's point is the visual's most prominent feature | Every drawn case |
| Compact | Visible text blocks and repeated values or sources, from the DOM; answer height at 1440 × 900 | No value or source shown twice; a single visual fits one viewport with its prose |
| Grounded | The surface's numbers come from a query or a cited passage, and the prose's from those, the question or the visual | No untraceable number |
| Follow-ups | Scripted conversations reach the intended visual | Every conversation |
| Speed and cost | Answer-model turns, visual-agent calls, first token, total time, input tokens and cost per answer | One visual-agent call for most visuals, and no answer slower or dearer than it was with the earlier visual path |

The judge and your ratings use one rubric, 0 to 5 on each line: answers the question as asked; makes the prose's point the most visible thing; can be read in five seconds; nothing is repeated or unneeded; no chart errors (wrong form, cut bars, unreadable labels, wrong units).

## Next: an orchestrated visual agent

The visual agent alone draws an allowed form far more often than whole answers do, and the misses come from what the answers query and ask for, as [validation.md](../validation.md#answers-with-visuals) records.

One agent now reads CopilotKit's whole guide and catalog, the rows and the passages, and decides the form, the bindings and every coordinate in one call. Its context grows with each component the catalog offers, and the measured faults sit where the jobs blur: forms chosen against the data, labels that collide in drawings, and follow-ups rebuilt from raw operations. The plan splits the work into stages that each see only what their job needs, keeps every CopilotKit component available, and lets code do what can be computed.

```mermaid
flowchart LR
  b([Brief]) --> d["Data<br>code: views, profiles, units"]
  b --> c["Content<br>agent: items, rows or a decision graph from passages"]
  d --> p["Planner<br>agent: form, components, bindings"]
  c --> p
  p --> pc{"Plan check<br>code"}
  pc -- "fault" --> p
  pc --> m["Builder<br>agent with the chosen components' schemas,<br>or a code compiler"]
  m --> sc{"Surface check<br>code"}
  sc -- "fault" --> m
  sc --> rc{"Render check<br>browser"}
  rc -- "fault" --> m
  rc --> v([Visual])
```

| Stage | Done by | Reads | Writes |
|---|---|---|---|
| Data | Code, as now | The answer's query results | Views, profiles, units and order |
| Content | Agent, for visuals from passages | The cited passages | Typed content: items, table rows or a decision graph, each part with its source number |
| Planner | Agent | The point, the profiles without rows, one line on each of the catalog's components, the design rules | A typed visual plan: form, components, bindings, encoding and title |
| Plan check | Code | The plan | Faults the planner corrects: a missing path, mixed units, a form the data contradicts |
| Builder | Agent, or code where a form has one right layout | The plan and the full schemas of the components it names, cut from the catalog | A2UI operations |
| Surface check | Code, as now | The operations | Faults the builder corrects |
| Render check | The app's renderer in a headless browser | The rendered surface | Measured overflow, clipping and overlap, from the browser's own boxes |

- Each handoff is a typed model checked where it enters, and each fault returns to the stage that owns it, at most twice; a visual still unfinished leaves the answer in prose.
- Each stage has its own time limit and trace span, and a visual has a total budget of calls and seconds.
- The planner sees every component as a line, so the catalog stays whole while the builder's context holds only the schemas the visual uses.

### Flowcharts

A decision an employee needs to follow, such as when to report an accident, is a flowchart, and its layout is computable.

- Built: the visual agent writes a decision graph through `draw_flowchart`, `visualizations/flowchart.py` checks it, and the web's `Flowchart` draws it with Mermaid's ELK layout, as `docs/architecture.md` describes.
- Each node names the passage it rests on.
- Its 5 cases come from decisions in the corpus: RIDDOR reporting and its exemptions, medicine for a pupil under 16, removal from the classroom and persistent absence, each drawn flowchart scored by the situations it routes to their written outcomes.

### Follow-ups

- The visual plan is saved with the visual, beside its operations.
- A follow-up goes to an editor agent that writes typed edit actions, such as filter rows, sort, change the form, add a series or show as a table, and code applies them to the saved plan before the builder and the checks run again. No agent edits a saved surface's JSON.
- The answer model keeps reading the visual's compact summary, and the plan is the one record of the visual between turns and agents.

### Experiments

Each runs on the same cases as the current agent, failing cases first, with every drawn surface rendered:

1. The current agent with the full catalog, as the baseline.
2. Planner and builder, with the builder's schemas cut to the chosen components.
3. The flowchart compiler against flowcharts drawn by the model.
4. The render check: the faults it finds that the code checks miss.
5. Follow-ups through plan edits against follow-ups rebuilt from operations.
6. Whole answers on `evaluation/visual_answers.json` before any change is kept.

A stage is kept only where it beats the baseline on the cases, at a latency and cost the answer can carry.

### References for the plan

- Goswami et al., [PlotGen](https://arxiv.org/abs/2502.00988v1): a planner, a code generator and numeric, lexical and visual feedback agents.
- [NL2Dashboard](https://arxiv.org/pdf/2601.06126): a planner, a coder and a critic that judges each chart.
- [Multimodal DeepResearcher](https://arxiv.org/pdf/2506.02454): an actor and a critic reading the rendered chart, at most three rounds.
- [METAL](https://arxiv.org/pdf/2502.17651v1) and [MultiVis-Agent](https://arxiv.org/html/2601.18320): generation with visual critique and rule validation.
- yWorks, [interactive AI-generated diagrams](https://www.yworks.com/blog/interactive-ai-generated-diagrams), and [graph model generation from text](https://arxiv.org/pdf/2508.00255): the model writes the graph, a layout engine places it, and the graph is validated first.
- [VisTalk](https://www.microsoft.com/en-us/research/uploads/prod/2022/08/vistalk.pdf), [ChartEditBench](https://arxiv.org/pdf/2602.15758) and [multi-turn text-to-vis](https://arxiv.org/pdf/2605.29692): follow-ups as edit actions on a kept specification.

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
