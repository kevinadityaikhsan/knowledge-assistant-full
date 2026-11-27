"use client";

import { type RefObject, useEffect, useState } from "react";

export interface ChartPalette {
  series: string[];
  foreground: string;
  mutedForeground: string;
  border: string;
  muted: string;
  card: string;
  popover: string;
  popoverForeground: string;
  fontFamily: string;
}

const SERIES_TOKENS = ["--chart-1", "--chart-2", "--chart-3", "--chart-4", "--chart-5"];

/** Resolves a CSS custom property into an sRGB color string that SVG chart engines parse cleanly. */
function resolveToken(node: HTMLElement, token: string): string {
  const raw = getComputedStyle(node).getPropertyValue(token).trim();
  if (!raw || typeof document === "undefined") return raw;
  const canvas = document.createElement("canvas");
  canvas.width = 1;
  canvas.height = 1;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return raw;
  ctx.clearRect(0, 0, 1, 1);
  ctx.fillStyle = raw;
  ctx.fillRect(0, 0, 1, 1);
  const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
  const alpha = +(a / 255).toFixed(3);
  const fn = a < 255 ? "rgba" : "rgb";
  const open = "(";
  return a < 255 ? `${fn}${open}${r},${g},${b},${alpha})` : `${fn}${open}${r},${g},${b})`;
}

export function readChartPalette(node: HTMLElement): ChartPalette {
  const style = getComputedStyle(node);
  return {
    series: SERIES_TOKENS.map((token) => resolveToken(node, token)),
    foreground: resolveToken(node, "--foreground"),
    mutedForeground: resolveToken(node, "--muted-foreground"),
    border: resolveToken(node, "--border"),
    muted: resolveToken(node, "--muted"),
    card: resolveToken(node, "--card"),
    popover: resolveToken(node, "--popover"),
    popoverForeground: resolveToken(node, "--popover-foreground"),
    fontFamily: style.fontFamily || "sans-serif",
  };
}

/** Tracks the resolved host theme tokens for a chart container across light and dark switches. */
export function useChartPalette(ref: RefObject<HTMLElement | null>): ChartPalette | null {
  const [palette, setPalette] = useState<ChartPalette | null>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const sync = () => setPalette(readChartPalette(node));
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class", "style"] });
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    media.addEventListener("change", sync);
    return () => {
      observer.disconnect();
      media.removeEventListener("change", sync);
    };
  }, [ref]);
  return palette;
}

/** Whether the reader prefers reduced motion, disabling chart entrance animations. */
export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduced(media.matches);
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, []);
  return reduced;
}
