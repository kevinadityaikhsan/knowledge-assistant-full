"use client";

import { useCamera, useSigma } from "@react-sigma/core";
import { Maximize, Minus, Plus } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { type Caption, type Point } from "@/features/graph/layouts";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Scene } from "@/features/graph/scene";

/** Keeps overlay positions in step with the camera, in container pixels. */
export function useViewport<T extends Point>(points: T[]): (T & { left: number; top: number })[] {
  const sigma = useSigma();
  const [placed, setPlaced] = useState<(T & { left: number; top: number })[]>([]);
  useEffect(() => {
    let shown: string | null = null;
    const update = () => {
      const next = points.map((point) => {
        const { x, y } = sigma.graphToViewport(point);
        return { ...point, left: x, top: y };
      });
      const key = next.map(({ left, top }) => `${left},${top}`).join(";");
      if (key === shown) return;
      shown = key;
      setPlaced(next);
    };
    update();
    sigma.on("afterRender", update);
    return () => {
      sigma.off("afterRender", update);
    };
  }, [sigma, points]);
  return placed;
}

/** The facts' actions on a path's edges. */
export function Captions({ captions }: { captions: Caption[] }) {
  const placed = useViewport(captions);
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden">
      {placed.map((caption, index) => (
        <span key={index} style={{ left: caption.left, top: caption.top }}
          className="absolute -translate-x-1/2 -translate-y-1/2 rounded bg-card/85 px-1 text-[11px] font-medium text-muted-foreground">
          {caption.label}
        </span>
      ))}
    </div>
  );
}

export const CARD_WIDTH = 256;

export const CARD_GAP = 14;

/** A card describing the entity or document under the pointer, opening inward from the edges. */
export function HoverCard({ scene, node }: { scene: Scene; node: string | null }) {
  const sigma = useSigma();
  const points = useMemo(() => {
    if (!node || !scene.graph.hasNode(node)) return [];
    const attributes = scene.graph.getNodeAttributes(node);
    return [{ x: attributes.x as number, y: attributes.y as number, attributes }];
  }, [scene, node]);
  const [card] = useViewport(points);
  if (!card) return null;
  const { attributes } = card;
  const { width, height } = sigma.getDimensions();
  const right = card.left + CARD_GAP + CARD_WIDTH <= width;
  const below = card.top <= height / 2;
  return (
    <div role="tooltip"
      style={{
        left: right ? card.left + CARD_GAP : Math.max(4, card.left - CARD_GAP - CARD_WIDTH),
        top: below ? card.top + CARD_GAP : card.top - CARD_GAP,
        width: CARD_WIDTH,
      }}
      className={cn("pointer-events-none absolute z-10 grid gap-1 rounded-lg border bg-popover p-2.5 text-xs shadow-md pointer-coarse:hidden",
        !below && "-translate-y-full")}>
      <p className="flex items-baseline justify-between gap-3">
        <span className="min-w-0 text-sm font-medium wrap-anywhere">{attributes.name}</span>
        <span className="shrink-0 text-muted-foreground">{attributes.hub ? "document" : attributes.entityType}</span>
      </p>
      {attributes.hub ? (
        <>
          {attributes.facts !== null && <p className="text-muted-foreground">{attributes.facts} facts in this document.</p>}
          {attributes.summary && <p className="line-clamp-3 leading-relaxed text-muted-foreground">{attributes.summary}</p>}
          <p className="text-muted-foreground">Click to show only this document.</p>
        </>
      ) : (
        <>
          {attributes.degree !== null && <p className="text-muted-foreground">{attributes.degree === 1 ? "1 fact" : `${attributes.degree} facts`} about it.</p>}
          {attributes.documents.length > 0 && (
            <p className="text-muted-foreground">In {attributes.documents.join(", ")}</p>
          )}
        </>
      )}
    </div>
  );
}

export function Controls() {
  const { zoomIn, zoomOut, reset } = useCamera({ duration: 200, factor: 1.5 });
  return (
    <div className="absolute right-3 bottom-3 flex flex-col gap-1 rounded-lg border bg-card/90 p-1 shadow-xs backdrop-blur">
      <Button variant="ghost" size="icon-sm" aria-label="Zoom in" onClick={() => zoomIn()}><Plus /></Button>
      <Button variant="ghost" size="icon-sm" aria-label="Zoom out" onClick={() => zoomOut()}><Minus /></Button>
      <Button variant="ghost" size="icon-sm" aria-label="Fit the graph" onClick={() => reset()}><Maximize /></Button>
    </div>
  );
}
