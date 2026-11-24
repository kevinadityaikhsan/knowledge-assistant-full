import { Check } from "lucide-react";

import { useSpaces } from "@/lib/catalogs";
import type { SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Toggle buttons for the spaces a chat searches, of which the last one stays on. */
export function SpaceChips({ value, onChange, disabled }: {
  value: SpaceId[];
  onChange: (value: SpaceId[]) => void;
  disabled?: boolean;
}) {
  const spaces = useSpaces();
  return (
    <div role="group" aria-label="Spaces to search" className="flex flex-wrap items-center gap-1.5">
      {(spaces.data ?? []).map((space) => {
        const on = value.includes(space.id);
        return (
          <button key={space.id} type="button" aria-pressed={on} disabled={disabled || (on && value.length === 1)}
            title={on && value.length === 1 ? "At least one space stays on" : undefined}
            onClick={() => onChange(on ? value.filter((id) => id !== space.id) : [...value, space.id])}
            className={cn(
              "flex h-7 max-w-full items-center gap-1 rounded-full border px-2.5 text-xs font-medium pointer-coarse:h-9 pointer-coarse:px-3 transition-colors focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none disabled:cursor-default",
              on
                ? "border-primary/30 bg-accent text-accent-foreground"
                : "border-border bg-card text-muted-foreground hover:border-primary/30 hover:text-foreground",
            )}>
            {on && <Check aria-hidden className="size-3" />}
            <span className="max-w-52 truncate" title={space.name}>{space.name}</span>
          </button>
        );
      })}
    </div>
  );
}
