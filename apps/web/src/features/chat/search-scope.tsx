"use client";

import { useQuery } from "@tanstack/react-query";
import { BookOpenText, ChevronDown } from "lucide-react";
import { useState } from "react";

import { documentsPath } from "@/lib/documents";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useSpaces } from "@/lib/catalogs";
import type { Chatroom, KnowledgeDocument, Page, SpaceId } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

export type ScopeDocument = Chatroom["documents"][number];

const MAX_DOCUMENTS = 5;
const ROW = "flex cursor-pointer items-center gap-2.5 rounded-md px-1.5 py-1.5 text-sm hover:bg-accent has-[[data-disabled]]:cursor-default has-[[data-disabled]]:hover:bg-transparent pointer-coarse:py-2.5";

/** Where the answers look: whole spaces, or only a few chosen documents. */
export function SearchScope({ spaces, documents, onSpaces, onDocuments, disabled }: {
  spaces: SpaceId[];
  documents: ScopeDocument[];
  onSpaces: (spaces: SpaceId[]) => void;
  onDocuments: (documents: ScopeDocument[]) => void;
  disabled?: boolean;
}) {
  const catalog = useSpaces();
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("");
  const active = useQuery({
    queryKey: queryKeys.documents.list("chat-scope"),
    // shortcut: selection filters 100 active documents, so use server search for larger lists.
    queryFn: () => api<Page<KnowledgeDocument>>(documentsPath({ statuses: ["indexed"], pageSize: 100 })),
    enabled: open,
  });
  const offered = (catalog.data ?? []).filter((space) => space.indexed_documents > 0 || spaces.includes(space.id));
  const chosen = new Set(documents.map((doc) => doc.id));
  const words = filter.trim().toLowerCase();
  const items = (active.data?.items ?? []).filter((doc) => doc.filename.toLowerCase().includes(words));
  const full = documents.length >= MAX_DOCUMENTS;
  const label = documents.length ? (documents.length === 1 ? documents[0].filename : `${documents.length} documents`)
    : spaces.length === 1 ? offered.find((space) => space.id === spaces[0])?.name ?? "1 space"
      : spaces.length === offered.length ? "All documents" : `${spaces.length} spaces`;

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger disabled={disabled} render={<Button type="button" variant={documents.length ? "soft" : "ghost"} aria-label={`Look in: ${label}`}
        className={documents.length ? "min-w-0 shrink rounded-full" : "min-w-0 shrink rounded-full text-muted-foreground"} />}>
        <BookOpenText aria-hidden /> <span className="truncate">{label}</span> <ChevronDown aria-hidden className="size-3.5!" />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-84 max-w-[calc(100vw-2rem)] gap-4">
        {documents.length ? (
          <Button variant="outline" disabled={disabled} onClick={() => onDocuments([])}>Look in whole spaces again</Button>
        ) : (
          <div role="group" aria-label="Spaces to search" className="grid gap-0.5">
            <PopoverTitle className="px-1.5 pb-1">Look in</PopoverTitle>
            {offered.map((space) => {
              const on = spaces.includes(space.id);
              return (
                <label key={space.id} className={ROW}>
                  <Checkbox checked={on} disabled={disabled || (on && spaces.length === 1)}
                    onCheckedChange={() => onSpaces(on ? spaces.filter((id) => id !== space.id) : [...spaces, space.id])} />
                  <span className="min-w-0 flex-1 truncate" title={space.name}>{space.name}</span>
                  <span className="text-xs text-muted-foreground tabular-nums" aria-label={`${space.indexed_documents} documents`}>{space.indexed_documents}</span>
                </label>
              );
            })}
          </div>
        )}
        <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
          <h3 className="px-1.5 text-sm font-medium">Only from these documents <span className="font-normal text-muted-foreground">(up to {MAX_DOCUMENTS})</span></h3>
          <Input type="search" aria-label="Find a document" placeholder="Find a document" value={filter} onChange={(event) => setFilter(event.target.value)} />
          <div className="-mx-1 grid max-h-52 grid-cols-[minmax(0,1fr)] content-start gap-3 overflow-y-auto px-1">
            {active.isLoading && <Skeleton className="h-24 w-full" />}
            {active.error && <QueryError error={active.error} retry={() => void active.refetch()} />}
            {(catalog.data ?? []).map((space) => {
              const within = items.filter((doc) => doc.space_id === space.id);
              return within.length > 0 && (
                <div key={space.id} role="group" aria-label={space.name} className="grid grid-cols-[minmax(0,1fr)] gap-0.5">
                  <p className="px-1.5 text-xs font-medium text-muted-foreground wrap-anywhere">{space.name}</p>
                  {within.map((doc) => (
                    <label key={doc.id} className={ROW}>
                      <Checkbox checked={chosen.has(doc.id)} disabled={disabled || (full && !chosen.has(doc.id))}
                        onCheckedChange={() => onDocuments(chosen.has(doc.id) ? documents.filter((item) => item.id !== doc.id)
                          : [...documents, { id: doc.id, filename: doc.filename, space_id: doc.space_id }])} />
                      <span className="min-w-0 truncate" title={doc.filename}>{doc.filename}</span>
                    </label>
                  ))}
                </div>
              );
            })}
            {active.isSuccess && !items.length && <p className="px-1.5 text-sm text-muted-foreground">No active document matches.</p>}
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}
