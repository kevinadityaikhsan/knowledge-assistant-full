"use client";

import { familyOf, useGraphPalette } from "@/components/graph/colors";

export function TypeDot({ type }: { type: string }) {
  const palette = useGraphPalette();
  return <span aria-hidden className="size-2 shrink-0 rounded-full" style={{ backgroundColor: palette[familyOf(type).id] }} />;
}
