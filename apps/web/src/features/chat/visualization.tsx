"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { History } from "lucide-react";

import { AnswerMarkdown } from "@/features/chat/answer";
import { KnowledgeFigure } from "@/features/chat/knowledge-figure";
import { NativeVisualization } from "@/features/chat/native-visualization";
import { isFigure } from "@/lib/figures";
import { useViewState } from "@/features/chat/chat-runtime";
import { QueryError } from "@/components/query-error";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { Message } from "@/lib/types";
import type { Visualization } from "@/lib/visualizations";
import { queryKeys } from "@/lib/query-keys";

export function MessageVisualization({ message, onFocus, earlier, onOpen, onOpenCanvas, onDrillDown }: {
  message: Message;
  onFocus?: (messageId: string, activityId: string) => void;
  earlier?: boolean;
  onOpen?: () => void;
  onOpenCanvas?: () => void;
  onDrillDown?: (question: string, messageId: string, activityId: string) => void;
}) {
  const controls = useViewState();
  const root = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  useEffect(() => {
    if (!root.current) return;
    const observer = new IntersectionObserver(([entry]) => setNear(entry.isIntersecting), { root: root.current.closest("[data-conversation-scroll]"), rootMargin: "600px" });
    observer.observe(root.current);
    return () => observer.disconnect();
  }, []);
  const query = useQuery({
    queryKey: queryKeys.visualizations.detail(message.visualization_id ?? ""),
    queryFn: () => api<Visualization>(`/messages/${message.visualization_id}/visualization`),
    enabled: !!message.visualization_id && near && !earlier,
    staleTime: 30_000,
    refetchOnWindowFocus: "always",
  });
  const visual = query.data;
  useEffect(() => { if (visual) controls.register(visual); }, [controls, visual]);
  const parts = message.parts?.length ? message.parts : [{ type: "text" as const, id: message.id, text: message.content }];
  return <div ref={root} className="space-y-3">
    {parts.map((part) => {
      if (part.type === "text") return part.text ? <AnswerMarkdown key={part.id} content={part.text} citations={message.citations ?? []} /> : null;
      if (earlier) return null;
      const activity = visual?.activities.find((item) => item.id === part.id);
      if (activity && isFigure(activity)) return <KnowledgeFigure key={activity.id} activity={activity} onExpand={onOpen} onOpenCanvas={onOpenCanvas} onFocus={() => onFocus?.(visual!.id, activity.id)} onDrillDown={onDrillDown ? (question) => onDrillDown(question, visual!.id, activity.id) : undefined} />;
      return activity ? <NativeVisualization key={activity.id} activity={activity} active={near} title={visual?.title || "Visualization"} onExpand={onOpen} onFocus={() => onFocus?.(visual!.id, activity.id)} /> : !query.error && !visual?.read_only ? <Skeleton key={part.id} className="h-64 w-full" /> : null;
    })}
    {earlier && <Button variant="outline" size="sm" onClick={onOpen}><History /> Earlier visualization</Button>}
    {!earlier && query.error && <QueryError error={query.error} retry={() => void query.refetch()} />}
    {!earlier && visual?.read_only && <p className="rounded-lg border px-3 py-2 text-sm text-muted-foreground">This saved view is available as a source summary. Ask for a new visualization to explore active documents.</p>}
    {message.visualization_error && <p role="alert" className="text-sm text-destructive">{message.visualization_error}</p>}
  </div>;
}
