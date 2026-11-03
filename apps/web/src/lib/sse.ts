import { EventSourceParserStream } from "eventsource-parser/stream";

import { apiFetch } from "@/lib/api";
import type { ReasoningEffort } from "@/lib/types";

export type ChatEvent =
  | {
      event: "status";
      data: { step: "analyzing" | "searching" | "writing"; space_ids?: string[]; effort?: ReasoningEffort };
    }
  | { event: "token"; data: { text: string } }
  | { event: "citations"; data: { citations: import("@/lib/types").Citation[] } }
  | { event: "done"; data: { user_message_id: string; message_id: string; status: string } }
  | { event: "error"; data: { code: string; message: string } };

/** Sends a question with fetch, which can POST, and reads the answer stream. */
export async function streamAnswer(
  chatroomId: string,
  content: string,
  onEvent: (event: ChatEvent) => void,
  effort?: ReasoningEffort,
): Promise<void> {
  const response = await apiFetch(`/chatrooms/${chatroomId}/messages`, {
    method: "POST",
    body: JSON.stringify({ content, reasoning_effort: effort }),
  });
  const reader = response
    .body!.pipeThrough(new TextDecoderStream())
    .pipeThrough(new EventSourceParserStream())
    .getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    onEvent({ event: value.event, data: JSON.parse(value.data) } as ChatEvent);
  }
}
