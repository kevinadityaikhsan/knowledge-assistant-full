"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Pencil, X } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";

import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api, put } from "@/lib/api";
import type { CatalogEntry, SpaceKind } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

/** One kind with how many things it names, renamed in place, or joined by naming it as another. */
function KindRow({ item, others, onRename, pending }: {
  item: SpaceKind; others: string[]; onRename: (name: string) => void; pending: boolean;
}) {
  const [name, setName] = useState<string | null>(null);
  const list = useId();
  if (name !== null) {
    return (
      <li className="grid gap-2 px-1 py-3">
        <form className="flex items-center gap-2" onSubmit={(event) => { event.preventDefault(); if (name.trim()) onRename(name.trim()); setName(null); }}>
          <Input aria-label={`New name for ${item.kind}`} list={list} autoFocus required maxLength={80} value={name}
            onChange={(event) => setName(event.target.value)} />
          <datalist id={list}>{others.map((other) => <option key={other} value={other} />)}</datalist>
          <Button type="submit" size="icon" aria-label="Save the name" disabled={pending || !name.trim()}><Check /></Button>
          <Button type="button" size="icon" variant="ghost" aria-label="Keep the name" onClick={() => setName(null)}><X /></Button>
        </form>
        <p className="text-xs text-muted-foreground">Choose another kind&apos;s name to join the two.</p>
      </li>
    );
  }
  return (
    <li className="flex items-center gap-3 px-1 py-3">
      <div className="grid min-w-0 flex-1 gap-0.5">
        <span className="text-sm font-medium wrap-anywhere">{item.kind} <span className="font-normal text-muted-foreground tabular-nums">{item.entities.toLocaleString("en-US")}</span></span>
        <span className="truncate text-xs text-muted-foreground">{item.examples.join(", ")}</span>
      </div>
      <Button variant="ghost" size="icon" aria-label={`Rename ${item.kind}`} onClick={() => setName(item.kind)}><Pencil /></Button>
    </li>
  );
}

/** The kinds of things a space's documents name, for its owner to rename or join. */
export function SpaceKinds({ space, onClose }: { space: CatalogEntry | null; onClose: () => void }) {
  const client = useQueryClient();
  const kinds = useQuery({
    queryKey: queryKeys.knowledge.kinds(space?.id ?? ""),
    queryFn: () => api<SpaceKind[]>(`/spaces/${space?.id}/kinds`),
    enabled: space !== null,
  });
  const rename = useMutation({
    mutationFn: ({ kind, name }: { kind: string; name: string }) => put<SpaceKind[]>(`/spaces/${space?.id}/kinds`, { kind, name }),
    onSuccess: async (found) => {
      client.setQueryData(queryKeys.knowledge.kinds(space?.id ?? ""), found);
      // Every reader of the space shows its kinds by the new name.
      await client.invalidateQueries({ queryKey: queryKeys.knowledge.all });
    },
    onError: (failure) => toast.error(failure.message),
  });
  const names = (kinds.data ?? []).map((item) => item.kind);
  return (
    <Dialog open={space !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] grid-rows-[auto_minmax(0,1fr)]">
        <DialogHeader><DialogTitle>Kinds in {space?.name}</DialogTitle>
          <DialogDescription>The sorts of things this space&apos;s documents name, in their own words. Rename one, or give it another&apos;s name to join them.</DialogDescription>
        </DialogHeader>
        <div className="min-h-0 overflow-y-auto">
          {kinds.error && <QueryError error={kinds.error} retry={() => void kinds.refetch()} />}
          {kinds.isLoading && <Skeleton className="h-24" />}
          {kinds.isSuccess && !kinds.data.length && <p className="py-6 text-center text-sm text-muted-foreground">No kinds yet. They appear once documents in this space are indexed.</p>}
          <ul className="divide-y">
            {(kinds.data ?? []).map((item) => (
              <KindRow key={item.kind} item={item} others={names.filter((other) => other !== item.kind)} pending={rename.isPending}
                onRename={(name) => rename.mutate({ kind: item.kind, name })} />
            ))}
          </ul>
        </div>
      </DialogContent>
    </Dialog>
  );
}
