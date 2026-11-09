"use client";

import { FileText } from "lucide-react";
import { memo, useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { CitationCard } from "@/components/chat/citation-card";
import { type EntityMatcher, EntityLink, isEntityHref, linkEntities } from "@/components/chat/entity-links";
import { formatPages } from "@/lib/format";
import type { Citation } from "@/lib/types";
import { cn } from "@/lib/utils";

const MARKER = /\[(\d+)\]/g;
const CITE = "#cite-";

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
    <div className={MARKDOWN}>
      <ReactMarkdown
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

export function CitationList({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-1.5">
      {citations.map((citation) => {
        const gone = citation.document_status === "deleted";
        return (
          <CitationCard key={citation.n} citation={citation}
            className={cn("flex max-w-full items-center gap-1.5 rounded-lg border bg-card py-1 pr-2 pl-1 text-left text-xs sm:max-w-xs transition-colors pointer-coarse:py-1.5 hover:border-primary/40 hover:bg-accent",
              gone && "opacity-50")}>
            <span className="flex size-5 shrink-0 items-center justify-center rounded-md bg-primary/10 font-semibold text-primary">
              {citation.n}
            </span>
            <FileText className="size-3 shrink-0 text-muted-foreground" />
            <span className="truncate">{citation.filename}</span>
            <span className="shrink-0 text-muted-foreground">
              {formatPages(citation.page_start, citation.page_end)}
              {citation.document_status === "replaced" && " · replaced"}
              {citation.document_status === "inactive" && " · inactive"}
              {gone && " · deleted"}
            </span>
          </CitationCard>
        );
      })}
    </div>
  );
}
