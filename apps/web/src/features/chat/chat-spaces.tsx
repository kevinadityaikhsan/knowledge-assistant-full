"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { toast } from "sonner";

import { DocumentScope } from "@/features/chat/document-scope";
import { SpaceChips } from "@/features/chat/space-chips";
import { patch } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { Chatroom, SpaceId } from "@/lib/types";

/** The spaces the chat searches, or the documents it is limited to, which can be changed or lifted. */
export function ChatSpaces({ chatroom, children }: { chatroom: Chatroom; children?: React.ReactNode }) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (changes: { space_ids?: SpaceId[]; document_ids?: string[] }) => patch<Chatroom>(`/chatrooms/${chatroom.id}`, changes),
    onSuccess: async (room) => { queryClient.setQueryData(queryKeys.chatrooms.detail(room.id), room); await queryClient.invalidateQueries({ queryKey: queryKeys.chatrooms.lists }); },
    onError: (error) => toast.error(error.message),
  });
  const row = useRef<HTMLDivElement>(null);
  return (
    <div ref={row} className="flex min-w-0 flex-wrap items-center gap-2">
      <span className="hidden text-xs text-muted-foreground md:inline">Search in</span>
      {chatroom.documents.length === 0 && (
        <SpaceChips value={chatroom.space_ids} onChange={(spaceIds) => update.mutate({ space_ids: spaceIds })} disabled={update.isPending} />
      )}
      <DocumentScope value={chatroom.documents} anchor={row} disabled={update.isPending}
        onChange={(documents) => update.mutate({ document_ids: documents.map((doc) => doc.id) })} />
      {children}
    </div>
  );
}
