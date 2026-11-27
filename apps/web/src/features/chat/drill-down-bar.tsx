"use client";

import { GitBranch, Layers, TrendingUp, X } from "lucide-react";

import { Button } from "@/components/ui/button";

export interface DrillTarget {
  label: string;
  value?: string | null;
  cell?: string | null;
}

/** Contextual drill-down actions triggered by clicking a bar, line series or table row. */
export function DrillDownBar({
  target,
  source,
  onDrillDown,
  onClear,
}: {
  target: DrillTarget;
  source: { document: string; worksheet: string };
  onDrillDown: (question: string) => void;
  onClear: () => void;
}) {
  const scope = source.worksheet ? `${source.worksheet} of ${source.document}` : source.document;
  const where = target.cell ? `${source.worksheet} ${target.cell}`.trim() : null;
  return (
    <div
      role="region"
      aria-label={`Explore ${target.label}`}
      data-drilldown
      className="flex flex-wrap items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/5 px-2.5 py-1.5 text-xs"
    >
      <span className="font-medium text-foreground">
        {target.label}
        {target.value ? ` (${target.value})` : ""}
      </span>
      {where && <span className="text-muted-foreground">· {where}</span>}
      <div className="ml-auto flex flex-wrap items-center gap-1">
        <Button
          size="xs"
          variant="outline"
          onClick={() => {
            onDrillDown(`Break down ${target.label} into its component or subcategory rows from ${scope}.`);
            onClear();
          }}
        >
          <Layers /> Break down
        </Button>
        <Button
          size="xs"
          variant="outline"
          onClick={() => {
            onDrillDown(`Chart how ${target.label} changed across all available periods in ${scope}.`);
            onClear();
          }}
        >
          <TrendingUp /> Show trend
        </Button>
        <Button
          size="xs"
          variant="outline"
          onClick={() => {
            onDrillDown(`Compare ${target.label} across regions or subgroups in ${source.document}.`);
            onClear();
          }}
        >
          <GitBranch /> Compare groups
        </Button>
        <Button size="icon-xs" variant="ghost" aria-label="Dismiss exploration actions" onClick={onClear}>
          <X />
        </Button>
      </div>
    </div>
  );
}
