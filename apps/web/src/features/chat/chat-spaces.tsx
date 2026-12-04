"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { SearchScope } from "@/features/chat/search-scope";
import { patch } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { Chatroom, SpaceId } from "@/lib/types";

/** The spaces the chat searches, or the documents it is limited to, which can be changed or lifted. */
export function ChatSpaces({ chatroom }: { chatroom: Chatroom }) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (changes: { space_ids?: SpaceId[]; document_ids?: string[] }) => patch<Chatroom>(`/chatrooms/${chatroom.id}`, changes),
    onSuccess: async (room) => { queryClient.setQueryData(queryKeys.chatrooms.detail(room.id), room); await queryClient.invalidateQueries({ queryKey: queryKeys.chatrooms.lists }); },
    onError: (error) => toast.error(error.message),
  });
  return <SearchScope spaces={chatroom.space_ids} documents={chatroom.documents} disabled={update.isPending}
    onSpaces={(spaceIds) => update.mutate({ space_ids: spaceIds })}
    onDocuments={(documents) => update.mutate({ document_ids: documents.map((doc) => doc.id) })} />;
}
