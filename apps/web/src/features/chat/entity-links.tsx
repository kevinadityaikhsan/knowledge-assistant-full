"use client";

import { type UseQueryResult, useQueries } from "@tanstack/react-query";
import type { Element, ElementContent, Root } from "hast";
import { Compass } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { topicHref } from "@/features/graph/routes";
import { TypeDot } from "@/features/graph/type-dot";
import { buttonVariants } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { api } from "@/lib/api";
import type { EntityListItem, SpaceId } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

const MAX_LINKS = 8;
const ENTITY_HREF = "#entity-";
// Names linked in answers have two words or more, or a code such as EC-01.
const MIN_CHARS = 5;
const MAX_CHARS = 60;

export interface EntityTarget extends EntityListItem {
  space: SpaceId;
}

export interface EntityMatcher {
  pattern: RegExp;
  byName: Map<string, EntityTarget>;
  byId: Map<string, EntityTarget>;
}

function linkable(name: string): boolean {
  const words = name.trim().split(/\s+/);
  return name.length >= MIN_CHARS && name.length <= MAX_CHARS && (words.length > 1 || /\d/.test(name));
}

/** One pattern for every linkable name and alias, the longest first so "Finance Manager HO" wins over "Finance Manager". */
function buildMatcher(targets: EntityTarget[]): EntityMatcher | null {
  const byName = new Map<string, EntityTarget>();
  for (const target of [...targets].sort((a, b) => b.degree - a.degree)) {
    for (const name of [target.name, ...target.aliases]) {
      const key = name.toLowerCase();
      if (linkable(name) && !byName.has(key)) byName.set(key, target);
    }
  }
  if (!byName.size) return null;
  const names = [...byName.keys()].sort((a, b) => b.length - a.length).map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return {
    pattern: new RegExp(`(?<![\\p{L}\\p{N}])(?:${names.join("|")})(?![\\p{L}\\p{N}])`, "giu"),
    byName,
    byId: new Map(targets.map((target) => [target.id, target])),
  };
}

/** Builds the matcher once every space's entities are in, keeping it while they stay. */
function combineMatcher(results: UseQueryResult<EntityTarget[]>[]): EntityMatcher | null {
  return results.every((result) => result.data) ? buildMatcher(results.flatMap((result) => result.data ?? [])) : null;
}

/** The entities of the chat's spaces, for linking their names in answers. */
export function useEntityMatcher(spaceIds: SpaceId[]): EntityMatcher | null {
  return useQueries({
    queries: spaceIds.map((space) => ({
      queryKey: queryKeys.knowledge.entityNames(space),
      queryFn: async () =>
        (await api<EntityListItem[]>(`/spaces/${space}/entities?limit=1000`)).map((entity) => ({ ...entity, space })),
      staleTime: 5 * 60_000,
    })),
    combine: combineMatcher,
  });
}

/** A rehype plugin that links the first mention of each entity outside links and code. */
export function linkEntities(matcher: EntityMatcher | null) {
  return () => (tree: Root) => {
    if (!matcher) return;
    const linked = new Set<string>();

    function split(text: string): ElementContent[] {
      const parts: ElementContent[] = [];
      let last = 0;
      for (const match of text.matchAll(matcher!.pattern)) {
        const target = matcher!.byName.get(match[0].toLowerCase());
        if (!target || linked.has(target.id) || linked.size >= MAX_LINKS) continue;
        linked.add(target.id);
        if (match.index > last) parts.push({ type: "text", value: text.slice(last, match.index) });
        parts.push({
          type: "element",
          tagName: "a",
          properties: { href: `${ENTITY_HREF}${target.id}` },
          children: [{ type: "text", value: match[0] }],
        });
        last = match.index + match[0].length;
      }
      if (!parts.length) return [{ type: "text", value: text }];
      if (last < text.length) parts.push({ type: "text", value: text.slice(last) });
      return parts;
    }

    function visit(node: Element) {
      node.children = node.children.flatMap((child) => {
        if (child.type === "element") {
          if (!["a", "code", "pre"].includes(child.tagName)) visit(child);
          return [child];
        }
        return child.type === "text" ? split(child.value) : [child];
      });
    }

    // The root holds only element content here: no doctype in a rendered answer.
    visit(tree as unknown as Element);
  };
}

export function isEntityHref(href: string | undefined): boolean {
  return href?.startsWith(ENTITY_HREF) ?? false;
}

/** An entity named in an answer, which a click opens in the graph. */
export function EntityLink({ target, children }: { target: EntityTarget; children: React.ReactNode }) {
  const router = useRouter();
  const href = topicHref(target.space, target.id);
  return (
    <Popover
      onOpenChange={(_, details) => {
        if (details.reason === "trigger-press" && window.matchMedia("(pointer: fine)").matches) {
          details.cancel();
          router.push(href);
        }
      }}>
      <PopoverTrigger openOnHover delay={300} closeDelay={100}
        render={<button type="button" className="cursor-pointer underline decoration-primary/40 decoration-dotted underline-offset-4 hover:decoration-primary" />}>
        {children}
      </PopoverTrigger>
      <PopoverContent side="top" className="w-64 gap-2 text-xs">
        <p className="flex items-center gap-1.5 text-sm font-medium">
          <TypeDot type={target.type} />
          <span className="min-w-0 flex-1 truncate">{target.name}</span>
          <span className="shrink-0 text-xs font-normal text-muted-foreground">{target.type}</span>
        </p>
        <p className="text-muted-foreground">
          {target.degree === 1 ? "1 fact" : `${target.degree} facts`} about it in the knowledge graph.
        </p>
        <Link href={href} className={buttonVariants({ variant: "soft", size: "sm", className: "w-fit" })}>
          <Compass /> Explore this topic
        </Link>
      </PopoverContent>
    </Popover>
  );
}
