import search from "approx-string-match";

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

/** Where quotes sit on a page, and the quotes it does not hold. */
export interface Placed {
  boxes: Box[];
  missing: string[];
}

// Markdown around a quote's words: tags, link targets and emphasis.
const MARKUP = /<[^>]*>|\]\([^)]*\)/g;
const LETTER = /[\p{L}\p{N}]/u;
// The share of a quote's letters that reading a drawn page may get wrong.
const MISREAD = 0.05;

/** A quote's letters and digits alone, which is how it is found across lines, hyphens and columns. */
export function letters(text: string): string {
  return [...text.replace(MARKUP, " ").normalize("NFKC").toLowerCase()].filter((char) => LETTER.test(char)).join("");
}

/** Where each quote sits in a page's text layer, and the quotes the page's text does not hold. */
export function quoteBoxes(layer: HTMLElement, quotes: string[]): Placed {
  let page = "";
  const places: { node: Text; offset: number }[] = [];
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    for (let offset = 0; offset < node.data.length; offset++) {
      for (const char of letters(node.data[offset])) {
        page += char;
        places.push({ node, offset });
      }
    }
  }
  const bounds = layer.getBoundingClientRect();
  const boxes: Box[] = [];
  const missing: string[] = [];
  for (const quote of quotes) {
    const wanted = letters(quote);
    const start = wanted ? page.indexOf(wanted) : -1;
    if (start < 0) {
      missing.push(quote);
      continue;
    }
    // One range per text run, since a range across runs also covers the gaps between columns.
    const end = start + wanted.length - 1;
    for (let at = start; at <= end;) {
      const { node } = places[at];
      let last = at;
      while (last < end && places[last + 1].node === node) last++;
      const range = document.createRange();
      range.setStart(node, places[at].offset);
      range.setEnd(node, places[last].offset + 1);
      for (const rect of range.getClientRects()) {
        boxes.push({
          left: ((rect.left - bounds.left) / bounds.width) * 100, top: ((rect.top - bounds.top) / bounds.height) * 100,
          width: (rect.width / bounds.width) * 100, height: (rect.height / bounds.height) * 100,
        });
      }
      at = last + 1;
    }
  }
  return { boxes, missing };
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
export function wordBoxes(lines: Word[][], quotes: string[]): Placed {
  let page = "";
  const places: { line: number; box: Box }[] = [];
  lines.forEach((words, line) => words.forEach(({ text, box }) => {
    for (const char of letters(text)) {
      page += char;
      places.push({ line, box });
    }
  }));
  const digits = (text: string) => text.replace(/\P{N}/gu, "");
  const boxes: Box[] = [];
  const missing: string[] = [];
  for (const quote of quotes) {
    const wanted = letters(quote);
    // A misread letter still finds its sentence, but another number is another statement.
    const found = wanted && search(page, wanted, Math.floor(wanted.length * MISREAD))
      .find(({ start, end }) => digits(page.slice(start, end)) === digits(wanted));
    if (!found) {
      missing.push(quote);
      continue;
    }
    // One mark per line, from its first quoted word to its last.
    let marked = -1;
    for (const { line, box } of places.slice(found.start, found.end)) {
      boxes.push(line === marked ? around(boxes.pop()!, box) : box);
      marked = line;
    }
  }
  return { boxes, missing };
}
