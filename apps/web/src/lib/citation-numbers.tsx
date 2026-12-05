"use client";

import { createContext, useContext, useMemo } from "react";

const MARKER = /\[(\d+)\]/g;

/** A source's number as the reader sees it, from its number among the answer's sources. */
export type Shown = (n: number) => number;

const NumbersContext = createContext<Map<number, number> | null>(null);

/** Each cited source numbered 1, 2, … in the order the answer first cites it, adding the markers of a text still being written. */
export function shownNumbers(cited: number[], texts: string[] = []): Map<number, number> {
  const markers = texts.flatMap((text) => [...text.matchAll(MARKER)].map((match) => Number(match[1])));
  return new Map([...new Set([...cited, ...markers])].map((n, at) => [n, at + 1]));
}

/** A text with its [n] markers as the reader sees them. */
export function withShownNumbers(text: string, shown: Shown): string {
  return text.replace(MARKER, (_, n: string) => `[${shown(Number(n))}]`);
}

/** The numbering of one answer's sources, worked out again only when its citations or text change. */
export function useNumbering(cited: number[], texts: string[] = []): Map<number, number> {
  const order = cited.join(",");
  const written = texts.join("\n");
  return useMemo(() => shownNumbers(order ? order.split(",").map(Number) : [], [written]), [order, written]);
}

/** A source's number in this numbering, or its own where the numbering lacks it. */
export function shownBy(numbers: Map<number, number> | null): Shown {
  return (n) => numbers?.get(n) ?? n;
}

/** One answer's numbering for everything shown inside it. */
export function CitationNumbers({ value, children }: { value: Map<number, number>; children: React.ReactNode }) {
  return <NumbersContext.Provider value={value}>{children}</NumbersContext.Provider>;
}

/** The reader's number of each source, its own number outside an answer. */
export function useShownNumber(): Shown {
  const numbers = useContext(NumbersContext);
  return useMemo(() => shownBy(numbers), [numbers]);
}

/** The answer's numbering as JSON from each source's number to the reader's, for a view drawn in its own frame. */
export function useNumberingJson(): string | undefined {
  const numbers = useContext(NumbersContext);
  return numbers?.size ? JSON.stringify(Object.fromEntries(numbers)) : undefined;
}
