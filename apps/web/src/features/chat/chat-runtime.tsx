"use client";

import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import type { Message } from "@ag-ui/core";
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { z } from "zod";
import { toast } from "sonner";

import { api, chatHeaders, patch } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { ControlState, Visualization } from "@/lib/visualizations";

const scalarState = z.record(z.union([z.string(), z.number().finite(), z.boolean(), z.null()])).superRefine((state, context) => {
  if (Object.keys(state).length > 40 || JSON.stringify(state).length > 8000 || Object.keys(state).some((key) => key.length > 100 || ["__proto__", "constructor", "prototype"].includes(key))) context.addIssue({ code: "custom", message: "Control state is too large or invalid." });
});
const bridgeArgs = z.object({ activityId: z.string().max(150).optional() });
const saveArgs = bridgeArgs.extend({ state: scalarState });

interface Entry {
  state: ControlState;
  visual?: Pick<Visualization, "id" | "revision">;
  dirty: boolean;
  saving?: Promise<void>;
}
interface RuntimeState {
  register: (visual: Visualization) => void;
  /** Saves pending control changes, of one visualization when `visualId` is given. */
  flush: (visualId?: string) => Promise<void>;
  /** Calls `reload` when the activity's saved controls changed elsewhere, so its view shows them. */
  watch: (activityId: string, reload: () => void) => () => void;
  /** Starts the activity's mounted views again, so each shows the controls it holds now. */
  show: (activityId: string) => void;
  /** The activity's control selections as last saved or set. */
  read: (activityId: string) => ControlState;
  /** Sets and saves the activity's control selections, without a model call. */
  write: (activityId: string, state: ControlState) => Promise<void>;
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
  const watchers = useRef(new Map<string, Set<() => void>>());
  const value = useMemo(() => {
    const reload = (id: string) => watchers.current.get(id)?.forEach((callback) => callback());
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
      // A sibling's failed save restored its settings, and this one still saves its own.
      if (sibling?.saving) { await sibling.saving.catch(() => undefined); return save(id); }
      current.saving = (async () => {
        while (current.dirty && current.visual) {
          const state = current.state;
          current.dirty = false;
          await cache.cancelQueries({ queryKey: queryKeys.visualizations.detail(current.visual.id) });
          const saved = await patch<Pick<Visualization, "id" | "revision" | "updated_at" | "view">>(`/messages/${current.visual.id}/visualization`, { revision: current.visual.revision, activity_id: id, state });
          for (const sibling of entries.current.values()) if (sibling.visual?.id === saved.id) sibling.visual = { id: saved.id, revision: saved.revision };
          cache.setQueryData<Visualization>(queryKeys.visualizations.detail(saved.id), (previous) => previous ? { ...previous, ...saved } : previous);
        }
      })().catch(async (error) => {
        current.dirty = false;
        const saved = current.visual && await api<Visualization>(`/messages/${current.visual.id}/visualization`).catch(() => null);
        if (saved) {
          // Every activity saves against the revision just read, and a settled one shows it.
          for (const [otherId, other] of entries.current) {
            if (other.visual?.id !== saved.id) continue;
            other.visual = { id: saved.id, revision: saved.revision };
            const next = saved.view.state[otherId] ?? {};
            if (otherId !== id && !other.dirty && !other.saving && JSON.stringify(next) !== JSON.stringify(other.state)) {
              other.state = next;
              reload(otherId);
            }
          }
          current.state = saved.view.state[id] ?? {};
          cache.setQueryData(queryKeys.visualizations.detail(saved.id), saved);
          toast.error("The view settings could not be saved, so the view shows its saved settings again.");
          reload(id);
        } else toast.error("The view settings could not be saved. Reload the view before continuing.");
        throw error;
      }).finally(() => { current.saving = undefined; });
      return current.saving;
    }
    const state: RuntimeState = {
      register: (visual) => {
        for (const item of visual.activities) {
          const current = entry(item.id);
          if (current.visual && current.visual.revision > visual.revision) continue;
          const settled = !current.dirty && !current.saving;
          const next = visual.view.state[item.id];
          // The first saved settings, or a newer revision saved elsewhere, replace what the view shows.
          const changed = settled && (!current.visual || visual.revision > current.visual.revision)
            && JSON.stringify(next ?? {}) !== JSON.stringify(current.state);
          if (settled) current.state = next ?? {};
          current.visual = { id: visual.id, revision: visual.revision };
          if (current.dirty) void save(item.id).catch(() => undefined);
          if (changed) reload(item.id);
        }
      },
      flush: async (visualId) => {
        for (const [id, current] of entries.current) {
          if ((current.dirty || current.saving) && (!visualId || current.visual?.id === visualId)) await save(id);
        }
      },
      show: (activityId) => reload(activityId),
      read: (activityId) => entry(activityId).state,
      write: async (activityId, next) => {
        const current = entry(activityId);
        current.state = scalarState.parse(next);
        current.dirty = true;
        await save(activityId);
      },
      watch: (activityId, callback) => {
        const callbacks = watchers.current.get(activityId) ?? new Set();
        callbacks.add(callback);
        watchers.current.set(activityId, callbacks);
        return () => { callbacks.delete(callback); if (!callbacks.size) watchers.current.delete(activityId); };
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
    return { state, openGenerativeUI: { sandboxFunctions } };
  }, [cache]);
  return <StateContext value={value.state}>
    <CopilotKitProvider runtimeUrl="/api/copilotkit" useSingleEndpoint headers={chatHeaders} messageFilter={outgoingMessages} defaultThrottleMs={50}
      openGenerativeUI={value.openGenerativeUI} enableInspector={false} showIntelligenceIndicator={false}>
      <ViewCache>{children}</ViewCache>
    </CopilotKitProvider>
  </StateContext>;
}
