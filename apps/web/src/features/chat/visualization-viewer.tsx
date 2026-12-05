"use client";

import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { QueryError } from "@/components/query-error";
import { Skeleton } from "@/components/ui/skeleton";
import { useViewState } from "@/features/chat/chat-runtime";
import { SourceContext } from "@/features/chat/source-panel";
import { NativeVisualization } from "@/features/chat/native-visualization";
import { VisualCard } from "@/features/chat/visual-card";
import { isFigure } from "@/lib/figures";
import { api } from "@/lib/api";
import { CitationNumbers, useNumbering } from "@/lib/citation-numbers";
import { formatDate } from "@/lib/format";
import { queryKeys } from "@/lib/query-keys";
import type { Visualization, VisualizationVersionPage } from "@/lib/visualizations";

export function VisualizationViewer({ roomId, initialId, onClose, onAdjust }: {
  roomId: string; initialId: string; onClose: () => void;
  onAdjust: (id: string, activityId: string) => void;
}) {
  const [id, setId] = useState(initialId);
  const [activityId, setActivityId] = useState("");
  const controls = useViewState();
  const history = useQuery({
    queryKey: queryKeys.visualizations.versions(roomId, initialId),
    queryFn: ({ signal }) => api<VisualizationVersionPage>(`/messages/${initialId}/visualization/versions`, { signal }),
    // A version saved since the family was read must be in it, so each opening reads it again.
    refetchOnMount: "always",
  });
  // The server states the family's chat, so a view from another chat is unavailable here.
  const here = history.data?.chatroom_id === roomId;
  const family = here ? history.data?.items : [];
  const detail = useQuery({
    queryKey: queryKeys.visualizations.detail(id),
    queryFn: ({ signal }) => api<Visualization>(`/messages/${id}/visualization`, { signal }),
    enabled: here && !!family?.length,
    refetchOnWindowFocus: "always",
  });
  // Only a view of this chat is shown, even when the chat already holds its detail.
  const visual = here && family?.length ? detail.data : undefined;
  const active = visual?.activities.find((item) => item.id === activityId) ?? visual?.activities[0];
  useEffect(() => { if (visual) controls.register(visual); }, [controls, visual]);
  // The chat's own copies of the views seen here start again on close, so they show what changed.
  const seen = useRef(new Set<string>());
  useEffect(() => { for (const item of visual?.activities ?? []) seen.current.add(item.id); }, [visual]);
  useEffect(() => {
    const ids = seen.current;
    return () => { for (const item of ids) controls.show(item); };
  }, [controls]);
  const bindBody = useCallback((element: HTMLDivElement | null) => {
    if (!element) return;
    element.addEventListener("visualization-escape", onClose);
    return () => element.removeEventListener("visualization-escape", onClose);
  }, [onClose]);
  const current = family?.[0]?.id === id;
  // The opened version, when older than the listed ones, stays selectable under its own name.
  const numbers = useNumbering((visual?.citations ?? []).map((citation) => citation.n));
  const unlisted = !!family?.length && !family.some((item) => item.id === initialId);
  // The panel beside the chat is out of reach behind this view, so its sources open over it.
  return <SourceContext.Provider value={null}><Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
    <DialogContent showCloseButton={false} className="inset-0 top-0 left-0 flex h-dvh w-screen max-w-none translate-x-0 translate-y-0 flex-col gap-0 overflow-hidden rounded-none p-0 sm:max-w-none">
      <header className="shrink-0 border-b bg-background">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3 sm:px-6">
          <Button variant="ghost" size="icon-sm" aria-label="Close expanded view" title="Back to chat" onClick={onClose}><ArrowLeft /></Button>
          <DialogTitle className="min-w-0 flex-1 truncate" title={family?.at(-1)?.title}>{family?.at(-1)?.title ?? "Visualization"}</DialogTitle>
          <DialogDescription className="sr-only">View the visualization and choose a saved version.</DialogDescription>
          {family && (family.length > 1 || unlisted) && <label className="flex w-full items-center gap-2 text-xs text-muted-foreground sm:w-auto">
            Version
            <select aria-label="Visualization version" className="h-8 min-w-0 flex-1 rounded-md border bg-background px-2 text-sm text-foreground" value={id} onChange={(event) => { setId(event.target.value); setActivityId(""); }}>
              {family.map((item, index) => <option key={item.id} value={item.id}>{`Version ${family.length - index}${index === 0 ? " (current)" : ""} - ${formatDate(item.created_at)}`}</option>)}
              {unlisted && <option value={initialId}>An earlier version</option>}
            </select>
          </label>}
          {!!visual && visual.activities.length > 1 && <label className="flex items-center gap-2 text-xs text-muted-foreground">
            Panel
            <select aria-label="Visualization panel" className="h-8 rounded-md border bg-background px-2 text-sm text-foreground" value={active?.id} onChange={(event) => setActivityId(event.target.value)}>
              {visual.activities.map((item, index) => <option key={item.id} value={item.id}>{index + 1}</option>)}
            </select>
          </label>}
        </div>
      </header>
      <div ref={bindBody} className="min-h-0 flex-1 overflow-y-auto bg-background">
        <div className="mx-auto max-w-6xl px-4 py-4 sm:px-6 sm:py-6">
          {(history.isPending || detail.isLoading) && <Skeleton className="h-64 w-full" />}
          {history.error && <QueryError error={history.error} retry={() => void history.refetch()} />}
          {here && !!family?.length && detail.error && <QueryError error={detail.error} retry={() => void detail.refetch()} />}
          {history.isSuccess && !family?.length && <p role="status">This visualization is unavailable in this chat.</p>}
          {visual?.read_only && <p role="status" className="text-muted-foreground">The source documents for this version are no longer active.</p>}
          {active && <CitationNumbers value={numbers}>{isFigure(active)
            ? <VisualCard key={`${id}:${active.id}`} activity={active} expanded onFocus={current ? () => onAdjust(id, active.id) : undefined} />
            : <NativeVisualization key={`${id}:${active.id}`} activity={active} title={visual?.title || "Visualization"}
              onFocus={current ? () => onAdjust(id, active.id) : undefined} />}</CitationNumbers>}
        </div>
      </div>
    </DialogContent>
  </Dialog></SourceContext.Provider>;
}
