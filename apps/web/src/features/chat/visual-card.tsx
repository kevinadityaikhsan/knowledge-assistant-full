"use client";

import type { ActivityMessage } from "@ag-ui/core";
import { type KeyboardEvent, useEffect, useId, useMemo, useState } from "react";

import { useViewState } from "@/features/chat/chat-runtime";
import { EChartsCanvas } from "@/features/chat/echarts-canvas";
import { FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { MatrixBlockView } from "@/features/chat/matrix-figure";
import { buildChartOption } from "@/lib/chart-options";
import { type ChartPalette, useChartPalette, useReducedMotion } from "@/lib/echarts-theme";
import { chartGrid, downloadCsv, tableSpecGrid, visualGrid } from "@/lib/figure-grid";
import { type ChartSpec, isChartForm, type StatSpec, type SubViewSpec, type VisualContent } from "@/lib/figures";
import { cn } from "@/lib/utils";

const INITIAL_ROWS = 12;

function DataTable({ header, rows, numeric, cells, showCells, caption }: {
  header: string[]; rows: string[][]; numeric: boolean[]; cells?: (string | null)[][]; showCells: boolean; caption: string;
}) {
  const [all, setAll] = useState(false);
  const shown = all || rows.length <= INITIAL_ROWS ? rows : rows.slice(0, INITIAL_ROWS);
  return (
    <div className="grid gap-1.5 overflow-x-auto">
      <table className="w-full border-collapse text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead><tr className="border-b text-xs text-muted-foreground">
          {header.map((col, i) => <th key={`${col}-${i}`} scope="col" className={cn("py-1.5 pr-3 font-medium last:pr-0", numeric[i] && "text-right")}>{col}</th>)}
        </tr></thead>
        <tbody>{shown.map((row, r) => (
          <tr key={r} className="border-b last:border-0">
            {row.map((val, c) => (
              <td key={c} className={cn("py-1.5 pr-3 last:pr-0", numeric[c] && "text-right tabular-nums")}>
                <span>{val}</span>
                {showCells && cells?.[r]?.[c] && <span data-address className="ml-1.5 text-xs text-muted-foreground">{cells[r][c]}</span>}
              </td>
            ))}
          </tr>
        ))}</tbody>
      </table>
      {!all && rows.length > INITIAL_ROWS && (
        <button type="button" onClick={() => setAll(true)} className="w-fit text-xs font-medium text-primary hover:underline">Show all {rows.length} rows</button>
      )}
    </div>
  );
}

function StatTile({ spec, showCells }: { spec: StatSpec; showCells: boolean }) {
  const { stat } = spec;
  return (
    <div data-stat-tile className="flex flex-col gap-0.5 rounded-lg border bg-muted/20 px-3 py-2.5">
      <span className="text-xs text-muted-foreground">{stat.label}</span>
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-lg font-semibold tracking-tight tabular-nums">{stat.shown}</span>
        {stat.change && <span className="text-xs text-muted-foreground tabular-nums">{stat.change}{stat.change_period ? ` vs ${stat.change_period}` : ""}</span>}
        {showCells && stat.cell && <span data-address className="text-xs text-muted-foreground">{stat.cell}</span>}
      </div>
    </div>
  );
}

function ChartView({ spec, palette, reduced, view, showCells, factsId }: {
  spec: ChartSpec; palette: ChartPalette | null; reduced: boolean; view: "chart" | "table"; showCells: boolean; factsId: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const option = useMemo(() => (palette && view === "chart" && spec.form !== "small_multiples" ? buildChartOption(spec, palette, reduced) : null), [palette, view, spec, reduced]);
  const multi = useMemo(() => (palette && view === "chart" && spec.form === "small_multiples" ? spec.series.map((_, i) => buildChartOption(spec, palette, reduced, i)) : []), [palette, view, spec, reduced]);
  if (view === "table") {
    const g = chartGrid(spec, false);
    return <DataTable header={g.header} rows={g.rows} numeric={g.numeric} cells={spec.items.map((_, i) => [null, ...spec.series.map((s) => s.cells[i] ?? null)])} showCells={showCells} caption={spec.title} />;
  }
  const count = spec.form === "stacked_bar" ? spec.series.length : spec.items.length;
  function onKey(e: KeyboardEvent<HTMLDivElement>) {
    if (!count) return;
    if (e.key === "ArrowDown" || e.key === "ArrowRight") { e.preventDefault(); setActive((c) => (c === null ? 0 : (c + 1) % count)); }
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") { e.preventDefault(); setActive((c) => (c === null ? count - 1 : (c - 1 + count) % count)); }
    else if (e.key === "Home") { e.preventDefault(); setActive(0); }
    else if (e.key === "End") { e.preventDefault(); setActive(count - 1); }
    else if (e.key === "Escape") setActive(null);
  }
  const legend = spec.form === "stacked_bar"
    ? spec.items.map((it, i) => ({ name: it.label, color: palette?.series[i % (palette?.series.length || 1)], dashed: false, opacity: 1 }))
    : spec.series.map((s, i) => ({
        name: s.name,
        color: s.reference ? palette?.mutedForeground : spec.palette_mode === "sequential" ? palette?.series[0] : palette?.series[s.color_slot % (palette?.series.length || 1)] ?? palette?.series[i % (palette?.series.length || 1)],
        dashed: !!s.reference,
        opacity: spec.palette_mode === "sequential" && spec.series.length > 1 ? +(0.38 + (0.62 * i) / (spec.series.length - 1)).toFixed(2) : 1,
      }));
  const readout = active !== null && spec.items[active] ? `${spec.items[active].label}: ${spec.series.map((s) => `${s.name} ${s.shown[active]}`).join(", ")}` : "";
  return (
    <div className="grid min-w-0 gap-1.5">
      {spec.show_legend && palette && (
        <ul aria-label="Series" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {legend.map((it) => (
            <li key={it.name} className="inline-flex items-center gap-1.5">
              <span aria-hidden className={cn("inline-block shrink-0", it.dashed ? "h-0 w-3 border-t-2 border-dashed" : "size-2.5 rounded-xs")} style={it.dashed ? { borderColor: it.color } : { backgroundColor: it.color, opacity: it.opacity }} />
              <span>{it.name}</span>
            </li>
          ))}
        </ul>
      )}
      {spec.form === "small_multiples" ? (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {spec.series.map((s, i) => (
            <div key={s.name} className="grid gap-0.5">
              <span className="text-xs font-medium text-foreground">{s.name}</span>
              <EChartsCanvas option={multi[i] ?? null} height={116} ariaLabel={`${spec.title}: ${s.name}`} ariaDescribedBy={factsId} />
            </div>
          ))}
        </div>
      ) : (
        <EChartsCanvas option={option} height={spec.height} ariaLabel={spec.title} ariaDescribedBy={factsId} activeIndex={active} onKeyDown={onKey} onBlur={() => setActive(null)} />
      )}
      <p aria-live="polite" className="sr-only">{readout}</p>
    </div>
  );
}

function SubView({ spec, palette, reduced, view, showCells, factsId }: {
  spec: SubViewSpec; palette: ChartPalette | null; reduced: boolean; view: "chart" | "table"; showCells: boolean; factsId: string;
}) {
  if (spec.form === "stat") return <StatTile spec={spec} showCells={showCells} />;
  if (spec.form === "table") {
    const g = tableSpecGrid(spec, false);
    return <DataTable header={g.header} rows={g.rows} numeric={g.numeric} cells={spec.rows.map((r) => r.cells)} showCells={showCells} caption={spec.title} />;
  }
  return <ChartView spec={spec} palette={palette} reduced={reduced} view={view} showCells={showCells} factsId={factsId} />;
}

function hasAnyCells(content: VisualContent): boolean {
  const check = (v: SubViewSpec): boolean =>
    v.form === "stat" ? !!v.stat.cell : v.form === "table" ? v.rows.some((r) => r.cells.some(Boolean)) : v.series.some((s) => s.cells.some(Boolean));
  return content.form !== "matrix" && (content.form === "overview" ? content.views.some(check) : check(content));
}

/** Compact inline visual card showing only the chart and its single caption line. */
export function VisualCard({ activity, expanded = false, onFocus, onExpand }: {
  activity: ActivityMessage; expanded?: boolean; onFocus?: () => void; onExpand?: () => void;
}) {
  const content = activity.content as VisualContent;
  const controls = useViewState();
  const factsId = useId();
  const reduced = useReducedMotion();
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(content.title || "Visual");
  const palette = useChartPalette(captured);
  const [view, setView] = useState<"chart" | "table">(() => (controls.read(activity.id).view === "table" ? "table" : "chart"));
  const [showCells, setShowCells] = useState(false);

  useEffect(() => controls.watch(activity.id, () => { setView(controls.read(activity.id).view === "table" ? "table" : "chart"); }), [activity.id, controls]);
  if (content.status !== "ready" || !content.form) return <p role="status" className="rounded-lg border px-3 py-2 text-sm text-muted-foreground">This visual is unavailable.</p>;

  const hasChart = isChartForm(content.form) || (content.form === "overview" && content.views.some((v) => isChartForm(v.form)));
  const getGrid = () => visualGrid(content, expanded && showCells);
  const toggleView = () => {
    const next = view === "chart" ? "table" : "chart";
    setView(next);
    void controls.write(activity.id, { ...controls.read(activity.id), view: next }).catch(() => undefined);
  };

  return (
    <div className="group @container min-w-0">
      <figure ref={captured} aria-label={content.title} aria-describedby={factsId} data-figure={activity.id} data-figure-view={hasChart ? view : "table"}
        className="grid min-w-0 gap-2 rounded-xl border bg-card p-3.5 [&[data-exporting=true]_[data-export-title]]:block">
        <p data-export-title className={cn("text-sm font-semibold leading-snug text-foreground", !expanded && "hidden")}>{content.title}</p>
        {content.form === "matrix" ? <MatrixBlockView block={content.matrix} />
          : content.form === "overview" ? (
            <div className="grid min-w-0 gap-2.5">
              {content.views.some((v) => v.form === "stat") && (
                <div className="grid min-w-0 grid-cols-2 gap-2 sm:grid-cols-3">
                  {content.views.filter((v): v is StatSpec => v.form === "stat").map((v, i) => <StatTile key={i} spec={v} showCells={expanded && showCells} />)}
                </div>
              )}
              <div className={cn("grid min-w-0 grid-cols-1 gap-2.5", content.views.filter((v) => v.form !== "stat").length > 1 && "@[660px]:grid-cols-2")}>
                {content.views.filter((v) => v.form !== "stat").map((v, i) => (
                  <section key={i} className="grid min-w-0 gap-1.5 rounded-lg border bg-background/50 p-2.5">
                    {(v.view_title || v.title) && <h3 className="text-xs font-semibold text-foreground">{v.view_title || v.title}</h3>}
                    <SubView spec={v} palette={palette} reduced={reduced} view={view} showCells={expanded && showCells} factsId={factsId} />
                  </section>
                ))}
              </div>
            </div>
          ) : <SubView spec={content} palette={palette} reduced={reduced} view={view} showCells={expanded && showCells} factsId={factsId} />}
        <figcaption className="text-xs text-muted-foreground">{content.caption}</figcaption>
        <p id={factsId} className="sr-only">{(content.facts ?? []).join(". ")}</p>
      </figure>
      {expanded && content.state?.sql && (
        <details className="mt-2 rounded-lg border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
          <summary className="cursor-pointer font-medium text-foreground">Query</summary>
          <pre className="mt-1.5 overflow-x-auto whitespace-pre-wrap font-mono text-[11px]">{content.state.sql}</pre>
        </details>
      )}
      <FrameControls label="Visual controls" revealOnHover={!expanded} view={view} onToggleView={hasChart ? toggleView : undefined}
        grid={getGrid} cells={showCells} onCells={expanded && hasAnyCells(content) ? () => setShowCells((s) => !s) : undefined}
        download={{ busy, run, csv: () => downloadCsv(getGrid()) }} onAdjust={expanded ? onFocus : undefined} onExpand={onExpand} />
    </div>
  );
}
