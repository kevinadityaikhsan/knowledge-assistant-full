"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Shapes } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { SpaceKinds } from "@/features/admin/space-kinds";
import { patch, post } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { useGroups, useSpaces } from "@/lib/catalogs";
import type { CatalogEntry } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

function CatalogPanel({ kind, title, description, entries, loading, error, retry }: {
  kind: "spaces" | "groups"; title: string; description: string; entries: CatalogEntry[];
  loading: boolean; error: Error | null; retry: () => void;
}) {
  const client = useQueryClient();
  const [editing, setEditing] = useState<CatalogEntry | "new" | null>(null);
  const [kindsOf, setKindsOf] = useState<CatalogEntry | null>(null);
  const [name, setName] = useState("");
  const [detail, setDetail] = useState("");
  const save = useMutation({
    mutationFn: () => {
      if (editing === null) throw new Error("Choose an entry to edit.");
      return editing === "new"
        ? post(`/${kind}`, { name, description: detail })
        : patch(`/${kind}/${editing.id}`, { name, description: detail });
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: queryKeys[kind] });
      setEditing(null);
    },
    onError: (failure) => toast.error(failure.message),
  });
  function open(entry: CatalogEntry | "new") {
    setName(entry === "new" ? "" : entry.name);
    setDetail(entry === "new" ? "" : entry.description);
    setEditing(entry);
  }
  const singular = kind === "spaces" ? "space" : "group";
  return (
    <section className="min-w-0 overflow-hidden rounded-xl border bg-card">
      <header className="flex items-start justify-between gap-4 border-b p-4">
        <div className="grid gap-1"><h2 className="font-semibold">{title}</h2><p className="text-sm text-muted-foreground">{description}</p></div>
        <Button size="sm" variant="outline" onClick={() => open("new")}><Plus /> New {singular}</Button>
      </header>
      {error && <div className="p-4"><QueryError error={error} retry={retry} /></div>}
      {loading ? <Skeleton className="m-4 h-16" /> : (
        <ul className="divide-y">
          {entries.map((entry) => (
            <li key={entry.id} className="flex items-center gap-3 px-4 py-3">
              <div className="grid min-w-0 flex-1 gap-1">
                <span className="text-sm font-medium wrap-anywhere">{entry.name}</span>
                {entry.description && <p className="text-sm text-muted-foreground wrap-anywhere">{entry.description}</p>}
              </div>
              {kind === "spaces" && <Button variant="ghost" size="icon" aria-label={`Kinds in ${entry.name}`} onClick={() => setKindsOf(entry)}><Shapes /></Button>}
              <Button variant="ghost" size="icon" aria-label={`Edit ${entry.name} ${singular}`} onClick={() => open(entry)}><Pencil /></Button>
            </li>
          ))}
        </ul>
      )}
      <Dialog open={editing !== null} onOpenChange={(open) => !open && !save.isPending && setEditing(null)}>
        <DialogContent>
          <DialogHeader><DialogTitle>{editing === "new" ? "New" : "Edit"} {singular}</DialogTitle>
            <DialogDescription>{kind === "spaces" ? "A space organizes documents searched together." : "A group organizes accounts. It does not control access to shared documents."}</DialogDescription>
          </DialogHeader>
          <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
            <div className="grid gap-2"><Label htmlFor={`${kind}-name`}>Name</Label>
              <Input id={`${kind}-name`} required maxLength={80} value={name} disabled={editing !== "new" && editing?.id === "default"}
                onChange={(event) => setName(event.target.value)} /></div>
            <div className="grid gap-2"><Label htmlFor={`${kind}-description`}>Description</Label>
              <Textarea id={`${kind}-description`} maxLength={500} value={detail} onChange={(event) => setDetail(event.target.value)} /></div>
            <DialogFooter><Button variant="ghost" type="button" disabled={save.isPending} onClick={() => setEditing(null)}>Cancel</Button>
              <Button type="submit" disabled={save.isPending || !name.trim()}>Save</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
      <SpaceKinds space={kindsOf} onClose={() => setKindsOf(null)} />
    </section>
  );
}

export function SettingsPage() {
  const me = useMe();
  const spaces = useSpaces();
  const groups = useGroups();
  if (me.data?.user.role !== "admin") return <main className="flex-1 p-6 text-sm text-muted-foreground">Admins manage spaces and groups.</main>;
  return (
    <main className="flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl gap-5 p-4 sm:p-6">
        <header className="grid gap-1"><h1 className="text-xl font-semibold tracking-tight">Spaces and groups</h1>
          <p className="text-sm text-muted-foreground">Spaces sort documents by subject, and groups sort people.</p></header>
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <CatalogPanel kind="spaces" title="Knowledge spaces" description="Organize documents and choose where chats search."
            entries={spaces.data ?? []} loading={spaces.isLoading} error={spaces.error} retry={() => void spaces.refetch()} />
          <CatalogPanel kind="groups" title="User groups" description="Create groups here and assign accounts on the Users page."
            entries={groups.data ?? []} loading={groups.isLoading} error={groups.error} retry={() => void groups.refetch()} />
        </div>
      </div>
    </main>
  );
}
