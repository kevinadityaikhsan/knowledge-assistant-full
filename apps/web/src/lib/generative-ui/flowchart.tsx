"use client";

import { useEffect, useId, useRef, useState } from "react";
import { z } from "zod";

export const flowchartProps = z.object({
  label: z.string().describe("What the flowchart decides, for screen readers"),
  nodes: z.array(z.object({ id: z.string(), kind: z.enum(["start", "step", "decision", "outcome"]), label: z.string() })),
  edges: z.array(z.object({ origin: z.string(), target: z.string(), label: z.string().optional() })),
});
type FlowchartProps = z.infer<typeof flowchartProps>;

// The drawing takes the app's colours from its CSS variables, so it follows light and dark mode without redrawing.
const STYLE = [
  ".node rect { fill: var(--card) !important; stroke: var(--border) !important; }",
  ".node.decision rect { stroke-width: 1.5px !important; }",
  ".node.outcome rect { stroke: var(--primary) !important; }",
  ".nodeLabel, .edgeLabel, .label { color: var(--foreground) !important; }",
  ".node.outcome .nodeLabel { color: var(--primary) !important; }",
  ".flowchart-link { stroke: var(--muted-foreground) !important; }",
  ".marker, marker path { fill: var(--muted-foreground) !important; stroke: var(--muted-foreground) !important; }",
  ".edgeLabel, .edgeLabel p, .labelBkg { background-color: var(--card) !important; }",
].join("\n");

/** A label as a Mermaid string, with the characters Mermaid reads as syntax written as its entity codes. */
function quoted(text: string): string {
  const codes: Record<string, string> = { '"': "#quot;", "<": "#lt;", ">": "#gt;", "`": "#96;", "#": "#35;" };
  return `"${text.replace(/\s+/g, " ").replace(/["<>`#]/g, (letter) => codes[letter])}"`;
}

/** The graph as Mermaid source: rounded boxes, a square one for a decision, each box named by its position as Mermaid reserves words such as end. */
function source(graph: Pick<FlowchartProps, "nodes" | "edges">): string {
  const ids = Object.fromEntries(graph.nodes.map((node, at) => [node.id, `n${at}`]));
  return [
    "flowchart TD",
    ...graph.nodes.map((node) => `  ${ids[node.id]}${node.kind === "decision" ? `[${quoted(node.label)}]` : `(${quoted(node.label)})`}:::${node.kind}`),
    ...graph.edges.map((edge) => `  ${ids[edge.origin]} -->${edge.label ? `|${quoted(edge.label)}|` : ""} ${ids[edge.target]}`),
  ].join("\n");
}

/** The SVG Mermaid draws for the graph with ELK's layered layout, in the given font. */
async function drawn(graph: Pick<FlowchartProps, "nodes" | "edges">, id: string, font: string): Promise<string> {
  const [{ default: mermaid }, { default: elk }] = await Promise.all([import("mermaid"), import("@mermaid-js/layout-elk")]);
  mermaid.registerLayoutLoaders(elk);
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    layout: "elk",
    theme: "base",
    themeVariables: { fontFamily: font, fontSize: "12px" },
    themeCSS: STYLE,
    flowchart: { wrappingWidth: 96, nodeSpacing: 10, rankSpacing: 30, padding: 8 },
  });
  // The ELK layout logs its data as JSON, which reaches the html element and React's circular links on it (mermaid-js/mermaid#7907).
  Object.assign(document.documentElement, { toJSON: () => "html" });
  return (await mermaid.render(id, source(graph))).svg;
}

/** A decision the visual agent describes as a graph, drawn by Mermaid and shrunk to fit a narrow column. */
export function Flowchart(props: FlowchartProps) {
  const holder = useRef<HTMLElement>(null);
  const id = `flow${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  const [svg, setSvg] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const graph = JSON.stringify({ nodes: props.nodes, edges: props.edges });
  useEffect(() => {
    let live = true;
    const font = getComputedStyle(holder.current!).fontFamily;
    drawn(JSON.parse(graph), id, font).then(
      (result) => live && setSvg(result),
      (error) => {
        console.error("The flowchart could not be drawn", error);
        if (live) setFailed(true);
      },
    );
    return () => { live = false; };
  }, [graph, id]);
  const names = Object.fromEntries(props.nodes.map((node) => [node.id, node.label]));
  return (
    <figure ref={holder} data-a2ui-std="" className="m-0 w-full min-w-0">
      {svg ? (
        <div data-flowchart="" aria-hidden="true" className="[&>svg]:mx-auto [&>svg]:block [&>svg]:h-auto" dangerouslySetInnerHTML={{ __html: svg }} />
      ) : failed ? null : (
        <div data-chart-pending="" className="h-40 rounded-lg bg-muted" />
      )}
      {/* A drawing Mermaid cannot make leaves its branches as a visible list. */}
      <figcaption className={failed ? "text-sm" : "sr-only"}>
        {props.label}
        <ol>
          {props.edges.map((edge, index) => <li key={index}>{names[edge.origin]}{edge.label ? `, ${edge.label}` : ""}: {names[edge.target]}</li>)}
        </ol>
      </figcaption>
    </figure>
  );
}
