import { cn } from "@/lib/utils";

interface SegmentedControlProps<T extends string> {
  label: string;
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
  className?: string;
}

/** A row of mutually exclusive buttons whose pressed one is the current value. */
export function SegmentedControl<T extends string>({ label, options, value, onChange, className }: SegmentedControlProps<T>) {
  return (
    <div role="group" aria-label={label} className={cn("inline-flex gap-0.5 rounded-lg bg-muted p-0.5", className)}>
      {options.map((option) => (
        <button key={option.value} type="button" aria-pressed={option.value === value} onClick={() => onChange(option.value)}
          className={cn(
            "flex-1 rounded-md px-3 py-1 text-sm font-medium whitespace-nowrap pointer-coarse:py-2 text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none",
            option.value === value && "bg-card text-foreground shadow-xs",
          )}>
          {option.label}
        </button>
      ))}
    </div>
  );
}
