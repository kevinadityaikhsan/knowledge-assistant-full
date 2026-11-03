"use client";

import Link from "next/link";

import { cn } from "@/lib/utils";

const PAGES = [
  { href: "/admin/users", label: "Users" },
  { href: "/admin/insights", label: "Insights" },
];

/** Moves between the admin pages on phones, where one tab of the bottom bar leads to both; wider
 * screens have both in the header. */
export function AdminTabs({ current }: { current: "/admin/users" | "/admin/insights" }) {
  return (
    <nav aria-label="Admin" className="inline-flex w-fit gap-0.5 rounded-lg bg-muted p-0.5 text-sm sm:hidden">
      {PAGES.map((page) => (
        <Link key={page.href} href={page.href} aria-current={page.href === current ? "page" : undefined}
          className={cn("rounded-md px-3 py-1 font-medium text-muted-foreground transition-colors hover:text-foreground pointer-coarse:py-1.5",
            page.href === current && "bg-card text-foreground shadow-xs")}>
          {page.label}
        </Link>
      ))}
    </nav>
  );
}
