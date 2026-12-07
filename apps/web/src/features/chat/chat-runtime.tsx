"use client";

import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import type { Message } from "@ag-ui/core";

import { chatHeaders } from "@/lib/api";
import { visualTheme, visualUI } from "@/lib/generative-ui/catalog";

/** The server keeps the chat's history, so a run sends only the question it answers. */
function outgoingMessages(messages: Message[]): Message[] {
  return messages.filter((item) => item.role === "user").slice(-1);
}

export function ChatRuntime({ children }: { children: React.ReactNode }) {
  return <CopilotKitProvider runtimeUrl="/api/copilotkit" useSingleEndpoint headers={chatHeaders} messageFilter={outgoingMessages} defaultThrottleMs={50}
    generativeUI={{ ui: visualUI, theme: visualTheme }} enableInspector={false} showIntelligenceIndicator={false}>
    {children}
  </CopilotKitProvider>;
}
