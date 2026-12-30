import { expect, test } from "@playwright/test";

import { excelReference, formatDuration, formatUsd, printedSigns, sheetRanges } from "../src/lib/format";

test("durations round cleanly across second and minute boundaries", () => {
  for (const [value, formatted] of [
    [0, "0 ms"], [12.8, "13 ms"], [999.9, "1.0 s"], [1500, "1.5 s"],
    [59949, "59.9 s"], [59950, "1 min 00 s"], [119999, "2 min 00 s"],
    [122000, "2 min 02 s"], [null, "–"],
  ] as const) expect(formatDuration(value)).toBe(formatted);
});

test("cost precision distinguishes tiny positive costs from zero", () => {
  expect(formatUsd(undefined)).toBe("–");
  expect(formatUsd(0)).toBe("$0.00");
  expect(formatUsd(0.000001)).toBe("<$0.0001");
  expect(formatUsd(0.0001)).toBe("$0.0001");
  expect(formatUsd(0.04)).toBe("$0.04");
  expect(formatUsd(0.04, 4)).toBe("$0.0400");
});

test("indexing durations use whole seconds without changing the chat precision", () => {
  expect(formatDuration(12200, 0)).toBe("12 s");
  expect(formatDuration(12600, 0)).toBe("13 s");
  expect(formatDuration(59500, 0)).toBe("1 min 00 s");
  expect(formatDuration(81000, 0)).toBe("1 min 21 s");
  expect(formatDuration(230.9, 0)).toBe("0 s");
  expect(formatDuration(499.9, 0)).toBe("0 s");
  expect(formatDuration(500, 0)).toBe("1 s");
  expect(formatDuration(900, 0)).toBe("1 s");
  expect(formatDuration(0, 0)).toBe("0 s");
  expect(formatDuration(12200)).toBe("12.2 s");
});

test("worksheet cells read as Excel ranges, adjacent cells and rows joined, copied with their sheet", () => {
  expect(sheetRanges({ cells: ["E2677", "F2677", "E2678", "F2678", "E2933"], cell_range: "A7:G3079" })).toEqual(["E2677:F2678", "E2933"]);
  expect(sheetRanges({ cells: ["A9", "C9", "AA9", "Z9"], cell_range: "A7:AA99" })).toEqual(["A9", "C9", "Z9:AA9"]);
  expect(sheetRanges({ cells: [], cell_range: "A7:G3079" })).toEqual(["A7:G3079"]);
  expect(sheetRanges({ cell_range: "A12:B24" })).toEqual(["A12:B24"]);
  expect(excelReference("Table 1", "E2677:F2678")).toBe("'Table 1'!E2677:F2678");
  expect(excelReference("Bob's sheet", "A1")).toBe("'Bob''s sheet'!A1");
});

test("a sign an answer prints is escaped, while quotations and code keep their marks", () => {
  for (const [written, escaped] of [
    [">5 mg per day\n\n>ULN: repeat", "\\>5 mg per day\n\n\\>ULN: repeat"],
    ["> 5 mg per day\n> Rp 5.000", "\\> 5 mg per day\n\\> Rp 5.000"],
    ["> ULN: repeat\n> three doses", "\\> ULN: repeat\n\\> three doses"],
    ["> **ULN**: repeat the **test**\n> **Normal**", "\\> **ULN**: repeat the **test**\n\\> **Normal**"],
    ["- >65 years\n  1. > ULN", "- \\>65 years\n  1. \\> ULN"],
    ["2*500 mg or 4*250 mg, **=B2*C2*D2**", "2\\*500 mg or 4\\*250 mg, **=B2\\*C2\\*D2**"],
    ["at \\\\fs01\\HR", "at \\\\\\fs01\\HR"],
    ...["> **Keep it.**\n>\n> 15 years", "> “Keep it.”", "`2*3`", "```\n>5\n2*3\n```", "**a** *b*\n* c", "a > b", "C:\\HR", "\\\\\\\\fs01"].map((text) => [text, text]),
  ]) expect(printedSigns(written)).toBe(escaped);
});
