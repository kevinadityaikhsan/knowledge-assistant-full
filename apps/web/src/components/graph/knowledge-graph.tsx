"use client";

import "@react-sigma/core/lib/style.css";

import { SigmaContainer, useCamera, useLoadGraph, useRegisterEvents, useSetSettings, useSigma } from "@react-sigma/core";
import { createNodeImageProgram } from "@sigma/node-image";
import Graph from "graphology";
import { Maximize, Minus, Plus } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { NodeCircleProgram, type NodeLabelDrawingFunction, createNodeCompoundProgram } from "sigma/rendering";

import { type GraphPalette, familyOf } from "@/components/graph/colors";
import type { NodeIcons } from "@/components/graph/icons";
import { type Caption, type Point, hubMap, lanes, pathColumns, spiral } from "@/components/graph/layouts";
import { relation } from "@/components/graph/relations";
import { Button } from "@/components/ui/button";
import type { FactPath, GraphData } from "@/lib/types";
import { cn } from "@/lib/utils";

export type GraphMode = "overview" | "focus" | "path";

/** What the hover card shows about a document hub. */
export interface HubInfo {
  filename: string;
  summary: string | null;
  facts: number;
}

interface GraphProps {
  data: GraphData;
  palette: GraphPalette;
  icons: NodeIcons | null;
  mode: GraphMode;
  /** The entity the lanes are centred on. */
  focus: string | null;
  /** A neighbour picked in the lanes, whose facts with the focus the panel shows. */
  selected: string | null;
  paths: FactPath[];
  hubs: Record<string, HubInfo>;
  /** Compact spacing, with below-node labels in focus and path views. */
  compact: boolean;
  onOpen: (entityId: string) => void;
  onSelect: (entityId: string | null) => void;
  onDocument: (documentId: string) => void;
}

interface Scene {
  graph: Graph;
  captions: Caption[];
  /** Nodes in reading order for the keyboard: column by column, top to bottom. */
  order: string[];
}

const HUB = "doc:";
// Icons are only legible on nodes at least this big.
const ICON_SIZE = 7;
// Long names are cut on the canvas; the hover card and the panel show them whole.
const LABEL_CHARS = { overview: 30, focus: 26, path: 34 } as const;
const COMPACT_CHARS = 16;
// A small graph has room to name every entity; a big one names the larger ones first.
const SMALL_GRAPH = 60;

type LabelSide = "left" | "right" | "below";

function shorten(name: string, chars: number): string {
  return name.length > chars ? `${name.slice(0, chars - 1).trimEnd()}…` : name;
}

/** A ring in the theme's ink marks the hovered or picked entity, in place of sigma's white hover
 * box; LabelLayer draws its label. */
function hoverDrawer(color: string): NodeLabelDrawingFunction {
  return (context, data) => {
    context.beginPath();
    context.arc(data.x, data.y, data.size + 3, 0, Math.PI * 2);
    context.strokeStyle = color;
    context.lineWidth = 2;
    context.stroke();
  };
}

/** A circle with a white pictogram, built once per sigma instance so their textures stay shared. */
function pictogramProgram() {
  return createNodeCompoundProgram([
    NodeCircleProgram,
    createNodeImageProgram({
      padding: 0.3,
      size: { mode: "force", value: 96 },
      drawingMode: "color",
      colorAttribute: "pictoColor",
      keepWithinCircle: true,
    }),
  ]);
}

function nodeSize(mode: GraphMode, degree: number, central: boolean): number {
  if (mode === "path") return 10;
  if (mode === "focus") return central ? 15 : 8 + Math.sqrt(degree);
  return 3 + Math.sqrt(degree) * 2.2;
}

function buildScene(
  { data, palette, icons, mode, focus, paths, hubs, compact }: Omit<GraphProps, "selected" | "onOpen" | "onSelect" | "onDocument">,
): Scene {
  const graph = new Graph();
  const filenames = new Map(data.documents.map((doc) => [doc.id, doc.filename]));
  data.nodes.forEach((node, index) => {
    const shared = node.document_ids.length > 1;
    const size = nodeSize(mode, node.degree, node.id === focus) + (mode === "overview" && shared ? 2 : 0);
    graph.addNode(node.id, {
      label: shorten(node.name, compact && mode !== "overview" ? COMPACT_CHARS : LABEL_CHARS[mode]),
      name: node.name,
      entityType: node.type,
      // Path results carry no fact counts.
      degree: mode === "path" ? null : node.degree,
      documents: node.document_ids.map((id) => filenames.get(id)).filter(Boolean),
      size,
      color: palette[familyOf(node.type).id],
      type: "pictogram",
      image: icons && size >= ICON_SIZE ? (icons[node.type] ?? icons.concept) : undefined,
      pictoColor: "#ffffff",
      forceLabel: mode !== "overview",
      ...spiral(index),
    });
  });
  for (const edge of data.edges) {
    if (graph.hasNode(edge.source) && graph.hasNode(edge.target) && !graph.hasEdge(edge.source, edge.target)) {
      graph.addEdge(edge.source, edge.target, {
        size: 1 + Math.log1p(edge.facts),
        weight: 2,
        label: edge.predicates.map((predicate) => relation(predicate).edge).join(", "),
      });
    }
  }
  let captions: Caption[] = [];
  let positions: Map<string, Point> | null = null;
  if (mode === "focus" && focus && graph.hasNode(focus)) {
    ({ positions, headers: captions } = lanes(data.nodes, data.edges, focus));
  } else if (mode === "path") {
    ({ positions, captions } = pathColumns(paths));
    // Entities hidden by the legend take their relation names with them.
    captions = captions.filter((caption) => !caption.ends || caption.ends.every((id) => graph.hasNode(id)));
  } else {
    // Documents join the overview as hubs tied to the entities they mention.
    for (const doc of data.documents) {
      const info = hubs[doc.id];
      graph.addNode(HUB + doc.id, {
        label: shorten(doc.filename.replace(/\.[a-z0-9]+$/i, ""), LABEL_CHARS.overview),
        name: doc.filename,
        hub: true,
        documentId: doc.id,
        summary: info?.summary ?? null,
        facts: info?.facts ?? null,
        size: 16,
        color: palette.hub,
        type: "pictogram",
        image: icons?.hub,
        pictoColor: palette.hubIcon,
        forceLabel: true,
        ...spiral(graph.order),
      });
    }
    data.nodes.forEach((node) =>
      node.document_ids.forEach((id) => {
        if (graph.hasNode(HUB + id)) graph.addEdge(HUB + id, node.id, { size: 0.6, weight: 1, color: palette.hubEdge, hubEdge: true });
      }),
    );
    hubMap(graph);
  }
  positions?.forEach((point, id) => graph.hasNode(id) && graph.mergeNodeAttributes(id, point));
  if (mode !== "overview") {
    graph.forEachNode((node, attributes) => {
      const side = compact || attributes.x === 0 ? "below" : attributes.x < 0 ? "left" : "right";
      graph.setNodeAttribute(node, "labelSide", mode === "path" && !compact ? "right" : side);
    });
  }
  const order = graph
    .nodes()
    .sort((a, b) => graph.getNodeAttribute(a, "x") - graph.getNodeAttribute(b, "x") || graph.getNodeAttribute(b, "y") - graph.getNodeAttribute(a, "y"));
  return { graph, captions, order };
}

interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

interface Disc {
  node: string;
  x: number;
  y: number;
  r: number;
}

const LABEL_GAP = 4;
const HALO = 4;
const LABEL_MARGIN = 4;
// A label cut shorter than this says too little to show.
const MIN_LABEL = 60;

function overlaps(a: Box, b: Box): boolean {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

/** Whether a label's box covers part of a node's disc. */
function covers(box: Box, disc: Disc): boolean {
  const dx = disc.x - Math.max(box.left, Math.min(disc.x, box.right));
  const dy = disc.y - Math.max(box.top, Math.min(disc.y, box.bottom));
  return dx * dx + dy * dy < disc.r * disc.r;
}

/** How wide a label beside its node may be before it reaches another node on that side. */
function room(node: string, side: LabelSide, x: number, y: number, box: Box, discs: Disc[]): number {
  if (side === "below") return Infinity;
  const half = (box.bottom - box.top) / 2;
  let limit = Infinity;
  for (const disc of discs) {
    if (disc.node === node || Math.abs(disc.y - y) >= disc.r + half) continue;
    if (side === "right" && disc.x > x) limit = Math.min(limit, disc.x - disc.r - LABEL_GAP - box.left);
    if (side === "left" && disc.x < x) limit = Math.min(limit, box.right - disc.x - disc.r - LABEL_GAP);
  }
  return limit;
}

/** The label cut with an ellipsis to fit `width`, or null when too little of it would be left. */
function fit(context: CanvasRenderingContext2D, label: string, width: number): string | null {
  if (width < MIN_LABEL) return null;
  for (let end = label.length - 1; end > 0; end--) {
    const text = `${label.slice(0, end).trimEnd()}…`;
    if (context.measureText(text).width <= width) return text;
  }
  return null;
}

/** Where a label goes beside its node, by the side `labelSide` names. */
function labelBox(side: LabelSide, x: number, y: number, size: number, width: number, height: number): Box {
  if (side === "left") return { left: x - size - LABEL_GAP - width, top: y - height / 2, right: x - size - LABEL_GAP, bottom: y + height / 2 };
  if (side === "below") return { left: x - width / 2, top: y + size + 2, right: x + width / 2, bottom: y + size + 2 + height };
  return { left: x + size + LABEL_GAP, top: y - height / 2, right: x + size + LABEL_GAP + width, bottom: y + height / 2 };
}

/** Draw priority labels on an overlay canvas, omitting overlaps and clipping near nodes.
 * Background halos keep text readable over graph elements. */
function LabelLayer({ palette, font, avoidNodes }: { palette: GraphPalette; font: string; avoidNodes: boolean }) {
  const sigma = useSigma();
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const widths = new Map<string, number>();
    const draw = () => {
      const element = canvas.current;
      if (!element) return;
      const { width, height } = sigma.getDimensions();
      const ratio = window.devicePixelRatio || 1;
      if (element.width !== Math.round(width * ratio) || element.height !== Math.round(height * ratio)) {
        element.width = Math.round(width * ratio);
        element.height = Math.round(height * ratio);
      }
      const context = element.getContext("2d");
      if (!context) return;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      const settings = sigma.getSettings();
      const fontSize = settings.labelSize;
      context.font = `500 ${fontSize}px ${font}`;
      const candidates: { node: string; label: string; side: LabelSide; x: number; y: number; size: number; forced: boolean; rank: number }[] = [];
      const discs: Disc[] = [];
      sigma.getGraph().forEachNode((node) => {
        const data = sigma.getNodeDisplayData(node);
        if (!data || data.hidden) return;
        const size = sigma.scaleSize(data.size);
        const { x, y } = sigma.framedGraphToViewport(data);
        // Dimmed entities, whose labels are blank, don't stop the overview's lit labels.
        if (avoidNodes || data.label) discs.push({ node, x, y, r: size });
        if (!data.label || (!data.forceLabel && size < settings.labelRenderedSizeThreshold)) return;
        if (x < -100 || x > width + 100 || y < -20 || y > height + 20) return;
        const side = (data as { labelSide?: LabelSide }).labelSide ?? "right";
        const forced = Boolean(data.forceLabel);
        candidates.push({ node, label: data.label, side, x, y, size, forced, rank: (forced ? 1000 : 0) + (data.highlighted ? 500 : 0) + size });
      });
      candidates.sort((a, b) => b.rank - a.rank);
      const placed: Box[] = [];
      context.lineJoin = "round";
      context.lineWidth = HALO;
      context.strokeStyle = palette.halo;
      context.fillStyle = palette.label;
      context.textBaseline = "middle";
      /** The label, cut to fit if need be, on one side of its node; null where it can't go. */
      const spot = ({ node, x, y, size, forced, label }: (typeof candidates)[number], side: LabelSide) => {
        let textWidth = widths.get(label) ?? context.measureText(label).width;
        widths.set(label, textWidth);
        let box = labelBox(side, x, y, size, textWidth, fontSize + 2);
        let space = side === "left" ? box.right - LABEL_MARGIN
          : side === "right" ? width - LABEL_MARGIN - box.left
            : 2 * Math.min(x - LABEL_MARGIN, width - LABEL_MARGIN - x);
        if (avoidNodes) space = Math.min(space, room(node, side, x, y, box, discs));
        if (space < textWidth) {
          const cut = fit(context, label, space);
          if (!cut) return null;
          label = cut;
          textWidth = context.measureText(cut).width;
          box = labelBox(side, x, y, size, textWidth, fontSize + 2);
        }
        if (box.top < LABEL_MARGIN || box.bottom > height - LABEL_MARGIN) return null;
        if (placed.some((other) => overlaps(other, box))) return null;
        // On the overview a label lying over another entity would read as that entity's name.
        if (!avoidNodes && !forced && discs.some((disc) => disc.node !== node && covers(box, disc))) return null;
        return { label, box };
      };
      for (const candidate of candidates) {
        const { x, size, side: preferred } = candidate;
        const textWidth = widths.get(candidate.label) ?? context.measureText(candidate.label).width;
        const first = !avoidNodes && preferred === "right" && x + size + LABEL_GAP + textWidth > width - LABEL_MARGIN ? "left" : preferred;
        // The overview tries the other side, then below, before leaving a label out.
        const others: LabelSide[] = avoidNodes || first === "below" ? [] : [first === "left" ? "right" : "left", "below"];
        let found = spot(candidate, first);
        for (const side of others) found ??= spot(candidate, side);
        if (!found) continue;
        placed.push(found.box);
        context.strokeText(found.label, found.box.left, (found.box.top + found.box.bottom) / 2);
        context.fillText(found.label, found.box.left, (found.box.top + found.box.bottom) / 2);
      }
    };
    draw();
    sigma.on("afterRender", draw);
    return () => {
      sigma.off("afterRender", draw);
    };
  }, [sigma, palette, font, avoidNodes]);

  return <canvas ref={canvas} aria-hidden className="pointer-events-none absolute inset-0 size-full" />;
}

function LoadGraph({ scene }: { scene: Scene }) {
  const loadGraph = useLoadGraph();
  useEffect(() => loadGraph(scene.graph), [scene, loadGraph]);
  return null;
}

/** Settings that follow the view, applied to the running sigma instance. The container's own
 * settings stay fixed: changing them starts a new instance and WebGL context. */
function ViewSettings({ mode, palette, small, compact }: Pick<GraphProps, "mode" | "palette" | "compact"> & { small: boolean }) {
  const setSettings = useSetSettings();
  useEffect(() => setSettings(viewSettings(mode, palette, small, compact)), [setSettings, mode, palette, small, compact]);
  return null;
}

function viewSettings(mode: GraphMode, palette: GraphPalette, small: boolean, compact: boolean) {
  return {
    labelRenderedSizeThreshold: mode !== "overview" ? 0 : small ? 3 : 5,
    defaultDrawNodeHover: hoverDrawer(palette.label),
    enableEdgeEvents: mode === "focus",
    // The lanes' labels point outwards, so they need room at the sides.
    stagePadding: compact ? 28 : mode === "overview" ? 60 : 150,
    defaultEdgeColor: palette.edge,
  };
}

/** Clicks, hover and highlighting: the active entity and its neighbours stay in colour. */
function Interaction({ scene, mode, focus, selected, cursor, palette, onOpen, onSelect, onDocument, onHover }: Pick<GraphProps, "mode" | "focus" | "selected" | "palette" | "onOpen" | "onSelect" | "onDocument"> & {
  scene: Scene;
  cursor: string | null;
  onHover: (node: string | null) => void;
}) {
  const sigma = useSigma();
  const registerEvents = useRegisterEvents();
  const setSettings = useSetSettings();
  const [hovered, setHovered] = useState<string | null>(null);

  useEffect(() => {
    const graph = sigma.getGraph();
    registerEvents({
      clickNode: ({ node }) => {
        const attributes = graph.getNodeAttributes(node);
        if (attributes.hub) onDocument(attributes.documentId);
        else if (mode === "focus") onSelect(node === focus || node === selected ? null : node);
        else onOpen(node);
      },
      doubleClickNode: (event) => {
        event.preventSigmaDefault();
        if (!graph.getNodeAttribute(event.node, "hub")) onOpen(event.node);
      },
      clickEdge: ({ edge }) => {
        if (mode !== "focus" || !focus) return;
        const ends = graph.extremities(edge);
        if (ends.includes(focus)) onSelect(ends.find((end) => end !== focus) ?? null);
      },
      clickStage: () => mode === "focus" && onSelect(null),
      enterNode: ({ node }) => {
        setHovered(node);
        onHover(node);
      },
      leaveNode: () => {
        setHovered(null);
        onHover(null);
      },
    });
  }, [sigma, registerEvents, mode, focus, selected, onOpen, onSelect, onDocument, onHover]);

  // A new scene brings everything into view.
  useEffect(() => {
    sigma.getCamera().animatedReset({ duration: 300 });
  }, [sigma, mode, focus]);

  useEffect(() => {
    // Reducers read sigma's graph, which LoadGraph refills, so they also hold while a new scene loads.
    const graph = sigma.getGraph();
    // The lanes stay in full colour until something is hovered or picked.
    const active = hovered ?? cursor ?? selected;
    const near = active && scene.graph.hasNode(active) ? new Set([active, ...scene.graph.neighbors(active)]) : null;
    const pair = mode === "focus" && selected && focus ? [focus, selected] : null;
    setSettings({
      nodeReducer: (node, data) => {
        const highlighted = node === cursor || node === selected;
        if (!near || near.has(node) || (pair && pair.includes(node))) return { ...data, zIndex: 1, highlighted };
        return { ...data, color: palette.dim, pictoColor: palette.dim, label: "", zIndex: 0 };
      },
      edgeReducer: (edge, data) => {
        const ends = graph.extremities(edge);
        if (pair && pair.every((end) => ends.includes(end))) return { ...data, color: palette.edgeActive, size: data.size + 2 };
        if (!near || !active) return data;
        if (ends.includes(active)) return data.hubEdge ? data : { ...data, color: palette.edgeActive, size: data.size + 1 };
        return { ...data, hidden: true };
      },
    });
  }, [sigma, setSettings, scene, hovered, cursor, selected, focus, mode, palette]);

  return null;
}

/** Keeps overlay positions in step with the camera: graph coordinates to pixels in the container.
 * A frame that moves nothing renders nothing. */
function useViewport<T extends Point>(points: T[]): (T & { left: number; top: number })[] {
  const sigma = useSigma();
  const [placed, setPlaced] = useState<(T & { left: number; top: number })[]>([]);
  useEffect(() => {
    let shown: string | null = null;
    const update = () => {
      const next = points.map((point) => {
        const { x, y } = sigma.graphToViewport(point);
        return { ...point, left: x, top: y };
      });
      const key = next.map(({ left, top }) => `${left},${top}`).join(";");
      if (key === shown) return;
      shown = key;
      setPlaced(next);
    };
    update();
    sigma.on("afterRender", update);
    return () => {
      sigma.off("afterRender", update);
    };
  }, [sigma, points]);
  return placed;
}

/** Relation headings over the lanes' groups, and relation names on a path's edges. */
function Captions({ captions }: { captions: Caption[] }) {
  const placed = useViewport(captions);
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden">
      {placed.map((caption, index) => (
        <span key={index} style={{ left: caption.left, top: caption.top }}
          className={cn("absolute rounded bg-card/85 px-1 text-[11px] font-medium text-muted-foreground",
            caption.kind === "header" ? "-translate-x-2 -translate-y-full tracking-wide uppercase" : "-translate-x-1/2 -translate-y-1/2")}>
          {caption.label}
        </span>
      ))}
    </div>
  );
}

const CARD_WIDTH = 256;
const CARD_GAP = 14;

/** What an entity or a document is, next to it while the pointer rests on it. The card opens
 * towards the inside of the canvas, so it never reaches past an edge. */
function HoverCard({ scene, node }: { scene: Scene; node: string | null }) {
  const sigma = useSigma();
  const points = useMemo(() => {
    if (!node || !scene.graph.hasNode(node)) return [];
    const attributes = scene.graph.getNodeAttributes(node);
    return [{ x: attributes.x as number, y: attributes.y as number, attributes }];
  }, [scene, node]);
  const [card] = useViewport(points);
  if (!card) return null;
  const { attributes } = card;
  const { width, height } = sigma.getDimensions();
  const right = card.left + CARD_GAP + CARD_WIDTH <= width;
  const below = card.top <= height / 2;
  return (
    <div role="tooltip"
      style={{
        left: right ? card.left + CARD_GAP : Math.max(4, card.left - CARD_GAP - CARD_WIDTH),
        top: below ? card.top + CARD_GAP : card.top - CARD_GAP,
        width: CARD_WIDTH,
      }}
      className={cn("pointer-events-none absolute z-10 grid gap-1 rounded-lg border bg-popover p-2.5 text-xs shadow-md pointer-coarse:hidden",
        !below && "-translate-y-full")}>
      <p className="text-sm font-medium wrap-anywhere">{attributes.name}</p>
      {attributes.hub ? (
        <>
          <p className="text-muted-foreground">Document{attributes.facts !== null ? ` · ${attributes.facts} facts` : ""}</p>
          {attributes.summary && <p className="line-clamp-3 leading-relaxed text-muted-foreground">{attributes.summary}</p>}
          <p className="text-muted-foreground">Click to show only this document.</p>
        </>
      ) : (
        <>
          <p className="text-muted-foreground">
            {attributes.entityType}{attributes.degree !== null && ` · ${attributes.degree} ${attributes.degree === 1 ? "fact" : "facts"}`}
          </p>
          {attributes.documents.length > 0 && (
            <p className="text-muted-foreground">In {attributes.documents.join(", ")}</p>
          )}
        </>
      )}
    </div>
  );
}

function Controls() {
  const { zoomIn, zoomOut, reset } = useCamera({ duration: 200, factor: 1.5 });
  return (
    <div className="absolute right-3 bottom-3 flex flex-col gap-1 rounded-lg border bg-card/90 p-1 shadow-xs backdrop-blur">
      <Button variant="ghost" size="icon-sm" aria-label="Zoom in" onClick={() => zoomIn()}><Plus /></Button>
      <Button variant="ghost" size="icon-sm" aria-label="Zoom out" onClick={() => zoomOut()}><Minus /></Button>
      <Button variant="ghost" size="icon-sm" aria-label="Fit the graph" onClick={() => reset()}><Maximize /></Button>
    </div>
  );
}

function describe(graph: Graph, node: string): string {
  const attributes = graph.getNodeAttributes(node);
  if (attributes.hub) return `Document ${attributes.name}`;
  return [attributes.name, attributes.entityType, attributes.degree !== null && `${attributes.degree} facts`].filter(Boolean).join(", ");
}

export default function KnowledgeGraph(props: GraphProps) {
  const { palette, mode, data, icons, focus, paths, hubs, compact } = props;
  // The canvas needs the font's generated family name, which the CSS variable holds.
  const font = getComputedStyle(document.documentElement).getPropertyValue("--font-sans").trim() || "sans-serif";
  const scene = useMemo(
    () => buildScene({ data, palette, icons, mode, focus, paths, hubs, compact }),
    [data, palette, icons, mode, focus, paths, hubs, compact],
  );
  const [cursor, setCursor] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  // A new scene keeps the keyboard cursor and the hovered entity only if it still shows them.
  const [shownScene, setShownScene] = useState(scene);
  if (scene !== shownScene) {
    setShownScene(scene);
    if (cursor && !scene.graph.hasNode(cursor)) setCursor(null);
    if (hovered && !scene.graph.hasNode(hovered)) setHovered(null);
  }
  const small = data.nodes.length <= SMALL_GRAPH;
  // The container's settings stay fixed for the sigma instance; ViewSettings follows the view.
  const [settings] = useState(() => ({
    // Labels are drawn by LabelLayer, which leaves out the ones that would overlap.
    renderLabels: false,
    labelSize: 12,
    renderEdgeLabels: false,
    zIndex: true,
    nodeProgramClasses: { pictogram: pictogramProgram() },
    // The page stays mounted while hidden after navigating away, with no size.
    allowInvalidContainer: true,
    ...viewSettings(mode, palette, small, compact),
  }));

  function onKeyDown(event: React.KeyboardEvent) {
    const { order, graph } = scene;
    if (!order.length) return;
    const index = cursor ? order.indexOf(cursor) : -1;
    if (["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft"].includes(event.key)) {
      event.preventDefault();
      const step = event.key === "ArrowDown" || event.key === "ArrowRight" ? 1 : -1;
      setCursor(order[(index + step + order.length) % order.length]);
    } else if (event.key === "Enter" && cursor && graph.hasNode(cursor)) {
      event.preventDefault();
      const attributes = graph.getNodeAttributes(cursor);
      if (attributes.hub) props.onDocument(attributes.documentId);
      else if (mode === "focus" && cursor !== focus) props.onSelect(cursor);
      else props.onOpen(cursor);
    } else if (event.key === "Escape") {
      setCursor(null);
    }
  }

  return (
    <div tabIndex={0} role="application" onKeyDown={onKeyDown} onBlur={() => setCursor(null)}
      aria-label="Knowledge graph. Use the arrow keys to move between entities and Enter to open one."
      className="absolute inset-0 overflow-hidden outline-none focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset">
      <SigmaContainer style={{ position: "absolute", inset: 0, background: "transparent" }} settings={settings}>
        <LoadGraph scene={scene} />
        <ViewSettings mode={mode} palette={palette} small={small} compact={compact} />
        <LabelLayer palette={palette} font={font} avoidNodes={mode !== "overview"} />
        <Interaction {...props} scene={scene} cursor={cursor} onHover={setHovered} />
        <Captions captions={scene.captions} />
        <HoverCard scene={scene} node={hovered} />
        <Controls />
      </SigmaContainer>
      <p aria-live="polite" className="sr-only">{cursor && scene.graph.hasNode(cursor) ? describe(scene.graph, cursor) : ""}</p>
    </div>
  );
}
