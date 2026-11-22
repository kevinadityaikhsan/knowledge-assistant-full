"use client";

import { useSigma } from "@react-sigma/core";
import { useEffect, useRef } from "react";

import { type GraphPalette } from "@/features/graph/colors";
import { LabelSide } from "@/features/graph/scene";

export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface Disc {
  node: string;
  x: number;
  y: number;
  r: number;
}

export const LABEL_GAP = 4;

export const HALO = 4;

export const LABEL_MARGIN = 4;

// A label cut shorter than this says too little to show.
export const MIN_LABEL = 60;

export function overlaps(a: Box, b: Box): boolean {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

/** Whether a label's box covers part of a node's disc. */
export function covers(box: Box, disc: Disc): boolean {
  const dx = disc.x - Math.max(box.left, Math.min(disc.x, box.right));
  const dy = disc.y - Math.max(box.top, Math.min(disc.y, box.bottom));
  return dx * dx + dy * dy < disc.r * disc.r;
}

/** How wide a label beside its node may be before it reaches another node on that side. */
export function room(node: string, side: LabelSide, x: number, y: number, box: Box, discs: Disc[]): number {
  if (side === "below") return Infinity;
  const half = (box.bottom - box.top) / 2;
  let limit = Infinity;
  for (const disc of discs) {
    if (disc.node === node || Math.abs(disc.y - y) >= disc.r + half) continue;
    if (side === "right" && disc.x > x) limit = Math.min(limit, disc.x - disc.r - LABEL_GAP - box.left);
    if (side === "left" && disc.x < x) limit = Math.min(limit, box.right - disc.x - disc.r - LABEL_GAP);
  }
  return limit;
}

/** The label cut with an ellipsis to fit `width`, or null when too little of it would be left. */
export function fit(context: CanvasRenderingContext2D, label: string, width: number): string | null {
  if (width < MIN_LABEL) return null;
  for (let end = label.length - 1; end > 0; end--) {
    const text = `${label.slice(0, end).trimEnd()}…`;
    if (context.measureText(text).width <= width) return text;
  }
  return null;
}

/** Where a label goes beside its node, by the side `labelSide` names. */
export function labelBox(side: LabelSide, x: number, y: number, size: number, width: number, height: number): Box {
  if (side === "left") return { left: x - size - LABEL_GAP - width, top: y - height / 2, right: x - size - LABEL_GAP, bottom: y + height / 2 };
  if (side === "below") return { left: x - width / 2, top: y + size + 2, right: x + width / 2, bottom: y + size + 2 + height };
  return { left: x + size + LABEL_GAP, top: y - height / 2, right: x + size + LABEL_GAP + width, bottom: y + height / 2 };
}

/** Draw priority labels on an overlay canvas, omitting overlaps and clipping near nodes.
 * Background halos keep text readable over graph elements. */
export function LabelLayer({ palette, font, avoidNodes }: { palette: GraphPalette; font: string; avoidNodes: boolean }) {
  const sigma = useSigma();
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const widths = new Map<string, number>();
    const draw = () => {
      const element = canvas.current;
      if (!element) return;
      const { width, height } = sigma.getDimensions();
      const ratio = window.devicePixelRatio || 1;
      if (element.width !== Math.round(width * ratio) || element.height !== Math.round(height * ratio)) {
        element.width = Math.round(width * ratio);
        element.height = Math.round(height * ratio);
      }
      const context = element.getContext("2d");
      if (!context) return;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      const settings = sigma.getSettings();
      const fontSize = settings.labelSize;
      context.font = `500 ${fontSize}px ${font}`;
      const candidates: { node: string; label: string; side: LabelSide; x: number; y: number; size: number; forced: boolean; rank: number }[] = [];
      const discs: Disc[] = [];
      sigma.getGraph().forEachNode((node) => {
        const data = sigma.getNodeDisplayData(node);
        if (!data || data.hidden) return;
        const size = sigma.scaleSize(data.size);
        const { x, y } = sigma.framedGraphToViewport(data);
        // Dimmed entities, whose labels are blank, don't stop the overview's lit labels.
        if (avoidNodes || data.label) discs.push({ node, x, y, r: size });
        if (!data.label || (!data.forceLabel && size < settings.labelRenderedSizeThreshold)) return;
        if (x < -100 || x > width + 100 || y < -20 || y > height + 20) return;
        const side = (data as { labelSide?: LabelSide }).labelSide ?? "right";
        const forced = Boolean(data.forceLabel);
        candidates.push({ node, label: data.label, side, x, y, size, forced, rank: (forced ? 1000 : 0) + (data.highlighted ? 500 : 0) + size });
      });
      candidates.sort((a, b) => b.rank - a.rank);
      const placed: Box[] = [];
      context.lineJoin = "round";
      context.lineWidth = HALO;
      context.strokeStyle = palette.halo;
      context.fillStyle = palette.label;
      context.textBaseline = "middle";
      /** The label, cut to fit if need be, on one side of its node; null where it can't go. */
      const spot = ({ node, x, y, size, forced, label }: (typeof candidates)[number], side: LabelSide) => {
        let textWidth = widths.get(label) ?? context.measureText(label).width;
        widths.set(label, textWidth);
        let box = labelBox(side, x, y, size, textWidth, fontSize + 2);
        let space = side === "left" ? box.right - LABEL_MARGIN
          : side === "right" ? width - LABEL_MARGIN - box.left
            : 2 * Math.min(x - LABEL_MARGIN, width - LABEL_MARGIN - x);
        if (avoidNodes) space = Math.min(space, room(node, side, x, y, box, discs));
        if (space < textWidth) {
          const cut = fit(context, label, space);
          if (!cut) return null;
          label = cut;
          textWidth = context.measureText(cut).width;
          box = labelBox(side, x, y, size, textWidth, fontSize + 2);
        }
        if (box.top < LABEL_MARGIN || box.bottom > height - LABEL_MARGIN) return null;
        if (placed.some((other) => overlaps(other, box))) return null;
        // On the overview a label lying over another entity would read as that entity's name.
        if (!avoidNodes && !forced && discs.some((disc) => disc.node !== node && covers(box, disc))) return null;
        return { label, box };
      };
      for (const candidate of candidates) {
        const { x, size, side: preferred } = candidate;
        const textWidth = widths.get(candidate.label) ?? context.measureText(candidate.label).width;
        const first = !avoidNodes && preferred === "right" && x + size + LABEL_GAP + textWidth > width - LABEL_MARGIN ? "left" : preferred;
        // The overview tries the other side, then below, before leaving a label out.
        const others: LabelSide[] = avoidNodes || first === "below" ? [] : [first === "left" ? "right" : "left", "below"];
        let found = spot(candidate, first);
        for (const side of others) found ??= spot(candidate, side);
        if (!found) continue;
        placed.push(found.box);
        context.strokeText(found.label, found.box.left, (found.box.top + found.box.bottom) / 2);
        context.fillText(found.label, found.box.left, (found.box.top + found.box.bottom) / 2);
      }
    };
    draw();
    sigma.on("afterRender", draw);
    return () => {
      sigma.off("afterRender", draw);
    };
  }, [sigma, palette, font, avoidNodes]);

  return <canvas ref={canvas} aria-hidden className="pointer-events-none absolute inset-0 size-full" />;
}
