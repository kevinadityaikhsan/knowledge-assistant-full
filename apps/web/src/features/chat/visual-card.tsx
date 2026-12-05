"use client";

import type { ActivityMessage } from "@ag-ui/core";
import { BarChart3, ClipboardCopy, Maximize2, Table2 } from "lucide-react";
import { type KeyboardEvent, useId, useMemo, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { EChartsCanvas } from "@/features/chat/echarts-canvas";
import { FIGURE_WIDTH, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { MatrixBlockView } from "@/features/chat/matrix-figure";
import { chartOptions, legendItems } from "@/lib/chart-options";
import { type ChartPalette, useChartPalette, useReducedMotion } from "@/lib/echarts-theme";
import { useShownNumber } from "@/lib/citation-numbers";
import { copyGrid, downloadCsv, matrixGrid, specGrid } from "@/lib/figure-grid";
import { captionLines, type Spec, type VisualContent, type VisualView } from "@/lib/figures";
import { cn } from "@/lib/utils";

const SHOWN_ROWS = 12;

/** The facts the prose was written from, as one sentence per fact for assistive technology. */
function factsText(facts: Record<string, unknown>, prefix = ""): string[] {
  return Object.entries(facts).flatMap(([key, value]) => value && typeof value === "object"
    ? factsText(value as Record<string, unknown>, `${prefix}${key.replace(/_/g, " ")}, `)
    : [`${prefix}${key.replace(/_/g, " ")}: ${String(value)}.`]);
}

function TableView({ spec, cells, all }: { spec: Spec; cells: boolean; all: boolean }) {
  const [more, setMore] = useState(all);
  const grid = specGrid(spec, cells);
  const rows = more ? grid.rows : grid.rows.slice(0, SHOWN_ROWS);
  return <div className="overflow-x-auto">
    <table className="w-full border-collapse text-left text-sm">
      <caption className="sr-only">{spec.title}</caption>
      <thead><tr className="border-b text-xs text-muted-foreground">
        {grid.header.map((name, at) => <th key={`${name}-${at}`} scope="col" className={cn("py-1.5 pr-3 font-medium last:pr-0", grid.numeric[at] && "text-right")}>{name}</th>)}
      </tr></thead>
      <tbody>{rows.map((row, index) => <tr key={index} className="border-b last:border-0">
        {row.map((text, at) => at === 0
          ? <th key={at} scope="row" className="py-1.5 pr-3 text-left font-normal">{text}</th>
          : <td key={at} className={cn("py-1.5 pr-3 last:pr-0", grid.numeric[at] ? "text-right tabular-nums" : "text-xs text-muted-foreground")}>{text}</td>)}
      </tr>)}</tbody>
    </table>
    {!more && grid.rows.length > SHOWN_ROWS && <Button size="xs" variant="ghost" className="mt-1" onClick={() => setMore(true)}>Show all {grid.rows.length} rows</Button>}
  </div>;
}

function TileView({ spec }: { spec: Spec }) {
  const tile = spec.tile!;
  return <div className="grid gap-0.5">
    <span className="text-xs text-muted-foreground">{tile.item}</span>
    <span className="text-2xl font-semibold tracking-tight tabular-nums">{tile.value}{spec.unit === "%" ? "%" : ""}</span>
    {tile.change && <span className="text-xs text-muted-foreground tabular-nums">{tile.change} vs {tile.against}</span>}
  </div>;
}

function ChartView({ spec, palette, reduced }: { spec: Spec; palette: ChartPalette | null; reduced: boolean }) {
  const [active, setActive] = useState<number | null>(null);
  const [width, setWidth] = useState(640);
  const option = useMemo(() => palette && chartOptions(spec, palette, reduced, width), [spec, palette, reduced, width]);
  const count = spec.form === "stacked" ? spec.series.length : spec.axis.length;
  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
    if (step) { event.preventDefault(); setActive((at) => at === null ? 0 : (at + step + count) % count); }
    else if (event.key === "Escape") setActive(null);
  }
  const legend = palette ? legendItems(spec, palette) : [];
  return <div className="grid gap-2">
    {legend.length > 0 && <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {legend.map((item) => <li key={item.name} className="inline-flex items-center gap-1.5">
        <span aria-hidden className={cn("inline-block shrink-0", item.line ? "w-3 border-t-2" : "size-2.5 rounded-xs", item.line === "dashed" && "border-dashed")}
          style={item.line ? { borderColor: item.color, opacity: item.opacity } : { backgroundColor: item.color, opacity: item.opacity }} />
        {item.name}
      </li>)}
    </ul>}
    <EChartsCanvas option={option} height={spec.height} ariaLabel={spec.title} activeIndex={active} onKeyDown={onKey} onBlur={() => setActive(null)} onResize={setWidth} />
  </div>;
}

function ViewBody({ view, content, palette, reduced, table, expanded, overview }: {
  view: VisualView; content: VisualContent; palette: ChartPalette | null; reduced: boolean; table: boolean; expanded: boolean; overview: boolean;
}) {
  const { spec } = view;
  const shown = useShownNumber();
  const drawn = spec.form === "tile" ? <TileView spec={spec} />
    : table || spec.form === "table" ? <TableView spec={spec} cells={expanded} all={expanded} />
    : <ChartView spec={spec} palette={palette} reduced={reduced} />;
  return <section className="grid min-w-0 content-start gap-2" aria-label={overview ? view.title ?? spec.title : undefined}>
    {overview && <h3 className="text-sm font-medium">{view.title ?? spec.title}</h3>}
    {drawn}
    <p className="text-xs text-muted-foreground">
      {captionLines(spec.caption, content.documents, expanded, shown).map((line) => <span key={line} className="block in-data-[exporting=true]:hidden">{line}</span>)}
      {captionLines(spec.caption, content.documents, true, shown).map((line) => <span key={line} className="hidden in-data-[exporting=true]:block">{line}</span>)}
    </p>
  </section>;
}

/** A visual answer: its chart and caption line, with its table, downloads and larger view on demand. */
export function VisualCard({ activity, expanded = false, onFocus, onExpand }: {
  activity: ActivityMessage;
  expanded?: boolean;
  onFocus?: () => void;
  onExpand?: () => void;
}) {
  const content = activity.content as VisualContent;
  const shown = useShownNumber();
  const describedBy = useId();
  const reduced = useReducedMotion();
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(content.title || "Visual");
  const palette = useChartPalette(captured);
  const [table, setTable] = useState(false);
  if (content.status !== "ready" || (!content.views?.length && !content.matrix)) {
    return <p role="status" className="rounded-lg border px-3 py-2 text-sm text-muted-foreground">This visual is unavailable.</p>;
  }
  const views = content.views ?? [];
  const charts = views.some((view) => !["table", "tile"].includes(view.spec.form));
  const grid = () => content.matrix ? matrixGrid(content.matrix, shown) : specGrid((views.find((v) => v.spec.form !== "tile") ?? views[0]).spec, true);
  async function copy() {
    try {
      await copyGrid(grid());
      toast.success("The table is copied.");
    } catch {
      toast.error("The table couldn't be copied.");
    }
  }
  const facts = views.flatMap((view) => factsText(view.facts)).join(" ");
  const query = typeof content.state?.sql === "string" ? content.state.sql : "";
  return <div className={cn("group/frame min-w-0", FIGURE_WIDTH)}>
    <figure ref={captured} aria-label={content.title} aria-describedby={describedBy} data-figure={activity.id} data-figure-view={table ? "table" : "chart"}
      className="@container grid gap-3 rounded-xl border bg-card p-4">
      <p className="hidden text-sm font-semibold in-data-[exporting=true]:block">{content.title}</p>
      <p id={describedBy} className="sr-only">{facts}</p>
      {content.matrix
        ? <section className="grid gap-2">
          <MatrixBlockView block={content.matrix} />
          <div className="grid gap-0.5 text-xs text-muted-foreground">
            <p>Source: {[...content.sources].sort((a, b) => shown(a) - shown(b)).map((n) => `[${shown(n)}]`).join(" ")} {[...new Set(Object.values(content.documents))].join(", ")}</p>
            {content.matrix.caveats.map((caveat) => <p key={caveat}>{caveat}</p>)}
          </div>
        </section>
        : <div className={cn("grid gap-4", views.length > 1 && "@min-[700px]:grid-cols-2 @min-[1100px]:grid-cols-[repeat(auto-fit,minmax(0,1fr))]")}>
          {views.map((view, at) => <ViewBody key={at} view={view} content={content} palette={palette} reduced={reduced} table={table} expanded={expanded} overview={views.length > 1} />)}
        </div>}
      {expanded && query && <details className="text-xs text-muted-foreground in-data-[exporting=true]:hidden">
        <summary className="cursor-pointer">Query</summary>
        <pre className="mt-1 overflow-x-auto rounded-md bg-muted/40 p-2 whitespace-pre-wrap">{query}</pre>
      </details>}
    </figure>
    <FrameControls label="Visual controls" reveal={!expanded} download={{ busy, run, csv: () => downloadCsv(grid()) }} onAdjust={expanded ? onFocus : undefined}
      own={<>
        {charts && <Button size="xs" variant="ghost" aria-pressed={table} onClick={() => setTable((shown) => !shown)}>
          {table ? <><BarChart3 /> Chart</> : <><Table2 /> Table</>}
        </Button>}
        <Button size="xs" variant="ghost" onClick={() => void copy()}><ClipboardCopy /> Copy</Button>
      </>}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand visual" title="Expand visual" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
