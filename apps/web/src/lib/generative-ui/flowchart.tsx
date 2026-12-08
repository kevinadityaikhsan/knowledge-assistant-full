"use client";

import type { ElkExtendedEdge, ElkNode } from "elkjs/lib/elk-api";
import { useEffect, useId, useRef, useState } from "react";
import { z } from "zod";

export const flowchartProps = z.object({
  label: z.string().describe("What the flowchart decides, for screen readers"),
  nodes: z.array(z.object({ id: z.string(), kind: z.enum(["start", "step", "decision", "outcome"]), label: z.string() })),
  edges: z.array(z.object({ origin: z.string(), target: z.string(), label: z.string().optional() })),
});
type FlowchartProps = z.infer<typeof flowchartProps>;

// Boxes of one width, three of which fit side by side in a phone's column.
const BOX = 112;
const PAD = 8;
const SIZE = 12;
const LINE = 15;
const BRANCH = 10;

type Laid = { width: number; height: number; boxes: { id: string; kind: string; lines: string[]; x: number; y: number; h: number }[]; edges: { points: [number, number][]; label?: { text: string; x: number; y: number; w: number } }[] };

/** A label's lines no wider than the box's text, measured in the font the drawing uses. */
function wrapped(text: string, measure: (text: string) => number, width: number): string[] {
  const words = text.split(/\s+/).filter(Boolean).flatMap((word) => {
    // A word wider than the box, such as a web address, breaks where the box ends.
    const parts: string[] = [];
    let part = "";
    for (const letter of word) {
      if (part && measure(part + letter) > width) { parts.push(part); part = ""; }
      part += letter;
    }
    return part ? [...parts, part] : parts;
  });
  return words.reduce<string[]>((lines, word) => {
    const last = lines[lines.length - 1];
    if (last !== undefined && measure(`${last} ${word}`) <= width) lines[lines.length - 1] = `${last} ${word}`;
    else lines.push(word);
    return lines;
  }, []);
}

/** The graph laid out by ELK's layered algorithm, top to bottom with right-angled connectors. */
async function layOut(graph: FlowchartProps, font: string): Promise<Laid> {
  const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
  const context = document.createElement("canvas").getContext("2d")!;
  const measure = (size: number) => (text: string) => { context.font = `${size}px ${font}`; return context.measureText(text).width; };
  const boxes = graph.nodes.map((node) => { const lines = wrapped(node.label, measure(SIZE), BOX - 2 * PAD); return { ...node, lines, h: lines.length * LINE + 2 * PAD }; });
  const input: ElkNode = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered", "elk.direction": "DOWN", "elk.edgeRouting": "ORTHOGONAL", "elk.spacing.nodeNode": "10",
      "elk.layered.spacing.nodeNodeBetweenLayers": "30", "elk.spacing.edgeEdge": "6", "elk.layered.spacing.edgeEdgeBetweenLayers": "6",
      "elk.layered.spacing.edgeNodeBetweenLayers": "8", "elk.edgeLabels.placement": "CENTER", "elk.padding": "[top=4,left=4,bottom=4,right=4]",
    },
    children: boxes.map((box) => ({ id: box.id, width: BOX, height: box.h })),
    edges: graph.edges.map((edge, at) => ({
      id: `e${at}`, sources: [edge.origin], targets: [edge.target],
      labels: edge.label ? [{ id: `l${at}`, text: edge.label, width: measure(BRANCH)(edge.label) + 8, height: BRANCH + 4 }] : [],
    })),
  };
  const laid: ElkNode = await new ELK().layout(input);
  const at = Object.fromEntries((laid.children ?? []).map((child) => [child.id, child]));
  return {
    width: laid.width ?? 0,
    height: laid.height ?? 0,
    boxes: boxes.map((box) => ({ id: box.id, kind: box.kind, lines: box.lines, h: box.h, x: at[box.id].x ?? 0, y: at[box.id].y ?? 0 })),
    edges: ((laid.edges ?? []) as ElkExtendedEdge[]).map((edge) => {
      const section = edge.sections![0];
      const label = edge.labels?.[0];
      return {
        points: [section.startPoint, ...(section.bendPoints ?? []), section.endPoint].map((point) => [point.x, point.y] as [number, number]),
        label: label?.text ? { text: label.text, x: (label.x ?? 0) + (label.width ?? 0) / 2, y: (label.y ?? 0) + (label.height ?? 0) / 2, w: label.width ?? 0 } : undefined,
      };
    }),
  };
}

/** A decision the visual agent describes as a graph, laid out here so its branches never share a line. */
export function Flowchart(props: FlowchartProps) {
  const holder = useRef<HTMLElement>(null);
  const marker = useId().replace(/:/g, "");
  const [laid, setLaid] = useState<Laid | null>(null);
  const graph = JSON.stringify({ nodes: props.nodes, edges: props.edges });
  useEffect(() => {
    let live = true;
    const font = getComputedStyle(holder.current!).fontFamily;
    layOut(JSON.parse(graph), font).then((result) => live && setLaid(result));
    return () => { live = false; };
  }, [graph]);
  const names = Object.fromEntries(props.nodes.map((node) => [node.id, node.label]));
  return (
    <figure ref={holder} data-a2ui-std="" className="m-0 w-full min-w-0">
      {laid ? (
        <svg data-flowchart="" aria-hidden="true" viewBox={`0 0 ${laid.width} ${laid.height}`} style={{ width: `min(100%, ${laid.width}px)`, height: "auto", display: "block" }}>
          <defs>
            <marker id={marker} viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M0 0L10 5L0 10z" fill="var(--a2ui-color-text-tertiary)" />
            </marker>
          </defs>
          {laid.edges.map((edge, index) => (
            <path key={`e${index}`} d={`M${edge.points.map(([x, y]) => `${x} ${y}`).join(" L")}`} fill="none" stroke="var(--a2ui-color-text-tertiary)" strokeWidth={1.25} markerEnd={`url(#${marker})`} />
          ))}
          {laid.boxes.map((box) => {
            const outcome = box.kind === "outcome";
            return (
              <g key={box.id}>
                <rect x={box.x} y={box.y} width={BOX} height={box.h} rx={box.kind === "decision" ? 2 : 8} fill="var(--a2ui-color-surface)" stroke={outcome ? "var(--a2ui-color-text-info)" : "var(--a2ui-color-border-default)"} strokeWidth={box.kind === "decision" ? 1.5 : 1} />
                {box.lines.map((line, at) => (
                  <text key={at} x={box.x + BOX / 2} y={box.y + PAD + SIZE - 1 + at * LINE} fontSize={SIZE} textAnchor="middle" fill={outcome ? "var(--a2ui-color-text-info)" : "var(--a2ui-color-text-default)"}>{line}</text>
                ))}
              </g>
            );
          })}
          {laid.edges.map((edge, index) => edge.label ? (
            <g key={`l${index}`}>
              <rect x={edge.label.x - edge.label.w / 2} y={edge.label.y - (BRANCH + 4) / 2} width={edge.label.w} height={BRANCH + 4} rx={3} fill="var(--a2ui-color-surface)" />
              <text x={edge.label.x} y={edge.label.y + BRANCH / 2 - 1.5} fontSize={BRANCH} textAnchor="middle" fill="var(--a2ui-color-text-secondary)">{edge.label.text}</text>
            </g>
          ) : null)}
        </svg>
      ) : (
        <div data-chart-pending="" className="h-40 rounded-lg bg-muted" />
      )}
      <figcaption className="sr-only">
        {props.label}
        <ol>
          {props.edges.map((edge, index) => <li key={index}>{names[edge.origin]}{edge.label ? `, ${edge.label}` : ""}: {names[edge.target]}</li>)}
        </ol>
      </figcaption>
    </figure>
  );
}
