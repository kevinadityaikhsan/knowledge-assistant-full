import { BookOpen } from "lucide-react";

import { initials } from "@/lib/format";
import { cn } from "@/lib/utils";

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("flex size-7 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-xs", className)}>
      <BookOpen aria-hidden className="size-4" />
    </span>
  );
}

export function Avatar({ name, className }: { name: string; className?: string }) {
  return (
    <span aria-hidden
      className={cn("flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary", className)}>
      {initials(name)}
    </span>
  );
}
