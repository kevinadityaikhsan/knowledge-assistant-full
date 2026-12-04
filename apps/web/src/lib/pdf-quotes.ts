/** A marked area, as percentages of its page. */
export interface Box {
  left: number;
  top: number;
  width: number;
  height: number;
}

// Markdown around a quote's words: tags, link targets and emphasis.
const MARKUP = /<[^>]*>|\]\([^)]*\)/g;
const LETTER = /[\p{L}\p{N}]/u;

/** A quote's letters and digits alone, which is how it is found across lines, hyphens and columns. */
export function letters(text: string): string {
  return [...text.replace(MARKUP, " ").normalize("NFKC").toLowerCase()].filter((char) => LETTER.test(char)).join("");
}

/** Where each quote sits in a page's text layer, and the quotes the page's text does not hold. */
export function quoteBoxes(layer: HTMLElement, quotes: string[]): { boxes: Box[]; missing: string[] } {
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
