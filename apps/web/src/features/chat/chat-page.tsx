"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";

import { rememberFirstQuestion } from "@/features/chat/answer-runs";
import { ChatGroups } from "@/features/chat/chat-navigation";
import { ChatroomView } from "@/features/chat/chatroom-view";
import { NewChat } from "@/features/chat/new-chat";
import { SourceBeside } from "@/features/chat/source-panel";
import { VisualizationLibrary } from "@/features/chat/visualization-library";
import { SidebarButton } from "@/components/app-shell";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, post } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { Chatroom, ChatSection, SpaceId } from "@/lib/types";

export function ChatPage() {
  const { chatroomId } = useParams<{ chatroomId?: string[] }>();
  const selectedId = chatroomId?.[0];
  const router = useRouter();
  const searchParams = useSearchParams();
  // A filling link starts the page afresh, since the hidden page stays mounted.
  const link = ["q", "space", "document"].map((name) => searchParams.get(name) ?? "").join("|");
  const queryClient = useQueryClient();
  const sections = useQuery({ queryKey: queryKeys.chatSections, queryFn: () => api<{ items: ChatSection[] }>("/chat-sections") });
  const room = useQuery({ queryKey: queryKeys.chatrooms.detail(selectedId ?? ""), queryFn: () => api<Chatroom>(`/chatrooms/${selectedId}`), enabled: !!selectedId });
  const selected = room.data;
  const create = useMutation({
    mutationFn: ({ spaces, documentIds }: { spaces: SpaceId[]; question: string; documentIds: string[]; visualize: boolean }) =>
      post<Chatroom>("/chatrooms", documentIds.length ? { document_ids: documentIds } : { space_ids: spaces }),
    onSuccess: async (chatroom, { question, visualize }) => {
      rememberFirstQuestion(chatroom.id, { question, visualize });
      queryClient.setQueryData(queryKeys.chatrooms.detail(chatroom.id), chatroom);
      await Promise.all([queryKeys.chatrooms.all, queryKeys.me].map((queryKey) => queryClient.invalidateQueries({ queryKey })));
      router.push(`/chat/${chatroom.id}`);
    },
    onError: (error) => toast.error(error.message),
  });

  return (
    <SourceBeside key={selectedId}>
      <header className="flex h-12 shrink-0 items-center gap-1 px-2 lg:pl-5">
        <SidebarButton />
        <div className="min-w-0 flex-1 px-1">{selectedId && <h1 className="truncate text-sm font-medium text-muted-foreground">{selected?.title ?? "Chat"}</h1>}</div>
        <VisualizationLibrary>{(open) => <>
          {sections.error && <QueryError error={sections.error} retry={() => void sections.refetch()} />}
          <ChatGroups sections={sections.data?.items ?? []} selectedId={selectedId} selectedSectionId={selected?.section_id} mode="visualizations" active={open} />
        </>}</VisualizationLibrary>
      </header>
      {room.error && <div className="p-4"><QueryError error={room.error} retry={() => void room.refetch()} /></div>}
      {selected ? <ChatroomView key={selected.id} chatroom={selected} />
        : room.isLoading && !!selectedId ? <Skeleton className="m-4 h-24" />
          : selectedId ? !room.error && (
            <div className="grid justify-items-center gap-3 p-6 text-sm text-muted-foreground">
              <p>This chat is not available.</p>
              <Button variant="outline" onClick={() => router.push("/chat")}>Start a new chat</Button>
            </div>
          ) : (
            <NewChat key={link}
              onCreate={(spaces, question, documentIds, visualize) => create.mutateAsync({ spaces, question, documentIds, visualize })} />
          )}
    </SourceBeside>
  );
}
