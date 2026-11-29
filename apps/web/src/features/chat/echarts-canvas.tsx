"use client";

import * as echarts from "echarts/core";
import { BarChart, CustomChart, LineChart } from "echarts/charts";
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import type { ECBasicOption } from "echarts/types/dist/shared";
import { type KeyboardEvent, useEffect, useRef } from "react";

echarts.use([BarChart, CustomChart, LineChart, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent, SVGRenderer]);

export interface ChartElementClick {
  name: string;
  seriesName: string;
  dataIndex: number;
  seriesIndex: number;
}

/** A responsive, theme-aware Apache ECharts SVG surface with clean lifecycle disposal. */
export function EChartsCanvas({
  option,
  height,
  ariaLabel,
  activeIndex,
  onKeyDown,
  onBlur,
  onHoverIndex,
  onElementClick,
  onResize,
}: {
  option: ECBasicOption | null;
  height: number;
  ariaLabel: string;
  activeIndex?: number | null;
  onKeyDown?: (event: KeyboardEvent<HTMLDivElement>) => void;
  onBlur?: () => void;
  onHoverIndex?: (index: number | null) => void;
  onElementClick?: (event: ChartElementClick) => void;
  onResize?: (width: number) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const hoverRef = useRef(onHoverIndex);
  const clickRef = useRef(onElementClick);
  const resizeRef = useRef(onResize);
  useEffect(() => {
    hoverRef.current = onHoverIndex;
    clickRef.current = onElementClick;
    resizeRef.current = onResize;
  }, [onHoverIndex, onElementClick, onResize]);

  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const instance = echarts.init(node, undefined, { renderer: "svg" });
    chart.current = instance;
    const notifyWidth = () => {
      const width = Math.round(node.clientWidth);
      if (width > 0) resizeRef.current?.(width);
    };
    notifyWidth();
    const handleAxisPointer = (payload: unknown) => {
      const info = payload as { axesInfo?: { value?: unknown }[] };
      const value = info.axesInfo?.[0]?.value;
      if (typeof value === "number") hoverRef.current?.(value);
    };
    const handleOut = () => hoverRef.current?.(null);
    const handleClick = (params: unknown) => {
      const item = params as { name?: string; seriesName?: string; dataIndex?: number; seriesIndex?: number };
      if (typeof item.dataIndex === "number" && item.name) {
        clickRef.current?.({
          name: item.name,
          seriesName: item.seriesName ?? "",
          dataIndex: item.dataIndex,
          seriesIndex: item.seriesIndex ?? 0,
        });
      }
    };
    instance.on("updateAxisPointer", handleAxisPointer);
    instance.on("globalout", handleOut);
    instance.on("click", handleClick);
    const observer = new ResizeObserver(() => {
      if (!instance.isDisposed()) {
        instance.resize();
        notifyWidth();
      }
    });
    observer.observe(node);
    return () => {
      observer.disconnect();
      instance.off("updateAxisPointer", handleAxisPointer);
      instance.off("globalout", handleOut);
      instance.off("click", handleClick);
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance || instance.isDisposed() || !option) return;
    instance.setOption(option, { notMerge: true, lazyUpdate: false });
    instance.resize();
    instance.getDom().querySelector("svg")?.setAttribute("aria-hidden", "true");
  }, [option, height]);

  useEffect(() => {
    const instance = chart.current;
    if (!instance || instance.isDisposed()) return;
    if (activeIndex === undefined) return;
    if (activeIndex === null) {
      instance.dispatchAction({ type: "hideTip" });
      return;
    }
    instance.dispatchAction({ type: "showTip", seriesIndex: 0, dataIndex: activeIndex });
  }, [activeIndex]);

  return (
    <div
      ref={host}
      role="img"
      aria-label={ariaLabel}
      tabIndex={onKeyDown ? 0 : undefined}
      data-chart="echarts"
      onKeyDown={onKeyDown}
      onBlur={onBlur}
      style={{ height: `${height}px` }}
      className="w-full min-w-0 rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
    />
  );
}
