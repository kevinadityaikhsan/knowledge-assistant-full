"use client";

import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import type { Message } from "@ag-ui/core";
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { z } from "zod";
import { toast } from "sonner";

import { api, chatHeaders, patch } from "@/lib/api";
import type { ControlState, Visualization } from "@/lib/visualizations";

const scalarState = z.record(z.union([z.string(), z.number().finite(), z.boolean(), z.null()])).superRefine((state, context) => {
  if (Object.keys(state).length > 40 || JSON.stringify(state).length > 8000 || Object.keys(state).some((key) => key.length > 100 || ["__proto__", "constructor", "prototype"].includes(key))) context.addIssue({ code: "custom", message: "Control state is too large or invalid." });
});
const bridgeArgs = z.object({ activityId: z.string().max(150).optional() });
const saveArgs = bridgeArgs.extend({ state: scalarState });
const designSkill = `Create a responsive interactive explanation grounded in the supplied documents. Choose the interface around the reader's task. Use strong visual hierarchy, useful comparisons, labeled controls and compact readable spacing. Use cards, metrics, charts, diagrams or other structures when they clarify the evidence; avoid redundant headings and decorative chrome. Use the host color variables and system fonts. Give users one clear starting point and reveal detail progressively. A diagram fits the available width and grows vertically. Local controls update without model calls. Conversation and source inspection belong to the host.`;

interface Entry {
  state: ControlState;
  visual?: Pick<Visualization, "id" | "revision">;
  dirty: boolean;
  saving?: Promise<void>;
}
interface RuntimeState {
  register: (visual: Visualization) => void;
  flush: () => Promise<void>;
}
const StateContext = createContext<RuntimeState | null>(null);
const RenderContext = createContext<{
  views: Map<string, boolean>;
  update: (id: string, near: boolean | null) => void;
} | null>(null);

function ViewCache({ children }: { children: React.ReactNode }) {
  const [views, setViews] = useState(() => new Map<string, boolean>());
  const update = useCallback((id: string, near: boolean | null) => {
    setViews((current) => {
      if (near !== true && !current.has(id)) return current;
      const next = new Map(current);
      if (near === null) next.delete(id);
      else {
        if (near) next.delete(id);
        next.set(id, near);
      }
      for (const [key, visible] of next) {
        if (next.size <= 4) break;
        if (!visible) next.delete(key);
      }
      return next;
    });
  }, []);
  return <RenderContext value={{ views, update }}>{children}</RenderContext>;
}

export function useRetainedView(id: string, near: boolean): boolean {
  const cache = useContext(RenderContext);
  if (!cache) throw new Error("Interactive views require the chat runtime.");
  const { update, views } = cache;
  useEffect(() => { update(id, near); }, [id, near, update]);
  useEffect(() => () => update(id, null), [id, update]);
  return near || views.has(id);
}

function outgoingMessages(messages: Message[]): Message[] {
  if (messages.at(-1)?.role !== "tool") return messages.filter((item) => item.role === "user").slice(-1);
  const results = messages.filter((item) => item.role === "tool");
  const ids = new Set(results.map((item) => item.toolCallId));
  const calls = messages.flatMap((item) => item.role === "assistant" && item.toolCalls
    ? [{ ...item, content: "", toolCalls: item.toolCalls.filter((call) => ids.has(call.id)).map((call) => ({ ...call, function: { ...call.function, arguments: "{}" } })) }]
    : []).filter((item) => item.toolCalls.length > 0);
  return [...calls, ...results];
}

export function useViewState() {
  const value = useContext(StateContext);
  if (!value) throw new Error("Interactive views require the chat runtime.");
  return value;
}

export function ChatRuntime({ children }: { children: React.ReactNode }) {
  const cache = useQueryClient();
  const entries = useRef(new Map<string, Entry>());
  const value = useMemo(() => {
    const entry = (id: string) => {
      let current = entries.current.get(id);
      if (!current) { current = { state: {}, dirty: false }; entries.current.set(id, current); }
      return current;
    };
    async function save(id: string): Promise<void> {
      const current = entry(id);
      if (current.saving) return current.saving;
      if (!current.visual || !current.dirty) return;
      const sibling = [...entries.current.values()].find((other) => other !== current && other.visual?.id === current.visual?.id && other.saving);
      if (sibling?.saving) { await sibling.saving; return save(id); }
      current.saving = (async () => {
        while (current.dirty && current.visual) {
          const state = current.state;
          current.dirty = false;
          await cache.cancelQueries({ queryKey: ["visualization", current.visual.id] });
          const saved = await patch<Pick<Visualization, "id" | "revision" | "updated_at" | "view">>(`/messages/${current.visual.id}/visualization`, { revision: current.visual.revision, activity_id: id, state });
          for (const sibling of entries.current.values()) if (sibling.visual?.id === saved.id) sibling.visual = { id: saved.id, revision: saved.revision };
          cache.setQueryData<Visualization>(["visualization", saved.id], (previous) => previous ? { ...previous, ...saved } : previous);
        }
      })().catch(async (error) => {
        current.dirty = false;
        if (current.visual) {
          const saved = await api<Visualization>(`/messages/${current.visual.id}/visualization`).catch(() => null);
          if (saved) { current.visual = { id: saved.id, revision: saved.revision }; current.state = saved.view.state[id] ?? {}; cache.setQueryData(["visualization", saved.id], saved); }
        }
        toast.error("The view settings could not be saved. Reload the view before continuing.");
        throw error;
      }).finally(() => { current.saving = undefined; });
      return current.saving;
    }
    const state: RuntimeState = {
      register: (visual) => {
        for (const item of visual.activities) {
          const current = entry(item.id);
          if (current.visual && current.visual.revision > visual.revision) continue;
          if (!current.dirty && !current.saving) current.state = visual.view.state[item.id] ?? current.state;
          current.visual = { id: visual.id, revision: visual.revision };
          if (current.dirty) void save(item.id).catch(() => undefined);
        }
      },
      flush: async () => {
        for (const [id, current] of entries.current) if (current.dirty || current.saving) await save(id);
      },
    };
    const sandboxFunctions = [
      { name: "getViewState", description: "Read this view's saved control selections as a flat object, for example {category: 'current'}. The host supplies activityId; omit it.", parameters: bridgeArgs,
        handler: async (args: unknown) => { const { activityId } = bridgeArgs.parse(args); return activityId ? entry(activityId).state : {}; } },
      { name: "saveViewState", description: "Save this view's scalar control selections, without a model call. The host supplies activityId; omit it.", parameters: saveArgs,
        handler: async (args: unknown) => {
          const parsed = saveArgs.parse(args);
          if (!parsed.activityId) throw new Error("The view is unavailable.");
          const current = entry(parsed.activityId);
          current.state = parsed.state;
          current.dirty = true;
          await save(parsed.activityId);
          return { saved: !!current.visual };
        } },
    ];
    return { state, openGenerativeUI: { designSkill, sandboxFunctions } };
  }, [cache]);
  return <StateContext value={value.state}>
    <CopilotKitProvider runtimeUrl="/api/copilotkit" useSingleEndpoint headers={chatHeaders} messageFilter={outgoingMessages} defaultThrottleMs={50}
      openGenerativeUI={value.openGenerativeUI} enableInspector={false} showIntelligenceIndicator={false}>
      <ViewCache>{children}</ViewCache>
    </CopilotKitProvider>
  </StateContext>;
}
