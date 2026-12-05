"use client";

import Link from "next/link";

import type { ExploreView } from "@/features/graph/routes";
import { cn } from "@/lib/utils";

const TABS: [ExploreView, string][] = [["search", "Search"], ["map", "Map"], ["facts", "Facts"]];

/** The top bar of every Explore page: its three views first and in the same place, then the page's own controls. */
export function ExploreBar({ current, hrefs, label, lead, children }: {
  current: ExploreView;
  hrefs: Record<ExploreView, string>;
  label: string;
  /** Controls kept on the views' row on a phone, such as the space. */
  lead?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div role="group" aria-label={label} className="flex shrink-0 flex-wrap items-center gap-2 border-b bg-card px-3 py-2 sm:gap-3 sm:px-6">
      <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:flex-nowrap sm:gap-3">
        <nav aria-label="Explore" className="inline-flex w-fit shrink-0 gap-0.5 rounded-lg bg-muted p-0.5">
          {TABS.map(([view, name]) => (
            <Link key={view} href={hrefs[view]} aria-current={view === current ? "page" : undefined}
              className={cn("flex h-7 items-center rounded-md px-3 text-sm font-medium whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none pointer-coarse:h-9",
                view === current && "bg-card text-foreground shadow-xs")}>
              {name}
            </Link>
          ))}
        </nav>
        {lead}
      </div>
      {children}
    </div>
  );
}
