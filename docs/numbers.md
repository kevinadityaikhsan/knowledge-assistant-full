# How numbers are handled

Every number has one exact value. Its notation is read once, where it enters, and every number leaves in English notation: a decimal point and commas between thousands, in either answer language.

```mermaid
flowchart LR
  classDef data fill:#fff6df,stroke:#b7791f,color:#3b2900
  classDef code fill:#eef1f5,stroke:#5b6472,color:#1d2430
  classDef llm fill:#e3edfc,stroke:#2f6cbf,color:#0f2f5e

  sheet[/"Excel cell<br>0.1607125 shown as 16.1%"/]:::data --> scale["Read on the scale<br>the sheet shows"]:::code
  written[/"Number written as text<br>1.250.000,50"/]:::data --> proof["Read in the notation<br>its file proves"]:::code
  page[/"Number on a page"/]:::data --> copy["Written in English notation,<br>told when its source uses the decimal comma"]:::llm

  scale --> exact[("Exact value<br>16.07125 · 1250000.5")]:::data
  proof --> exact
  exact --> sql["Sort, sum and compare<br>with SQL"]:::code
  sql --> round["Show the decimals its source shows,<br>more where values that differ look equal"]:::code
  round --> answer(["Answer and chart<br>16.1% in English and Indonesian"]):::data
  copy --> answer
```

| Number | Read as | Shown as |
|---|---|---|
| Cell with a number format | the value on the scale it shows: `0.1607125` in percent is 16.07125, and `1500000` in millions is 1.5 | as the sheet shows it: 16.1% |
| Cell or text without a format | as written | as written: 0.1234, 1.0832, 5.75 |
| Sum or difference of cells, worked out in SQL | exactly: 47.3704 − 44.94265 is 2.42775 | at the decimals the cells show: 2.4 |
| Values of one measure in one reply that differ but show alike | exactly | with the fewest more decimals that part them, never past their own: 5.02 and 4.96, not 5.0 and 5.0 |
| Long calculation without a format | exactly | with three digits and at least one decimal: 0.161, 16.1 |
| `1.250.000`, `12,5`, `1,250.50` | in the only notation that fits | in English notation: 1,250,000, 12.5, 1,250.50 |
| `1.250` with nothing around it that proves its notation | text, which is quoted and never calculated with | as written |
| `007`, `LOT 12` | text | as written |

`documents/number_formats.py` holds the rules of worksheet formats, `tables/display.py` how query replies and charts show values, `documents/notation.py` the two notations, and `tests/test_numbers.py` follows each case from its source to its value.
