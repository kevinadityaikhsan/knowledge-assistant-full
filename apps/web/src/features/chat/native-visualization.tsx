"use client";

import type { ActivityMessage } from "@ag-ui/core";
import { OpenGenerativeUIActivityRenderer, OpenGenerativeUIContentSchema } from "@copilotkit/react-core/v2";
import { Maximize2, Minimize2, RotateCcw } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useRetainedView, useViewState } from "@/features/chat/chat-runtime";
import { FIGURE_WIDTH, FrameControls } from "@/features/chat/frame-controls";
import { useNumberingJson } from "@/lib/citation-numbers";
import { cn } from "@/lib/utils";

export function hasVisualContent(content: ActivityMessage["content"]): boolean {
  return !!content.cssComplete && Array.isArray(content.html) && content.html.some((item) => typeof item === "string" && item.trim());
}

export function NativeVisualization({ activity, onFocus, onExpand, title, active = true }: {
  activity: ActivityMessage; onFocus?: () => void; onExpand?: () => void; title?: string; active?: boolean;
}) {
  const parsed = OpenGenerativeUIContentSchema.safeParse(activity.content);
  const initialHeight = Math.max(120, Math.min(12_000, parsed.success ? parsed.data.initialHeight ?? 360 : 360));
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState(false);
  const [version, setVersion] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const numbering = useNumberingJson();
  const [downloading, setDownloading] = useState(false);
  // Set before the first await, so a second activation can't start a second capture.
  const capturing = useRef(false);
  const [height, setHeight] = useState(initialHeight);
  const [flowHeight, setFlowHeight] = useState(360);
  // Adjusting an expanded view closes it first, then the question box takes focus.
  const afterClose = useRef<(() => void) | null>(null);
  const cacheId = useId();
  const retained = useRetainedView(cacheId, active || expanded);
  const controls = useViewState();
  // Settings saved elsewhere start the view again, which reads them on load.
  useEffect(() => controls.watch(activity.id, () => { setError(false); setVersion((current) => current + 1); }), [controls, activity.id]);
  useEffect(() => {
    const element = root.current;
    if (!element) return;
    const fail = () => setError(true);
    const escape = () => setExpanded(false);
    element.addEventListener("visualization-error", fail);
    element.addEventListener("visualization-escape", escape);
    const observer = new ResizeObserver(() => { const value = element.querySelector(".document-ui")?.getBoundingClientRect().height; if (value && value > 100) setHeight(Math.ceil(value)); });
    observer.observe(element);
    return () => { observer.disconnect(); element.removeEventListener("visualization-error", fail); element.removeEventListener("visualization-escape", escape); };
  }, []);
  useEffect(() => {
    if (!expanded) return;
    const focused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const siblings = new Map<HTMLElement, boolean>();
    let branch: HTMLElement | null = root.current;
    while (branch?.parentElement) {
      for (const sibling of branch.parentElement.children) if (sibling instanceof HTMLElement && sibling !== branch) { siblings.set(sibling, sibling.inert); sibling.toggleAttribute("inert", true); }
      branch = branch.parentElement;
    }
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const close = (event: KeyboardEvent) => { if (event.key === "Escape") setExpanded(false); };
    document.addEventListener("keydown", close);
    root.current?.querySelector<HTMLButtonElement>('button[aria-label="Close expanded view"]')?.focus();
    return () => {
      document.body.style.overflow = previous;
      document.removeEventListener("keydown", close);
      for (const [element, inert] of siblings) element.toggleAttribute("inert", inert);
      const next = afterClose.current;
      afterClose.current = null;
      if (next) next();
      else focused?.focus();
    };
  }, [expanded]);
  if (!parsed.success) return <p className="text-sm text-destructive">This interactive view could not be read.</p>;
  const content = { ...parsed.data, initialHeight: height };
  const hasMarkup = hasVisualContent(content);
  async function download(format: "pdf" | "png" | "docx") {
    if (!root.current || capturing.current || !title) return;
    capturing.current = true;
    setDownloading(true);
    try {
      const panel = root.current;
      const { downloadPanel } = await import("@/lib/generative-ui/download");
      await downloadPanel(panel, title, format);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The visualization could not be downloaded.");
    } finally {
      capturing.current = false;
      setDownloading(false);
    }
  }
  return <div style={expanded ? { height: flowHeight } : undefined}><div ref={root} data-activity-id={activity.id} data-citation-numbers={numbering} role={expanded ? "dialog" : undefined} aria-modal={expanded || undefined} aria-label={expanded ? "Interactive document explanation" : undefined} className={cn("group/view min-w-0", !expanded && FIGURE_WIDTH, expanded && "fixed inset-0 z-50 overflow-y-auto bg-background p-4 sm:p-8")}>
    <div className={cn(expanded && "mx-auto max-w-6xl")}>
      <div className="document-ui min-w-0">
        {hasMarkup ? retained ? <OpenGenerativeUIActivityRenderer key={version} activityType={activity.activityType} content={content} message={activity} agent={null} /> : <div style={{ height }} /> : <p role="status" className="text-sm text-muted-foreground">Preparing the interactive explanation…</p>}
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-destructive">The interactive controls could not finish. Reload the view or ask for an adjustment.</p>}
      <FrameControls label="Interactive view controls"
        download={title ? { busy: downloading, disabled: !hasMarkup || !retained, run: (format) => void download(format) } : undefined}
        onAdjust={onFocus && (() => { if (expanded) { afterClose.current = onFocus; setExpanded(false); } else onFocus(); })}>
        <Button size="icon-xs" variant="ghost" aria-label="Reload interactive view" title="Reload interactive view" onClick={() => { setError(false); setVersion((current) => current + 1); }}><RotateCcw /></Button>
        {(!title || onExpand) && <Button size="icon-xs" variant="ghost" aria-label={expanded ? "Close expanded view" : "Expand interactive view"} title={expanded ? "Close expanded view" : "Expand interactive view"} onClick={() => { if (onExpand) { onExpand(); return; } if (!expanded) setFlowHeight(root.current?.offsetHeight ?? height); setExpanded((current) => !current); }}>{expanded ? <Minimize2 /> : <Maximize2 />}</Button>}
      </FrameControls>
    </div>
  </div></div>;
}
