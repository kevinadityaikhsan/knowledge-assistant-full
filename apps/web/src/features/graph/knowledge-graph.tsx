"use client";

import "@react-sigma/core/lib/style.css";
import { SigmaContainer, useLoadGraph, useRegisterEvents, useSetSettings, useSigma } from "@react-sigma/core";
import { createNodeImageProgram } from "@sigma/node-image";
import Graph from "graphology";
import { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { NodeCircleProgram, type NodeLabelDrawingFunction, createNodeCompoundProgram } from "sigma/rendering";

import { type GraphPalette } from "@/features/graph/colors";
import { GraphMode, GraphProps, Scene, SMALL_GRAPH, buildScene } from "@/features/graph/scene";
import { LabelLayer } from "@/features/graph/label-layer";
import { Captions, HoverCard, Controls } from "@/features/graph/overlays";

/** A ring in the theme's ink that marks the hovered or picked entity in place of sigma's box. */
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

function LoadGraph({ scene }: { scene: Scene }) {
  const loadGraph = useLoadGraph();
  useEffect(() => loadGraph(scene.graph), [scene, loadGraph]);
  return null;
}

/** Settings that follow the view, applied to the running sigma instance. */
function ViewSettings({ mode, palette, small, compact }: Pick<GraphProps, "mode" | "palette" | "compact"> & { small: boolean }) {
  const setSettings = useSetSettings();
  useEffect(() => setSettings(viewSettings(mode, palette, small, compact)), [setSettings, mode, palette, small, compact]);
  return null;
}

function viewSettings(mode: GraphMode, palette: GraphPalette, small: boolean, compact: boolean) {
  return {
    labelRenderedSizeThreshold: mode === "path" ? 0 : small ? 3 : 5,
    defaultDrawNodeHover: hoverDrawer(palette.label),
    enableEdgeEvents: mode === "focus",
    // A path's labels sit beside its entities, so they need room at the sides.
    stagePadding: compact ? 28 : mode === "path" ? 150 : 60,
    defaultEdgeColor: palette.edge,
  };
}

/** Clicks, hover and highlighting: the active entity and its neighbours stay in colour. */
function Interaction({ scene, mode, focus, selected, cursor, hovered, palette, onOpen, onSelect, onDocument, onHover }: Pick<GraphProps, "mode" | "focus" | "selected" | "palette" | "onOpen" | "onSelect" | "onDocument"> & {
  scene: Scene;
  cursor: string | null;
  // The graph owns the hovered entity, so a new scene clears it here too.
  hovered: string | null;
  onHover: (node: string | null) => void;
}) {
  const sigma = useSigma();
  const registerEvents = useRegisterEvents();
  const setSettings = useSetSettings();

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
      enterNode: ({ node }) => onHover(node),
      leaveNode: () => onHover(null),
    });
  }, [sigma, registerEvents, mode, focus, selected, onOpen, onSelect, onDocument, onHover]);

  // A new scene brings everything into view.
  useEffect(() => {
    sigma.getCamera().animatedReset({ duration: 300 });
  }, [sigma, mode, focus]);

  useEffect(() => {
    // Reducers read sigma's graph, which LoadGraph refills, so they also hold while a new scene loads.
    const graph = sigma.getGraph();
    // Every entity stays in full colour until something is hovered or picked.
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
  // A new scene ends sigma's hover without a leave event, so the hovered entity clears here.
  const [shownScene, setShownScene] = useState(scene);
  if (scene !== shownScene) {
    setShownScene(scene);
    if (cursor && !scene.graph.hasNode(cursor)) setCursor(null);
    setHovered(null);
  }
  const small = data.nodes.length <= SMALL_GRAPH;
  // Next keeps a page it leaves mounted but hidden, which ends sigma's instance, so each hiding readies a new map for its return.
  const [opening, setOpening] = useState(0);
  useLayoutEffect(() => () => setOpening((count) => count + 1), []);
  // The container's settings stay fixed, since changing them starts a new WebGL context.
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
      <SigmaContainer key={opening} style={{ position: "absolute", inset: 0, background: "transparent" }} settings={settings}>
        <LoadGraph scene={scene} />
        <ViewSettings mode={mode} palette={palette} small={small} compact={compact} />
        <LabelLayer palette={palette} font={font} avoidNodes={mode === "path"} />
        <Interaction {...props} scene={scene} cursor={cursor} hovered={hovered} onHover={setHovered} />
        <Captions captions={scene.captions} />
        <HoverCard scene={scene} node={hovered} />
        <Controls />
      </SigmaContainer>
      <p aria-live="polite" className="sr-only">{cursor && scene.graph.hasNode(cursor) ? describe(scene.graph, cursor) : ""}</p>
    </div>
  );
}
