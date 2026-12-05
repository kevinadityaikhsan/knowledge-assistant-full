"use client";

import Link from "next/link";

import { cn } from "@/lib/utils";

export type ExploreView = "search" | "map" | "facts";

/** Explore's three ways in, the same on every one of them, so the map is always one press away. */
export function ExploreTabs({ current, hrefs, className }: {
  current: ExploreView;
  hrefs: Record<ExploreView, string>;
  className?: string;
}) {
  const tabs: [ExploreView, string][] = [["search", "Search"], ["map", "Map"], ["facts", "Facts"]];
  return (
    <nav aria-label="Explore" className={cn("inline-flex w-fit shrink-0 gap-0.5 rounded-lg bg-muted p-0.5", className)}>
      {tabs.map(([view, label]) => (
        <Link key={view} href={hrefs[view]} aria-current={view === current ? "page" : undefined}
          className={cn("rounded-md px-3 py-1 text-sm font-medium whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none pointer-coarse:py-2",
            view === current && "bg-card text-foreground shadow-xs")}>
          {label}
        </Link>
      ))}
    </nav>
  );
}
