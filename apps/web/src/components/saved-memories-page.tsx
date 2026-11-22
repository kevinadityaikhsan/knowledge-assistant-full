"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { api, patch, post, remove } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";

interface SavedMemory {
  id: string;
  text: string;
  created_at: string | null;
  updated_at: string | null;
}

interface MemoryPage {
  items: SavedMemory[];
  total: number;
  enabled: boolean;
  limit: number;
}

export function SavedMemoriesPage() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [editor, setEditor] = useState<{ id?: string; text: string } | null>(null);
  const [deleting, setDeleting] = useState<SavedMemory | "all" | null>(null);
  const memories = useQuery({
    queryKey: queryKeys.personalMemories.page(page),
    queryFn: () => api<MemoryPage>(`/me/memories?page=${page}&page_size=10`),
    staleTime: 0,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: queryKeys.personalMemories.all });
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => patch("/me/memories/settings", { enabled }),
    onSuccess: refresh,
    onError: (error) => toast.error(error.message),
  });
  const save = useMutation({
    mutationFn: (value: { id?: string; text: string }) => value.id
      ? patch(`/me/memories/${value.id}`, { text: value.text.trim() })
      : post("/me/memories", { text: value.text.trim() }),
    onSuccess: async () => { setEditor(null); await refresh(); },
    onError: (error) => toast.error(error.message),
  });
  const forget = useMutation({
    mutationFn: (value: SavedMemory | "all") => remove(value === "all" ? "/me/memories" : `/me/memories/${value.id}`),
    onSuccess: async () => { setDeleting(null); setPage(1); await refresh(); },
    onError: (error) => toast.error(error.message),
  });
  const data = memories.data;

  return (
    <main className="relative min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-3xl gap-5 p-4 sm:p-6">
        <h1 className="text-xl font-semibold tracking-tight">Saved memories</h1>
        <section className="overflow-hidden rounded-xl border bg-card shadow-xs" aria-labelledby="personal-memory">
          <div className="flex items-start justify-between gap-4 p-5">
            <div className="grid gap-1">
              <h2 id="personal-memory" className="text-sm font-semibold">Personal memory</h2>
              <p className="text-xs text-muted-foreground">Useful preferences and facts are learned from your messages and used across your chats.</p>
            </div>
            <Switch aria-label="Use and learn saved memories" checked={data?.enabled ?? false}
              disabled={!data || toggle.isPending} onCheckedChange={(value) => toggle.mutate(value)} />
          </div>
          {data && !data.enabled && <p className="border-t bg-muted/40 px-5 py-3 text-xs text-muted-foreground">Personal memory is off. Saved items are kept, and each chat still has its own conversation history.</p>}
          {memories.isError && <div className="px-5 pb-4"><QueryError error={memories.error} retry={() => void memories.refetch()} /></div>}
          {memories.isLoading && <p className="px-5 pb-5 text-sm text-muted-foreground" role="status">Loading saved memories…</p>}
          {data && (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 border-y bg-muted/30 px-5 py-2">
                <span className="text-xs text-muted-foreground tabular-nums">{data.total} of {data.limit} saved</span>
                <div className="flex gap-1">
                  <Button variant="ghost" size="sm" disabled={!data.enabled || data.total >= data.limit} onClick={() => setEditor({ text: "" })}><Plus /> Add</Button>
                  <Button variant="ghost" size="sm" disabled={!data.total} onClick={() => setDeleting("all")}>Clear all</Button>
                </div>
              </div>
              {data.items.length ? (
                <ul className="divide-y">
                  {data.items.map((memory) => (
                    <li key={memory.id} className="flex items-start gap-3 px-5 py-3">
                      <p className="min-w-0 flex-1 break-words text-sm leading-relaxed">{memory.text}</p>
                      <div className="flex shrink-0 gap-1">
                        <Button variant="ghost" size="icon-sm" aria-label={`Edit memory: ${memory.text}`} onClick={() => setEditor(memory)}><Pencil /></Button>
                        <Button variant="ghost" size="icon-sm" aria-label={`Forget memory: ${memory.text}`} onClick={() => setDeleting(memory)}><Trash2 /></Button>
                      </div>
                    </li>
                  ))}
                </ul>
              ) : <p className="px-5 py-5 text-sm text-muted-foreground">{data.total ? "No memories on this page. Return to the previous page." : "No saved memories. You can add one here or ask the assistant to remember a preference."}</p>}
              <div className="flex flex-wrap items-center justify-between gap-3 border-t px-5 py-3">
                <p className="max-w-md text-xs text-muted-foreground">Forgetting removes saved-memory recall. Original chats and internal history remain stored.</p>
                {(data.total > 10 || page > 1) && <div className="flex items-center gap-2 text-xs tabular-nums">
                  <Button size="sm" variant="ghost" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button>
                  <span>Page {page}</span>
                  <Button size="sm" variant="ghost" disabled={page * 10 >= data.total} onClick={() => setPage(page + 1)}>Next</Button>
                </div>}
              </div>
            </>
          )}
          <Dialog open={editor !== null} onOpenChange={(open) => { if (!open) setEditor(null); }}>
            <DialogContent>
              <DialogHeader><DialogTitle>{editor?.id ? "Edit saved memory" : "Add saved memory"}</DialogTitle>
                <DialogDescription>Keep one useful personal fact or preference. Company rules still come from the knowledge spaces.</DialogDescription></DialogHeader>
              <label className="grid gap-2 text-sm">Memory
                <Textarea value={editor?.text ?? ""} maxLength={500} rows={4}
                  onChange={(event) => setEditor((value) => value && { ...value, text: event.target.value })} />
              </label>
              <DialogFooter><Button variant="ghost" onClick={() => setEditor(null)}>Cancel</Button>
                <Button disabled={!editor?.text.trim() || save.isPending} onClick={() => editor && save.mutate(editor)}>Save memory</Button></DialogFooter>
            </DialogContent>
          </Dialog>
          <ConfirmDialog open={deleting !== null} onOpenChange={(open) => { if (!open) setDeleting(null); }}
            title={deleting === "all" ? "Forget all saved memories?" : "Forget this saved memory?"}
            description="This removes personal-memory recall. Original chats and internal history remain stored."
            confirmLabel="Forget" pending={forget.isPending} onConfirm={() => deleting && forget.mutate(deleting)} />
        </section>
      </div>
    </main>
  );
}
