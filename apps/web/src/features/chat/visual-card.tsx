"use client";

import type { ActivityMessage } from "@ag-ui/core";
import { BarChart3, ClipboardCopy, Maximize2, Table2 } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { CitationCard } from "@/features/chat/citation-card";
import { useViewState } from "@/features/chat/chat-runtime";
import { EChartsCanvas } from "@/features/chat/echarts-canvas";
import { FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { chartOptions } from "@/lib/chart-options";
import { type ChartPalette, useChartPalette, useReducedMotion } from "@/lib/echarts-theme";
import { copyGrid, downloadCsv, figureGrid, type FigureGrid } from "@/lib/figure-grid";
import type { DataView, FigureContent, RenderView } from "@/lib/figures";
import type { Citation } from "@/lib/types";
import { cn } from "@/lib/utils";

function DataTable({ grid, expanded }: { grid: FigureGrid; expanded: boolean }) {
  const [all, setAll] = useState(false);
  const rows = all || expanded ? grid.rows : grid.rows.slice(0, 12);
  return <div className="min-w-0">
    <div className="overflow-x-auto">
      <table className="w-full text-sm leading-snug">
        <caption className="sr-only">{grid.title}</caption>
        <thead className="border-b"><tr>{grid.header.map((label, at) =>
          <th key={at} scope="col" className={cn("px-2 py-1.5 text-left font-medium", grid.numeric[at] && "text-right")}>{label}</th>)}</tr></thead>
        <tbody>{rows.map((row, index) =>
          <tr key={index} className="border-b last:border-b-0">{row.map((text, at) =>
            <td key={at} className={cn("whitespace-pre-line break-words px-2 py-1.5 align-top", grid.numeric[at] && "text-right tabular-nums")}>{text}</td>)}</tr>)}</tbody>
      </table>
    </div>
    {rows.length < grid.rows.length && <Button size="xs" variant="ghost" onClick={() => setAll(true)}>Show {grid.rows.length - rows.length} more rows</Button>}
  </div>;
}

function Chart({ view, palette, reduced }: { view: DataView; palette: ChartPalette | null; reduced: boolean }) {
  const [active, setActive] = useState<number | null>(null);
  const options = palette ? chartOptions(view, palette, reduced) : null;
  const height = view.height;
  return <>
    <EChartsCanvas option={options} ariaLabel={view.title} height={height} activeIndex={active}
      onBlur={() => setActive(null)}
      onKeyDown={(event) => {
        if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const last = view.items.length - 1;
        const direction = ["ArrowLeft", "ArrowUp"].includes(event.key) ? -1 : 1;
        setActive((current) => event.key === "Home" ? 0 : event.key === "End" ? last :
          current === null ? (direction < 0 ? last : 0) : Math.max(0, Math.min(last, current + direction)));
      }} />
    <span className="sr-only" aria-live="polite">{active === null ? "" : [
      view.items[active], ...view.series.map((line) => `${line.name} ${line.points[active]?.shown || "missing"}`),
    ].join(", ")}</span>
  </>;
}

function ViewBody({ view, palette, reduced, expanded, table }: {
  view: RenderView; palette: ChartPalette | null; reduced: boolean; expanded: boolean; table: boolean;
}) {
  if (view.form === "matrix" || view.form === "table" || table) {
    return <DataTable grid={figureGrid(view, expanded)} expanded={expanded} />;
  }
  if (view.form === "stat") {
    const change = view.stat_change;
    return <div className="py-2">
      <p className="text-3xl leading-tight font-semibold tabular-nums">{view.series.at(-1)?.points[0]?.shown}</p>
      {change && <p className="text-xs text-muted-foreground">{change.value > 0 ? "+" : ""}{change.value}{view.unit === "percent" ? " pp" : ""} vs {change.period}</p>}
    </div>;
  }
  if (view.form === "small-multiples") {
    return <div className="grid min-w-0 gap-1">{view.series.map((series) =>
      <Chart key={series.name} view={{ ...view, form: "line", title: series.name, axis: series.axis, series: [series], height: 125 }}
        palette={palette} reduced={reduced} />)}</div>;
  }
  return <Chart view={view} palette={palette} reduced={reduced} />;
}

function Caption({ text, citations }: { text: string; citations: Citation[] }) {
  return <p data-figure-caption className="text-xs break-words text-muted-foreground">
    {text.split(/(\[\d+\])/).map((piece, index) => {
      const citation = piece.startsWith("[") ? citations.find(({ n }) => n === Number(piece.slice(1, -1))) : undefined;
      return citation ? <CitationCard key={index} citation={citation} className="inline-flex rounded px-0.5 font-medium text-primary hover:underline"
        label={citation.filename}>{piece}</CitationCard> : piece;
    })}
  </p>;
}

export function VisualCard({ activity, citations = [], expanded = false, onFocus, onExpand }: {
  activity: ActivityMessage;
  citations?: Citation[];
  expanded?: boolean;
  onFocus?: () => void;
  onExpand?: () => void;
}) {
  const content = activity.content as FigureContent;
  const controls = useViewState();
  const id = useId();
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(content.title || "Visual");
  const palette = useChartPalette(captured);
  const reduced = useReducedMotion();
  const [table, setTable] = useState(() => controls.read(activity.id).view === "table");
  useEffect(() => controls.watch(activity.id, () => setTable(controls.read(activity.id).view === "table")), [activity.id, controls]);

  if (!content.views?.length) return null;
  const hasChart = content.views.some((view) => !["matrix", "table", "stat"].includes(view.form));
  const overview = content.views.length > 1;
  const exportGrid = () => figureGrid(content.views.find((view) => view.form !== "stat") ?? content.views[0], expanded);

  function toggleTable() {
    setTable(!table);
    void controls.write(activity.id, { ...controls.read(activity.id), view: table ? "chart" : "table" }).catch(() => undefined);
  }

  async function copy() {
    try {
      await copyGrid(exportGrid());
      toast.success("The data is copied.");
    } catch {
      toast.error("The data could not be copied.");
    }
  }

  return <div className="group/figure min-w-0 @container">
    <figure ref={captured} aria-label={content.title} aria-describedby={`${id}-facts`} data-figure={activity.id}
      data-figure-overview={overview || undefined}
      data-figure-view={hasChart && !table ? "chart" : "table"} className="min-w-0 rounded-lg border bg-card px-3 py-2">
      <span id={`${id}-facts`} className="sr-only">{JSON.stringify(content.views.flatMap((view) => view.facts))}</span>
      <div className={cn("grid gap-3", overview && "@min-[900px]:grid-cols-[repeat(auto-fit,minmax(0,1fr))]")}>
        {content.views.map((view, index) => <section key={index} className="min-w-0">
          {overview && <h3 className="text-sm leading-snug font-medium">{view.title}</h3>}
          <ViewBody view={view} palette={palette} reduced={reduced} expanded={expanded} table={table} />
          <Caption text={view.caption} citations={citations} />
          {expanded && "state" in view && <details className="mt-2 text-xs text-muted-foreground">
            <summary className="cursor-pointer">Query</summary>
            <pre className="mt-1 overflow-x-auto whitespace-pre-wrap">{view.state.sql}</pre>
          </details>}
        </section>)}
      </div>
    </figure>
    <FrameControls label="Visual controls" quiet={!expanded} download={{ busy, run, csv: () => downloadCsv(exportGrid()) }}
      own={<>
        {hasChart && <Button size="xs" variant="ghost" aria-pressed={table} onClick={toggleTable}>
          {table ? <><BarChart3 /> Chart</> : <><Table2 /> Table</>}
        </Button>}
        <Button size="xs" variant="ghost" onClick={() => void copy()}><ClipboardCopy /> Copy</Button>
      </>} onAdjust={expanded ? onFocus : undefined}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand visual" title="Expand visual" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
