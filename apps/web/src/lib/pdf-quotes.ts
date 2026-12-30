import search, { type Match } from "approx-string-match";

import type { Quote } from "@/lib/types";

/** A marked area, as percentages of its page. */
export interface Box {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** A word read from a drawn page, and where it stands. */
export interface Word {
  text: string;
  box: Box;
}

/** Where a quote sits on a page, nowhere when the page does not hold it, and how far the words around it agree there, from 0 to 1. */
export interface Placed {
  quote: Quote;
  boxes: Box[];
  agreed: number;
}

const LETTER = /[\p{L}\p{N}]/u;
// The share of a quote's letters that reading a drawn page may get wrong.
const MISREAD = 0.05;

/** A quote's letters and digits alone, which is how it is found across lines, hyphens and columns. */
export function letters(text: string): string {
  return [...text.normalize("NFKC").toLowerCase()].filter((char) => LETTER.test(char)).join("");
}

function digits(text: string): string {
  return text.replace(/\P{N}/gu, "");
}

/** The share of the wanted letters that the text holds in order. */
function alike(text: string, wanted: string): number {
  return text ? 1 - search(text, wanted, wanted.length)[0].errors / wanted.length : 0;
}

/** Where the words stand, those that stand more than once where most of the words around them agree. */
function places(page: string, quote: Quote, misread = 0): { matches: Match[]; agreed: number } {
  const wanted = letters(quote.text);
  const before = letters(quote.before ?? "");
  const after = letters(quote.after ?? "");
  // A misread letter still finds its sentence, but another number is another statement.
  const found = (wanted ? search(page, wanted, Math.floor(wanted.length * misread)) : [])
    .filter(({ start, end }) => digits(page.slice(start, end)) === digits(wanted))
    .map((match) => {
      const sides = [
        ...(before ? [alike(page.slice(Math.max(0, match.start - before.length), match.start), before)] : []),
        ...(after ? [alike(page.slice(match.end, match.end + after.length), after)] : []),
      ];
      return { match, agreed: sides.length ? sides.reduce((sum, side) => sum + side) / sides.length : 1 };
    });
  const agreed = Math.max(0, ...found.map((each) => each.agreed));
  const matches: Match[] = [];
  for (const each of found) {
    // One misread place can match with several ends.
    if (each.agreed === agreed && each.match.start >= (matches.at(-1)?.end ?? 0)) matches.push(each.match);
  }
  return { matches, agreed };
}

/** Where each quote sits in a page's text layer. */
export function quoteBoxes(layer: HTMLElement, quotes: Quote[]): Placed[] {
  let page = "";
  const chars: { node: Text; offset: number }[] = [];
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    for (let offset = 0; offset < node.data.length; offset++) {
      for (const char of letters(node.data[offset])) {
        page += char;
        chars.push({ node, offset });
      }
    }
  }
  const bounds = layer.getBoundingClientRect();
  return quotes.map((quote) => {
    const { matches, agreed } = places(page, quote);
    const boxes: Box[] = [];
    for (const { start, end } of matches) {
      // One range per text run, since a range across runs also covers the gaps between columns.
      for (let at = start; at < end;) {
        const { node } = chars[at];
        let last = at;
        while (last + 1 < end && chars[last + 1].node === node) last++;
        // A run without other words is marked whole, as its first sign can be the > of a limit.
        const whole = chars[at - 1]?.node !== node && chars[last + 1]?.node !== node;
        const range = document.createRange();
        range.setStart(node, whole ? node.data.search(/\S/) : chars[at].offset);
        range.setEnd(node, whole ? node.data.trimEnd().length : chars[last].offset + 1);
        for (const rect of range.getClientRects()) {
          boxes.push({
            left: ((rect.left - bounds.left) / bounds.width) * 100, top: ((rect.top - bounds.top) / bounds.height) * 100,
            width: (rect.width / bounds.width) * 100, height: (rect.height / bounds.height) * 100,
          });
        }
        at = last + 1;
      }
    }
    return { quote, boxes, agreed };
  });
}

function around(one: Box, other: Box): Box {
  const left = Math.min(one.left, other.left);
  const top = Math.min(one.top, other.top);
  return {
    left, top,
    width: Math.max(one.left + one.width, other.left + other.width) - left,
    height: Math.max(one.top + one.height, other.top + other.height) - top,
  };
}

/** Lines read apart from each other, each put after the line right above it, as the wrapped lines of a table's cell. */
export function inColumns(lines: Word[][]): Word[][] {
  const columns: { words: Word[]; at: Box }[][] = [];
  const placed = lines.filter((words) => words.length).map((words) => ({ words, at: words.map(({ box }) => box).reduce(around) }));
  for (const line of placed.sort((one, other) => one.at.top - other.at.top)) {
    const { left, top, width, height } = line.at;
    const above = columns.filter((column) => {
      const { at } = column.at(-1)!;
      const gap = top - at.top - at.height;
      return at.left < left + width && left < at.left + at.width && gap >= -at.height / 2 && gap < height;
    }).sort((one, other) => other.at(-1)!.at.top - one.at(-1)!.at.top)[0];
    if (above) above.push(line);
    else columns.push([line]);
  }
  return columns.flat().map(({ words }) => words);
}

/** Where each quote sits among the words read from a drawn page, given line by line. */
export function wordBoxes(lines: Word[][], quotes: Quote[]): Placed[] {
  let page = "";
  const chars: { line: number; box: Box }[] = [];
  lines.forEach((words, line) => words.forEach(({ text, box }) => {
    for (const char of letters(text)) {
      page += char;
      chars.push({ line, box });
    }
  }));
  return quotes.map((quote) => {
    const { matches, agreed } = places(page, quote, MISREAD);
    const boxes: Box[] = [];
    for (const { start, end } of matches) {
      // One mark per line, from its first quoted word to its last.
      let marked = -1;
      for (const { line, box } of chars.slice(start, end)) {
        boxes.push(line === marked ? around(boxes.pop()!, box) : box);
        marked = line;
      }
    }
    return { quote, boxes, agreed };
  });
}
