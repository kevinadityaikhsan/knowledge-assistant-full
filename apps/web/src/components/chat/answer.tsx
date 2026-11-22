"use client";

import { CircleAlert, MoreHorizontal } from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { CitationCard } from "@/components/chat/citation-card";
import { type EntityMatcher, EntityLink, isEntityHref, linkEntities } from "@/components/chat/entity-links";
import { citationLocation } from "@/lib/format";
import type { Citation } from "@/lib/types";
import { cn } from "@/lib/utils";

const MARKER = /\[(\d+)\]/g;
const CITE = "#cite-";
// Answers never load images: an image address could carry conversation text to another site.
const NO_IMAGES = ["img"];

const MARKDOWN = cn(
  "text-[15px] leading-relaxed [&_p]:my-2 [&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:my-2",
  "[&_ol]:list-decimal [&_ol]:pl-5 [&_h1]:font-semibold [&_h2]:font-semibold [&_h3]:font-semibold",
  "[&_table]:my-2 [&_table]:w-full [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border",
  "[&_th]:bg-muted [&_th]:px-2 [&_th]:py-1 [&_code]:rounded [&_code]:bg-muted [&_code]:px-1",
);

/** Answer text as Markdown: [n] markers become citations that preview their passage, and with a
 * matcher the first mention of each entity links to the graph. */
export const AnswerMarkdown = memo(function AnswerMarkdown({ content, citations, entities = null }: {
  content: string;
  citations: Citation[];
  entities?: EntityMatcher | null;
}) {
  const byNumber = new Map(citations.map((c) => [c.n, c]));
  const linked = content.replace(MARKER, `[$1](${CITE}$1)`);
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
            const citation = byNumber.get(Number(href.slice(CITE.length)));
            if (!citation) return <span className="text-muted-foreground">[{children}]</span>;
            return (
              <CitationCard citation={citation}
                className="mx-0.5 rounded bg-primary/10 px-1 align-super text-[0.7rem] font-medium text-primary hover:bg-primary/20 dark:text-indigo-300">
                {citation.n}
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

export function CitationList({ citations, content, reserveSpace = false }: { citations: Citation[]; content: string; reserveSpace?: boolean }) {
  const root = useRef<HTMLDivElement>(null);
  const [previews, setPreviews] = useState<Record<string, number[]>>({});
  useEffect(() => {
    const answer = root.current?.closest("[data-answer]");
    if (!answer) return;
    const receive = (event: Event) => {
      const detail = (event as CustomEvent<{ activityId: string; numbers: number[] }>).detail;
      if (!detail || typeof detail.activityId !== "string" || !Array.isArray(detail.numbers)) return;
      setPreviews((current) => JSON.stringify(current[detail.activityId]) === JSON.stringify(detail.numbers)
        ? current : { ...current, [detail.activityId]: detail.numbers });
    };
    answer.addEventListener("visualization-citations", receive);
    return () => answer.removeEventListener("visualization-citations", receive);
  }, []);
  const used = new Set([...content.matchAll(MARKER)].map((match) => Number(match[1])).concat(Object.values(previews).flat()));
  const visible = citations.filter((citation) => used.has(citation.n));
  const additional = visible.slice(3);
  const card = "flex min-h-11 min-w-0 items-center gap-1.5 rounded-lg border bg-card px-2 py-1 text-left text-xs transition-colors hover:border-primary/40 hover:bg-accent active:bg-accent";
  return (
    <div ref={root} data-read-anchor={visible.length > 0 || undefined} role="group" aria-label="Sources" aria-hidden={!visible.length || undefined}
      className={visible.length > 0 || (reserveSpace && citations.length > 0) ? "mt-3 grid min-h-11 grid-cols-2 gap-2" : "hidden"}>
      {visible.slice(0, 3).map((citation) => {
        const gone = citation.document_status === "deleted";
        return (
          <CitationCard key={citation.n} citation={citation} className={cn(card, gone && "border-dashed")}>
            <span className="flex size-5 shrink-0 items-center justify-center rounded-md bg-primary/10 font-semibold text-primary">
              {citation.n}
            </span>
            <span className="min-w-0 flex-1 truncate">{citation.filename}</span>
            {(gone || citation.document_status === "replaced" || citation.document_status === "inactive") &&
              <CircleAlert aria-hidden className="size-3 shrink-0 text-amber-700 dark:text-amber-300" />}
            <span className="max-w-[45%] min-w-0 truncate whitespace-nowrap text-muted-foreground" title={citationLocation(citation)}>{citationLocation(citation)}</span>
          </CitationCard>
        );
      })}
      {additional.length > 0 && <CitationCard citation={additional[0]} additional={additional.slice(1)} previewOnClick
        label={`${additional.length} more cited sources`} className={card}>
        <MoreHorizontal aria-hidden className="size-5 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1 truncate font-medium">More sources</span>
        <span className="shrink-0 text-muted-foreground">+{additional.length}</span>
      </CitationCard>}
    </div>
  );
}
