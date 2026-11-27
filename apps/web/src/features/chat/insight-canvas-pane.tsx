"use client";

import { useQuery } from "@tanstack/react-query";
import { Maximize2, X } from "lucide-react";
import { useEffect, useState } from "react";

import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useViewState } from "@/features/chat/chat-runtime";
import { KnowledgeFigure } from "@/features/chat/knowledge-figure";
import { NativeVisualization } from "@/features/chat/native-visualization";
import { api } from "@/lib/api";
import { isFigure } from "@/lib/figures";
import { formatDate } from "@/lib/format";
import { queryKeys } from "@/lib/query-keys";
import type { Visualization, VisualizationVersionPage } from "@/lib/visualizations";

/** Side-by-side desktop analytical canvas keeping the chat transcript and composer live beside it. */
export function InsightCanvasPane({
  roomId,
  initialId,
  onClose,
  onExpandFull,
  onAdjust,
  onDrillDown,
}: {
  roomId: string;
  initialId: string;
  onClose: () => void;
  onExpandFull: (id: string) => void;
  onAdjust: (id: string, activityId: string) => void;
  onDrillDown?: (question: string, messageId: string, activityId: string) => void;
}) {
  const [id, setId] = useState(initialId);
  const controls = useViewState();
  const history = useQuery({
    queryKey: queryKeys.visualizations.versions(roomId, initialId),
    queryFn: ({ signal }) => api<VisualizationVersionPage>(`/messages/${initialId}/visualization/versions`, { signal }),
    refetchOnMount: "always",
  });
  const here = history.data?.chatroom_id === roomId;
  const family = here ? history.data?.items : [];
  const detail = useQuery({
    queryKey: queryKeys.visualizations.detail(id),
    queryFn: ({ signal }) => api<Visualization>(`/messages/${id}/visualization`, { signal }),
    enabled: here && !!family?.length,
    refetchOnWindowFocus: "always",
  });
  const visual = here && family?.length ? detail.data : undefined;
  const active = visual?.activities[0];
  useEffect(() => { if (visual) controls.register(visual); }, [controls, visual]);
  const current = family?.[0]?.id === id;

  return (
    <aside
      aria-label="Insight Canvas"
      data-insight-canvas
      className="hidden min-h-0 w-[58%] shrink-0 flex-col border-l bg-background lg:flex xl:w-[62%]"
    >
      <header className="flex h-12 shrink-0 items-center gap-2 border-b px-3">
        <span className="min-w-0 flex-1 truncate text-sm font-semibold" title={visual?.title ?? family?.at(-1)?.title}>
          {visual?.title ?? family?.at(-1)?.title ?? "Insight Canvas"}
        </span>
        {family && family.length > 1 && (
          <select
            aria-label="Canvas version"
            className="h-7 max-w-44 rounded-md border bg-background px-2 text-xs text-foreground"
            value={id}
            onChange={(event) => setId(event.target.value)}
          >
            {family.map((item, index) => (
              <option key={item.id} value={item.id}>
                {`v${family.length - index}${index === 0 ? " (current)" : ""} · ${formatDate(item.created_at)}`}
              </option>
            ))}
          </select>
        )}
        <Button variant="ghost" size="icon-xs" aria-label="Full screen view" title="Full screen view" onClick={() => onExpandFull(id)}>
          <Maximize2 />
        </Button>
        <Button variant="ghost" size="icon-xs" aria-label="Close Insight Canvas" title="Close Insight Canvas" onClick={onClose}>
          <X />
        </Button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {(history.isPending || detail.isLoading) && <Skeleton className="h-72 w-full" />}
        {history.error && <QueryError error={history.error} retry={() => void history.refetch()} />}
        {here && !!family?.length && detail.error && <QueryError error={detail.error} retry={() => void detail.refetch()} />}
        {visual?.read_only && <p role="status" className="text-sm text-muted-foreground">The source documents for this version are no longer active.</p>}
        {active && (isFigure(active)
          ? <KnowledgeFigure
              key={`canvas:${id}:${active.id}`}
              activity={active}
              inCanvas
              onFocus={current ? () => onAdjust(id, active.id) : undefined}
              onDrillDown={current && onDrillDown ? (q) => onDrillDown(q, id, active.id) : undefined}
            />
          : <NativeVisualization
              key={`canvas:${id}:${active.id}`}
              activity={active}
              title={visual?.title || "Visualization"}
              onFocus={current ? () => onAdjust(id, active.id) : undefined}
            />)}
      </div>
    </aside>
  );
}
