export interface Claim {
  source: number;
  /** The answer's own words the marker stands for, exactly as the answer holds them. */
  text: string;
}

const MARKERS = /(?:\s*\[\d+\])+/g;

/** What each [n] marker of an answer cites: the words before it, back to the previous marker or line. */
export function claimsOf(content: string): Claim[] {
  return content.split("\n").flatMap((line) => {
    let from = 0;
    let text = "";
    return [...line.matchAll(MARKERS)].flatMap((group) => {
      text = line.slice(from, group.index).replace(/^[\s.,;:!?)]+/, "").trimEnd() || text;
      from = group.index + group[0].length;
      return [...group[0].matchAll(/\d+/g)].map((number) => ({ source: Number(number[0]), text }));
    });
  });
}
