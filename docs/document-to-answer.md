# From a document to a cited answer

```mermaid
flowchart LR
  classDef data fill:#fff6df,stroke:#b7791f,color:#3b2900
  classDef code fill:#eef1f5,stroke:#5b6472,color:#1d2430
  classDef llm fill:#e3edfc,stroke:#2f6cbf,color:#0f2f5e
  classDef vec fill:#e2f5ea,stroke:#2f855a,color:#123d29
  classDef jev fill:#eee8fd,stroke:#6a4fc4,color:#2b1c63
  classDef group fill:none,stroke:#8a94a6,stroke-dasharray:4 4

  document[/Document/]:::data --> read[Read]:::llm --> facts[Extract facts]:::llm --> proof[Prove facts]:::code --> same{{Same thing?}}:::jev --> knowledge[(Knowledge)]:::data
  question[/Question/]:::data --> asked{{What is asked?}}:::jev --> search[3 searches]:::vec --> relevant{{Needed?}}:::jev --> answer[Cited answer]:::llm
  search -.-> knowledge
```

```mermaid
flowchart LR
  classDef data fill:#fff6df,stroke:#b7791f,color:#3b2900
  classDef code fill:#eef1f5,stroke:#5b6472,color:#1d2430
  classDef llm fill:#e3edfc,stroke:#2f6cbf,color:#0f2f5e
  classDef vec fill:#e2f5ea,stroke:#2f855a,color:#123d29
  classDef jev fill:#eee8fd,stroke:#6a4fc4,color:#2b1c63
  classDef group fill:none,stroke:#8a94a6,stroke-dasharray:4 4

  code[Code computes and checks]:::code ~~~ llm[Language model reads and writes]:::llm
  llm ~~~ vec[Embedding model compares meaning]:::vec ~~~ jev{{Jev judges one question}}:::jev
```

## 1. Document to knowledge

```mermaid
flowchart TB
  classDef data fill:#fff6df,stroke:#b7791f,color:#3b2900
  classDef code fill:#eef1f5,stroke:#5b6472,color:#1d2430
  classDef llm fill:#e3edfc,stroke:#2f6cbf,color:#0f2f5e
  classDef vec fill:#e2f5ea,stroke:#2f855a,color:#123d29
  classDef jev fill:#eee8fd,stroke:#6a4fc4,color:#2b1c63
  classDef group fill:none,stroke:#8a94a6,stroke-dasharray:4 4

  pdf[/PDF, Word, slides, images/]:::data --> read["Read each page<br>text, tables,<br>diagrams, charts"]:::llm
  sheet[/Excel, CSV/]:::data --> cells["Read every cell<br>values, formats,<br>merged headers"]:::code

  read --> cut["Cut into passages<br>one page each,<br>named by section"]:::code
  cells --> columns["Specify each sheet's tables<br>ranges, columns, row roles"]:::llm
  columns --> columncheck["Check the specification<br>against the cells"]:::code
  columncheck -- titles, notes and<br>the rest of each sheet --> cut

  cut --> meaning["Embed the meaning"]:::vec
  cut --> words["Index the words"]:::code
  cut --> facts["Extract entities and facts<br>each fact with its quote"]:::llm
  cut --> statements["Divide into statements<br>sentences, list items,<br>form fields"]:::llm
  statements --> aligned["Check each statement<br>against the passage"]:::code

  facts --> proof["Keep only proven facts<br>quote and numbers<br>found in the passage"]:::code
  proof --> factmeaning["Embed each fact"]:::vec
  proof --> names["Join identical<br>names and codes"]:::code
  names --> similar["Find similar names<br>and shared short names"]:::vec
  similar --> guard["Rule out different types,<br>codes and numbers"]:::code
  guard --> same{{"Same thing?"}}:::jev

  meaning --> passages[(Passages)]:::data
  words --> passages
  aligned --> passages
  factmeaning --> graphdb[(Knowledge graph)]:::data
  same --> graphdb
  columncheck --> tables[(SQL tables)]:::data

  passages --> before
  graphdb --> before
  tables --> before
  subgraph before[Before publishing]
    direction TB
    changes["What changed since<br>the version it replaces"]:::llm
    conflicts{{"Contradictions with<br>other documents?"}}:::jev
    starters["Questions<br>it can answer"]:::llm
  end
  class before group
  before --> publish([Open to search]):::data
```

## 2. What the knowledge looks like

Every fact leads back to the page that states it, and shared entities connect the facts.

```mermaid
flowchart LR
  classDef data fill:#fff6df,stroke:#b7791f,color:#3b2900
  classDef code fill:#eef1f5,stroke:#5b6472,color:#1d2430
  classDef llm fill:#e3edfc,stroke:#2f6cbf,color:#0f2f5e
  classDef vec fill:#e2f5ea,stroke:#2f855a,color:#123d29
  classDef jev fill:#eee8fd,stroke:#6a4fc4,color:#2b1c63
  classDef group fill:none,stroke:#8a94a6,stroke-dasharray:4 4

  authority(["Local authority<br>organization"]):::data
  team(["School Attendance<br>Support Team<br>department"]):::data
  barrier(["Area-wide barrier<br>to attendance<br>concept"]):::data
  page[/"School attendance<br>responsibilities<br>page 5"/]:::data

  authority --> first["responsible for"]:::code --> team
  team --> second["responsible for"]:::code --> barrier
  page -. states .-> first
  page -. states .-> second
```

## 3. Question to evidence

```mermaid
flowchart TB
  classDef data fill:#fff6df,stroke:#b7791f,color:#3b2900
  classDef code fill:#eef1f5,stroke:#5b6472,color:#1d2430
  classDef llm fill:#e3edfc,stroke:#2f6cbf,color:#0f2f5e
  classDef vec fill:#e2f5ea,stroke:#2f855a,color:#123d29
  classDef jev fill:#eee8fd,stroke:#6a4fc4,color:#2b1c63
  classDef group fill:none,stroke:#8a94a6,stroke-dasharray:4 4

  question[/Question and conversation/]:::data --> ask
  subgraph ask[Understand the question]
    direction TB
    q1{{"Could a document<br>answer it?"}}:::jev
    q2{{"Facts, files<br>or memory?"}}:::jev
    q3{{"Which<br>language?"}}:::jev
    q4{{"How much<br>reasoning?"}}:::jev
    q5{{"Continues the<br>last visual?"}}:::jev
    q6{{"Safe?"}}:::jev
    q7{{"Clear on<br>its own?"}}:::jev
    q8{{"Better as<br>a visual?"}}:::jev
  end
  class ask group
  ask -- not clear on its own --> rewrite["Complete it from the conversation,<br>split separate subjects"]:::llm
  rewrite --> clear
  ask -- clear --> clear[/Clear question/]:::data

  clear --> vector["Vector<br>passages close in meaning"]:::vec
  clear --> text["Full text<br>shared words and codes"]:::code
  clear --> fact["Facts<br>facts close in meaning"]:::vec
  clear --> table["Tables<br>closest worksheets"]:::vec
  table --> fits{{"Each worksheet:<br>does it hold the answer?"}}:::jev
  fits --> first{{"Compared together:<br>which one holds it?"}}:::jev

  vector --> fuse["Combine the searches,<br>keep the 40 best passages"]:::code
  text --> fuse
  fact --> fuse
  fuse --> relevant{{"Each passage:<br>does the answer need it?"}}:::jev
  relevant --> order["Most relevant first"]:::code

  order --> found{"Anything that<br>answers it?"}:::code
  first --> found
  found -- no, once --> refine["Write a better search<br>and go through it again"]:::llm
  refine --> clear
  found -- yes --> evidence[/Evidence/]:::data
```

## 4. Evidence to answer

```mermaid
flowchart TB
  classDef data fill:#fff6df,stroke:#b7791f,color:#3b2900
  classDef code fill:#eef1f5,stroke:#5b6472,color:#1d2430
  classDef llm fill:#e3edfc,stroke:#2f6cbf,color:#0f2f5e
  classDef vec fill:#e2f5ea,stroke:#2f855a,color:#123d29
  classDef jev fill:#eee8fd,stroke:#6a4fc4,color:#2b1c63
  classDef group fill:none,stroke:#8a94a6,stroke-dasharray:4 4

  evidence[/"Numbered passages<br>and tables"/]:::data --> write
  context[/"Conversation and<br>saved memories"/]:::data --> write
  known[/"Contradictions found<br>between these passages"/]:::data --> write
  write["Write the answer<br>from the evidence,<br>with a stronger model for visuals"]:::llm <--> tools
  subgraph tools[Checked tools]
    direction TB
    more["Search again for a fact<br>the passages lack"]:::vec
    sql["Calculate with SQL<br>on the original values"]:::code
    chart["Draw a chart<br>from a query result"]:::code
    clauses["Compare rules using<br>quotes found in the text"]:::code
  end
  class tools group
  write ---> cite["Link every source number<br>to its file, page or cells"]:::code
  cite --> answer([Cited answer]):::data
  answer --> coverage["Find the parts<br>left unanswered"]:::llm
```
