/** The chat's answer runs: the start page's first question, run errors and stopping a run. */

import { chatHeaders } from "@/lib/api";

interface FirstQuestion {
  question: string;
  visualize: boolean;
}

const firstQuestions = new Map<string, FirstQuestion>();

/** Keeps the question typed on the start page until its new chat opens and sends it. */
export function rememberFirstQuestion(roomId: string, question: FirstQuestion): void {
  firstQuestions.set(roomId, question);
}

/** The start page's question for a new chat, given out once. */
export function takeFirstQuestion(roomId: string): FirstQuestion | undefined {
  const question = firstQuestions.get(roomId);
  firstQuestions.delete(roomId);
  return question;
}

export const BUSY = "An answer is still being written in this chat. It appears here once it is saved.";

// An answer continues on the server when its page closes. A recent question without an answer is
// still being answered, so the history is read again until the answer is saved.
export const ANSWER_WINDOW_MS = 240_000;

export const ANSWER_POLL_MS = 3000;

export function runError(event: object): string {
  const { message, code } = event as { message?: unknown; code?: unknown };
  if (code === "THREAD_ALREADY_RUNNING") return BUSY;
  return typeof message === "string" ? message : "The answer failed.";
}

/** Stops the answer being written in a chat, which another page may have started. */
export async function stopAnswer(chatroomId: string): Promise<void> {
  const response = await fetch("/api/copilotkit", {
    method: "POST",
    headers: { ...(await chatHeaders()), "Content-Type": "application/json" },
    body: JSON.stringify({ method: "agent/stop", params: { agentId: "default", threadId: chatroomId } }),
  });
  if (!response.ok) throw new Error("The answer could not be stopped. Try again.");
}
