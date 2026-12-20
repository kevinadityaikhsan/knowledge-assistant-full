"use client";

import { CircleAlert } from "lucide-react";
import { memo, useMemo, useRef } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { CitationCard } from "@/features/chat/citation-card";
import { type EntityMatcher, EntityLink, isEntityHref, linkEntities } from "@/features/chat/entity-links";
import { useShownNumber } from "@/lib/citation-numbers";
import { citationLocation } from "@/lib/format";
import type { Citation } from "@/lib/types";
import { cn } from "@/lib/utils";

const MARKER = /\[(\d+)\]/g;
const CITE = "#cite-";
// Answers never load images: an image address could carry conversation text to another site.
const NO_IMAGES = ["img"];

const MARKDOWN = cn(
  "text-base leading-7 text-pretty [&_p]:my-3 [&>:first-child]:mt-0 [&>:last-child]:mb-0 [&_ul]:my-3 [&_ul]:list-disc [&_ul]:pl-5 [&_li]:my-1 [&_li]:marker:text-muted-foreground [&_ol]:my-3",
  "[&_ol]:list-decimal [&_ol]:pl-5 [&_h1]:font-semibold [&_h2]:font-semibold [&_h3]:font-semibold",
  "[&_table]:my-3 [&_table]:w-full [&_table]:text-sm [&_table]:leading-normal [&_td]:border-b [&_td]:py-2 [&_td]:pr-4 [&_td]:align-top",
  "[&_th]:border-b-2 [&_th]:py-2 [&_th]:pr-4 [&_th]:text-left [&_th]:font-semibold [&_code]:rounded [&_code]:bg-muted [&_code]:px-1",
);

/** How many [n] markers a text holds, each its own place in the answer's list of proofs. */
export function markerCount(text: string): number {
  return text.match(MARKER)?.length ?? 0;
}

/** Answer Markdown whose [n] markers become citations and whose entities link to the graph. */
export const AnswerMarkdown = memo(function AnswerMarkdown({ content, first = 0, citations, entities = null }: {
  content: string;
  /** How many markers the answer holds before this text. */
  first?: number;
  citations: Citation[];
  entities?: EntityMatcher | null;
}) {
  const byNumber = new Map(citations.map((c) => [c.n, c]));
  const shown = useShownNumber();
  let marker = 0;
  const linked = content.replace(MARKER, (_, number: string) => `[${number}](${CITE}${number}-${marker++})`);
  const rehypePlugins = useMemo(() => [linkEntities(entities)], [entities]);

  return (
    <div data-read-anchor="text" className={MARKDOWN}>
      <ReactMarkdown
        disallowedElements={NO_IMAGES}
        remarkPlugins={[remarkGfm]}
        rehypePlugins={rehypePlugins}
        components={{
          // A wide table scrolls inside the answer rather than widening the page.
          table: ({ children }) => <div className="overflow-x-auto"><table>{children}</table></div>,
          a: ({ href, children }) => {
            if (href && isEntityHref(href)) {
              const target = entities?.byId.get(href.slice(href.indexOf("-") + 1));
              return target ? <EntityLink target={target}>{children}</EntityLink> : <>{children}</>;
            }
            if (!href?.startsWith(CITE)) {
              return <a href={href} target="_blank" rel="noreferrer" className="underline">{children}</a>;
            }
            const [number, at] = href.slice(CITE.length).split("-").map(Number);
            const citation = byNumber.get(number);
            if (!citation) return <span className="text-muted-foreground">[{shown(number)}]</span>;
            return (
              <CitationCard citation={citation} marker={first + at}
                className="mx-0.5 rounded-sm bg-mark px-1 align-[0.15em] text-xs font-medium text-mark-foreground tabular-nums transition-[filter] hover:brightness-95 dark:hover:brightness-125">
                {shown(citation.n)}
              </CitationCard>
            );
          },
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  );
});

const SOURCE_CARD = "flex min-h-8 max-w-full min-w-0 items-center gap-2 rounded-full border bg-card py-1 pr-3 pl-1.5 text-left text-sm transition-colors hover:bg-muted active:bg-muted sm:max-w-80 pointer-coarse:min-h-11";

/** The pages an answer is being written from, to open before its text arrives. */
export function ReadingPages({ pages, label }: { pages: Citation[]; label: string }) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-2 text-sm">
      <span aria-hidden className="text-muted-foreground">{label}</span>
      {pages.map((page) => (
        <CitationCard key={page.n} citation={page} numbered={false} label={`${page.filename}, ${citationLocation(page)}`} className={cn(SOURCE_CARD, "pl-3")}>
          <span className="min-w-0 flex-1 truncate">{page.filename}</span>
          <span className="max-w-[45%] min-w-0 truncate whitespace-nowrap text-muted-foreground">{citationLocation(page)}</span>
        </CitationCard>
      ))}
    </div>
  );
}

export function CitationList({ citations, content, drawn = [], reserveSpace = false }: { citations: Citation[]; content: string; drawn?: number[]; reserveSpace?: boolean }) {
  const root = useRef<HTMLDivElement>(null);
  const shown = useShownNumber();
  const used = new Set([...content.matchAll(MARKER)].map((match) => Number(match[1])).concat(drawn));
  const visible = citations.filter((citation) => used.has(citation.n));
  const additional = visible.slice(3);
  return (
    <div ref={root} data-read-anchor={visible.length > 0 || undefined} role="group" aria-label="Sources" aria-hidden={!visible.length || undefined}
      className={visible.length > 0 || (reserveSpace && citations.length > 0) ? "mt-4 flex min-h-8 flex-wrap gap-2 pointer-coarse:min-h-11" : "hidden"}>
      {visible.slice(0, 3).map((citation) => {
        const gone = citation.document_status === "deleted";
        return (
          <CitationCard key={citation.n} citation={citation} className={cn(SOURCE_CARD, gone && "border-dashed")}>
            <span className="flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full bg-mark px-1 text-xs font-medium text-mark-foreground tabular-nums">
              {shown(citation.n)}
            </span>
            <span className="min-w-0 flex-1 truncate">{citation.filename}</span>
            {(gone || citation.document_status === "replaced" || citation.document_status === "inactive") &&
              <CircleAlert aria-hidden className="size-3 shrink-0 text-amber-700 dark:text-amber-300" />}
            <span className="max-w-[45%] min-w-0 truncate whitespace-nowrap text-muted-foreground" title={citationLocation(citation)}>{citationLocation(citation)}</span>
          </CitationCard>
        );
      })}
      {additional.length > 0 && <CitationCard citation={additional[0]} additional={additional.slice(1)} previewOnClick
        label={`${additional.length} more cited sources`} className={SOURCE_CARD}>
        <span className="pl-1.5 text-muted-foreground">{additional.length} more</span>
      </CitationCard>}
    </div>
  );
}
