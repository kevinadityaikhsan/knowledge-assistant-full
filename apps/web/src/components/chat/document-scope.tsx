"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronDown, FileText, X } from "lucide-react";
import { useState } from "react";

import { documentsPath } from "@/components/documents/views";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverDescription, PopoverHeader, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useSpaces } from "@/lib/catalogs";
import type { Chatroom, KnowledgeDocument, Page } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

export type ScopeDocument = Chatroom["documents"][number];

const MAX_DOCUMENTS = 5;

/** Document-only scope; the anchor keeps the popover aligned while the composer resizes. */
export function DocumentScope({ value, onChange, disabled, align = "start", anchor }: {
  value: ScopeDocument[];
  onChange: (documents: ScopeDocument[]) => void;
  disabled?: boolean;
  align?: "start" | "end";
  anchor?: React.RefObject<HTMLElement | null>;
}) {
  const spaces = useSpaces();
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("");
  const active = useQuery({
    queryKey: queryKeys.documents.list("chat-scope"),
    // shortcut: selection filters 100 active documents; use server search for larger lists.
    queryFn: () => api<Page<KnowledgeDocument>>(documentsPath({ statuses: ["indexed"], pageSize: 100 })),
    enabled: open,
  });
  const chosen = new Set(value.map((doc) => doc.id));
  const words = filter.trim().toLowerCase();
  const items = (active.data?.items ?? []).filter((doc) => doc.filename.toLowerCase().includes(words));
  const full = value.length >= MAX_DOCUMENTS;

  function toggle(doc: KnowledgeDocument) {
    onChange(chosen.has(doc.id)
      ? value.filter((item) => item.id !== doc.id)
      : [...value, { id: doc.id, filename: doc.filename, space_id: doc.space_id }]);
  }

  return (
    <span className={cn("flex h-7 shrink-0 items-center rounded-full border text-xs font-medium transition-colors pointer-coarse:h-9",
      value.length ? "border-primary/30 bg-accent text-accent-foreground" : "bg-card text-muted-foreground hover:border-primary/30 hover:text-foreground")}>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger disabled={disabled}
          render={<button type="button" aria-label={value.length ? `${value.length} ${value.length === 1 ? "document" : "documents"} selected` : "Docs: choose documents"}
            title={value.length ? value.map((doc) => doc.filename).join(", ") : "Answer only from documents you choose"}
            className="flex h-full items-center gap-1.5 rounded-full px-2.5 outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-default pointer-coarse:px-3" />}>
          <FileText aria-hidden className="hidden size-3.5 sm:block" />
          {value.length ? `${value.length} ${value.length === 1 ? "document" : "documents"}` : <>
            <span className="sm:hidden">Docs</span><span className="max-sm:hidden">Documents</span>
          </>}
          <ChevronDown aria-hidden className="size-3" />
        </PopoverTrigger>
        <PopoverContent anchor={anchor} align={align} className="w-80 gap-3">
          <PopoverHeader>
            <PopoverTitle>Answer only from these documents</PopoverTitle>
            <PopoverDescription>
              {value.length ? `${value.length} of ${MAX_DOCUMENTS} chosen.` : `Choose up to ${MAX_DOCUMENTS}.`} Answers leave every other document out.
            </PopoverDescription>
          </PopoverHeader>
          <Input type="search" aria-label="Find a document" placeholder="Find a document" value={filter}
            onChange={(event) => setFilter(event.target.value)} />
          <div className="-mx-1 grid max-h-64 grid-cols-[minmax(0,1fr)] content-start gap-3 overflow-y-auto px-1">
            {active.isLoading && <Skeleton className="h-24 w-full" />}
            {active.error && <QueryError error={active.error} retry={() => void active.refetch()} />}
            {(spaces.data ?? []).map((space) => {
              const documents = items.filter((doc) => doc.space_id === space.id);
              if (!documents.length) return null;
              return (
                <div key={space.id} role="group" aria-label={space.name} className="grid grid-cols-[minmax(0,1fr)] gap-0.5">
                  <p className="px-1.5 text-xs font-medium text-muted-foreground wrap-anywhere">{space.name}</p>
                  {documents.map((doc) => (
                    <label key={doc.id}
                      className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1.5 text-sm hover:bg-accent has-[[data-disabled]]:cursor-default has-[[data-disabled]]:opacity-50">
                      <Checkbox checked={chosen.has(doc.id)} disabled={disabled || (full && !chosen.has(doc.id))}
                        onCheckedChange={() => toggle(doc)} />
                      <span className="min-w-0 truncate">{doc.filename}</span>
                    </label>
                  ))}
                </div>
              );
            })}
            {active.isSuccess && !items.length && <p className="px-1.5 text-sm text-muted-foreground">No active document matches.</p>}
          </div>
        </PopoverContent>
      </Popover>
      {value.length > 0 && (
        <Button variant="ghost" size="icon-xs" aria-label="Search the whole space instead" title="Search the whole space instead"
          className="mr-0.5 rounded-full" disabled={disabled} onClick={() => onChange([])}>
          <X />
        </Button>
      )}
    </span>
  );
}
