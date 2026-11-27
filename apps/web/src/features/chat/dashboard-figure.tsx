"use client";

import { ArrowDownRight, ArrowRight, ArrowUpRight, Maximize2, PanelRightOpen, X } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { useViewState } from "@/features/chat/chat-runtime";
import { CellAddress, DataControls, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { LineFigureView } from "@/features/chat/line-figure";
import { TableFigureView } from "@/features/chat/table-figure";
import { dashboardGrid, downloadCsv } from "@/lib/figure-grid";
import type { BarFigure, DashboardFigure, DashboardKpi, DashboardPanel, LineFigure, TableFigure } from "@/lib/figures";
import { cn } from "@/lib/utils";
import type { ControlState } from "@/lib/visualizations";

/** The cited documents for a dashboard, each followed by its source numbers. */
function sourceSummary(figure: DashboardFigure): string {
  const byDoc = new Map<string, number[]>();
  for (const n of figure.sources) {
    const name = figure.documents[String(n)] ?? "";
    byDoc.set(name, [...(byDoc.get(name) ?? []), n]);
  }
  return [...byDoc].map(([name, nums]) => `${nums.map((n) => `[${n}]`).join(" ")} ${name}`.trim()).join(" · ");
}

function DeltaIcon({ direction }: { direction?: "up" | "down" | "flat" | null }) {
  if (direction === "up") return <ArrowUpRight aria-hidden className="size-3.5" />;
  if (direction === "down") return <ArrowDownRight aria-hidden className="size-3.5" />;
  return <ArrowRight aria-hidden className="size-3.5" />;
}

function KpiCard({
  kpi,
  cells,
  active,
  onSelect,
}: {
  kpi: DashboardKpi;
  cells: boolean;
  active: boolean;
  onSelect?: () => void;
}) {
  const where = kpi.cell ? `${kpi.worksheet} ${kpi.cell}`.trim() : undefined;
  return (
    <button
      type="button"
      onClick={onSelect}
      title={where}
      data-kpi={kpi.label}
      data-cell={kpi.cell ?? undefined}
      aria-pressed={active}
      className={cn(
        "flex min-w-0 flex-col gap-1 rounded-lg border bg-background p-3 text-left transition-colors hover:border-primary/50 wrap-anywhere",
        active && "border-primary bg-primary/5 ring-1 ring-primary/30",
      )}
    >
      <span className="text-xs font-medium text-muted-foreground">{kpi.label}</span>
      <div className="flex items-baseline gap-1">
        <span className="text-2xl font-semibold tracking-tight text-foreground tabular-nums">{kpi.shown}</span>
        {kpi.unit && !kpi.shown.includes(kpi.unit) && <span className="text-sm font-medium text-muted-foreground">{kpi.unit}</span>}
        <CellAddress cell={kpi.cell ?? null} shown={cells} />
      </div>
      {kpi.context && <span className="text-[11px] text-muted-foreground">{kpi.context}</span>}
      {(kpi.prior_shown || kpi.delta_text) && (
        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground tabular-nums">
          {kpi.delta_text && (
            <span className="inline-flex items-center gap-0.5 rounded bg-muted px-1.5 py-0.5 font-medium text-foreground">
              <DeltaIcon direction={kpi.direction} />
              {kpi.delta_text}
            </span>
          )}
          {kpi.prior_shown && <span>{kpi.prior_label ? `${kpi.prior_label}: ` : "Prior: "}{kpi.prior_shown}</span>}
        </div>
      )}
    </button>
  );
}

function applyCrossFilter(panel: DashboardPanel, filter: string | null): BarFigure | LineFigure | TableFigure {
  if (!filter) return panel.figure;
  const wanted = filter.trim().toLowerCase();
  if (panel.figure.kind === "bar") {
    const match = panel.figure.categories.find((cat) => cat.label.toLowerCase().includes(wanted) || wanted.includes(cat.label.toLowerCase()));
    return match ? { ...panel.figure, highlight: match.label } : panel.figure;
  }
  if (panel.figure.kind === "line") {
    const match = panel.figure.lines.find((line) => line.name.toLowerCase().includes(wanted) || wanted.includes(line.name.toLowerCase()));
    return match ? { ...panel.figure, highlight: match.name } : panel.figure;
  }
  const kept = panel.figure.rows.filter((row) => row.text.some((val) => val && (val.toLowerCase().includes(wanted) || wanted.includes(val.toLowerCase()))));
  return kept.length ? { ...panel.figure, rows: kept } : panel.figure;
}

/** A composable server-bound dashboard with KPI strip, tabs, cross-filtering and bento panels. */
export function DashboardFigureView({
  id,
  figure,
  inCanvas = false,
  onFocus,
  onExpand,
  onOpenCanvas,
  renderBar,
}: {
  id: string;
  figure: DashboardFigure;
  inCanvas?: boolean;
  onFocus?: () => void;
  onExpand?: () => void;
  onOpenCanvas?: () => void;
  renderBar: (panelId: string, content: BarFigure, onPick: (label: string) => void) => React.ReactNode;
}) {
  const controls = useViewState();
  const [state, setState] = useState<ControlState>(() => controls.read(id));
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.headline || figure.title);
  const titleId = useId();
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);

  const rawTab = typeof state.tab === "number" ? state.tab : 0;
  const tabIndex = rawTab >= 0 && rawTab < figure.tabs.length ? rawTab : 0;
  const cells = state.cells === true;
  const crossFilter = typeof state.filter === "string" && state.filter ? state.filter : null;
  const activeTab = figure.tabs[tabIndex] ?? figure.tabs[0];

  function change(next: ControlState) {
    setState(next);
    void controls.write(id, next).catch(() => undefined);
  }
  function toggleFilter(label: string) {
    change({ ...state, filter: crossFilter === label ? null : label });
  }
  const grid = () => dashboardGrid(figure, cells, tabIndex);

  return (
    <div className="min-w-0">
      <figure ref={captured} aria-labelledby={titleId} data-figure={id} data-dashboard className="grid gap-4 rounded-xl border bg-card p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <figcaption className="grid min-w-0 flex-1 gap-0.5">
            <span id={titleId} className="text-base font-semibold leading-snug">{figure.headline || figure.title}</span>
            {(figure.headline || figure.subtitle) && (
              <span className="text-xs font-medium text-muted-foreground">
                {[figure.headline ? figure.title : null, figure.subtitle].filter(Boolean).join(" · ")}
              </span>
            )}
            <span className="text-xs text-muted-foreground">{sourceSummary(figure)}</span>
          </figcaption>
          {!inCanvas && onOpenCanvas && (
            <Button size="xs" variant="outline" onClick={onOpenCanvas} className="shrink-0">
              <PanelRightOpen /> Open Insight Canvas
            </Button>
          )}
        </div>

        {figure.kpis.length > 0 && (
          <div role="region" aria-label="Headline metrics" className={cn("grid gap-2.5", inCanvas ? "grid-cols-2 lg:grid-cols-4" : "grid-cols-2 sm:grid-cols-4")}>
            {figure.kpis.map((kpi) => (
              <KpiCard
                key={kpi.label}
                kpi={kpi}
                cells={cells}
                active={crossFilter === kpi.label}
                onSelect={() => toggleFilter(kpi.label)}
              />
            ))}
          </div>
        )}

        {(figure.tabs.length > 1 || crossFilter) && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2">
            {figure.tabs.length > 1 ? (
              <div role="tablist" aria-label="Dashboard sections" className="flex flex-wrap gap-1">
                {figure.tabs.map((tab, index) => (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={index === tabIndex}
                    onClick={() => change({ ...state, tab: index })}
                    className={cn(
                      "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                      index === tabIndex ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                    )}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            ) : <span />}
            {crossFilter && (
              <button
                type="button"
                data-cross-filter
                onClick={() => change({ ...state, filter: null })}
                className="inline-flex items-center gap-1 rounded-full border border-primary/40 bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-foreground hover:bg-primary/15"
              >
                Focused: {crossFilter} <X aria-hidden className="size-3" />
              </button>
            )}
          </div>
        )}

        {activeTab && (
          <div role="tabpanel" aria-label={activeTab.label} className={cn("grid gap-3", inCanvas ? "grid-cols-1 xl:grid-cols-2" : "grid-cols-1")}>
            {activeTab.panels.map((panel) => {
              const filtered = applyCrossFilter(panel, crossFilter);
              const panelId = `${id}:${panel.id}`;
              return (
                <div key={panel.id} data-panel={panel.id} className={cn("min-w-0", inCanvas && panel.span === "full" && "xl:col-span-2")}>
                  {filtered.kind === "bar" && renderBar(panelId, filtered, toggleFilter)}
                  {filtered.kind === "line" && <LineFigureView id={panelId} figure={filtered} embedded onElementSelect={toggleFilter} />}
                  {filtered.kind === "table" && <TableFigureView id={panelId} figure={filtered} embedded onElementSelect={toggleFilter} />}
                </div>
              );
            })}
          </div>
        )}

        {figure.notes.length > 0 && (
          <ul aria-label="Notes" className="grid gap-1 border-t pt-2.5 text-xs text-muted-foreground">
            {figure.notes.map((note) => (
              <li key={`${note.source}:${note.text}`}>{note.text} [{note.source}]</li>
            ))}
          </ul>
        )}

        {figure.caveats.length > 0 && (
          <ul className="grid gap-0.5 text-xs text-muted-foreground">
            {figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}
          </ul>
        )}
      </figure>

      <FrameControls
        label="Dashboard controls"
        download={{ busy, run, csv: () => downloadCsv(grid()) }}
        onAdjust={onFocus}
        own={<DataControls cells={cells} onCells={() => change({ ...state, cells: !cells })} grid={grid} />}
      >
        {!inCanvas && onOpenCanvas && (
          <Button size="icon-xs" variant="ghost" aria-label="Open in Insight Canvas" title="Open in Insight Canvas" onClick={onOpenCanvas}>
            <PanelRightOpen />
          </Button>
        )}
        {onExpand && (
          <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}>
            <Maximize2 />
          </Button>
        )}
      </FrameControls>
    </div>
  );
}
