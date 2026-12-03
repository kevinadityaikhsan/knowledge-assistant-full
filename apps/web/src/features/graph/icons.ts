"use client";

import {
  Building2,
  ClipboardList,
  FileText,
  Landmark,
  Lightbulb,
  type LucideIcon,
  Monitor,
  ScrollText,
  ShieldCheck,
  UserRound,
  Workflow,
} from "lucide-react";
import { createElement, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

/** The icon inside each entity type's nodes, so types differ by more than colour. */
const TYPE_ICONS: Record<string, LucideIcon> = {
  role: UserRound,
  department: Building2,
  organization: Landmark,
  process: Workflow,
  policy: ShieldCheck,
  form: ClipboardList,
  document: ScrollText,
  system: Monitor,
  concept: Lightbulb,
  hub: FileText,
};

export type NodeIcons = Record<string, string>;

let rendered: Promise<NodeIcons> | null = null;

/** Every icon as a white SVG data URL for the canvas, rendered once in a detached root. */
function renderIcons(): Promise<NodeIcons> {
  rendered ??= new Promise((resolve) => {
    const host = document.createElement("div");
    const root = createRoot(host);
    function Icons() {
      useEffect(() => {
        const icons = Object.fromEntries(
          [...host.querySelectorAll("span")].map((span) => [
            span.dataset.type,
            `data:image/svg+xml;charset=utf-8,${encodeURIComponent(span.innerHTML)}`,
          ]),
        );
        resolve(icons);
        // A root can't unmount while it is still committing.
        setTimeout(() => root.unmount());
      }, []);
      return Object.entries(TYPE_ICONS).map(([type, Icon]) =>
        createElement("span", { key: type, "data-type": type }, createElement(Icon, { color: "#ffffff", size: 64, strokeWidth: 2.25 })),
      );
    }
    root.render(createElement(Icons));
  });
  return rendered;
}

export function useNodeIcons(): NodeIcons | null {
  const [icons, setIcons] = useState<NodeIcons | null>(null);
  useEffect(() => {
    void renderIcons().then(setIcons);
  }, []);
  return icons;
}
