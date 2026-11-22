"use client";

import { type UseQueryResult, useQueries, useQuery } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { useRef, useState } from "react";

import { Logo } from "@/components/brand";
import { Composer, VisualizationToggle } from "@/features/chat/composer";
import { DocumentScope, type ScopeDocument } from "@/features/chat/document-scope";
import { SpaceChips } from "@/features/chat/space-chips";
import { StartPoints } from "@/features/chat/start-points";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { DEFAULT_SPACE_ID } from "@/lib/catalogs";
import { queryKeys } from "@/lib/query-keys";
import type { KnowledgeDocument, SpaceId } from "@/lib/types";

export function greeting(): string {
  const hour = new Date().getHours();
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

/** The chosen documents in full, for their questions and summaries. */
export function loadedDocuments(results: UseQueryResult<KnowledgeDocument>[]): KnowledgeDocument[] {
  return results.flatMap((result) => (result.data ? [result.data] : []));
}

/** The start page: the first question creates the chat. A link may fill in the question and the
 * space, or limit the chat to one document; the documents can be chosen here too. */
export function NewChat({ onCreate }: {
  onCreate: (spaces: SpaceId[], question: string, documentIds: string[], visualize: boolean) => Promise<unknown>;
}) {
  const me = useMe();
  const searchParams = useSearchParams();
  const linkedId = searchParams.get("document");
  const [picked, setPicked] = useState<ScopeDocument[] | null>(null);
  const linked = useQuery({
    queryKey: queryKeys.documents.detail(linkedId ?? ""),
    queryFn: () => api<KnowledgeDocument>(`/documents/${linkedId}`),
    enabled: linkedId !== null && picked === null,
  });
  // The documents chosen on this page; until a choice, the active document the link names.
  const documents: ScopeDocument[] = picked ?? (linked.data?.status === "indexed" ? [linked.data] : []);
  const needsLinked = linkedId !== null && picked === null;
  const scopeBlocked = needsLinked && (!linked.data || linked.data.status !== "indexed" || linked.isError);
  const scopeError = linked.error ?? (linked.data && linked.data.status !== "indexed" ? new Error("This document is not active. Choose another document or search the selected spaces.") : null);
  const scope = useQueries({
    queries: documents.map((doc) => ({
      queryKey: queryKeys.documents.detail(doc.id),
      queryFn: () => api<KnowledgeDocument>(`/documents/${doc.id}`),
    })),
    combine: loadedDocuments,
  });
  const [question, setQuestion] = useState(() => searchParams.get("q") ?? "");
  const [spaces, setSpaces] = useState<SpaceId[]>(() => [searchParams.get("space") ?? DEFAULT_SPACE_ID]);
  const [sending, setSending] = useState(false);
  const [visualize, setVisualize] = useState(false);
  const chips = useRef<HTMLDivElement>(null);
  const firstName = me.data?.user.name.split(" ")[0] ?? "";

  function ask(text: string) {
    if (!text.trim() || sending || scopeBlocked) return;
    setSending(true);
    onCreate(spaces, text.trim(), documents.map((doc) => doc.id), visualize).catch(() => setSending(false));
  }

  // The frame of an open chat: the ways in fill the space above the question box at the bottom, and
  // the first question and its answer take their place.
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="relative flex flex-1 flex-col overflow-y-auto">
        <div className="mx-auto my-auto grid w-full max-w-3xl grid-cols-[minmax(0,1fr)] gap-5 px-4 py-6 sm:gap-6 sm:px-6">
          <div className="flex flex-col items-center gap-2 text-center sm:gap-3">
            <Logo className="size-10 rounded-xl [&_svg]:size-5 [@media(max-height:760px)]:hidden" />
            <div className="grid gap-1">
              <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{greeting()}, {firstName}</h1>
              <p className="text-sm text-balance text-muted-foreground [@media(max-height:760px)]:hidden">
                Ask about policies, procedures or forms. Answers grounded in documents cite their source and page.
              </p>
            </div>
          </div>
          {needsLinked && scopeError && <QueryError error={scopeError} retry={() => void linked.refetch()} />}
          {scopeBlocked && (
            <div className="grid justify-items-center gap-2 text-sm text-muted-foreground">
              {!scopeError && <p role="status">Loading the selected document…</p>}
              <Button variant="outline" size="sm" onClick={() => setPicked([])}>Search the selected spaces instead</Button>
            </div>
          )}
          {!scopeBlocked && <StartPoints spaces={spaces} scope={documents.length ? scope : null} onAsk={ask} />}
        </div>
      </div>
      <div className="px-3 pt-2 pb-3 sm:px-6 sm:pb-5">
        <Composer
          className="mx-auto max-w-3xl"
          value={question}
          onChange={setQuestion}
          autoFocus
          disabled={sending || scopeBlocked}
          placeholder="Ask a question?"
          onSend={() => ask(question)}
          footer={
            <div ref={chips} className="flex min-w-0 flex-wrap items-center gap-2">
              <span className="text-xs text-muted-foreground max-sm:hidden">Search in</span>
              {documents.length === 0 && !needsLinked && <SpaceChips value={spaces} onChange={setSpaces} />}
              <DocumentScope value={documents} onChange={setPicked} anchor={chips} />
              <VisualizationToggle value={visualize} onChange={setVisualize} disabled={sending || scopeBlocked} />
            </div>
          }
        />
      </div>
    </div>
  );
}
