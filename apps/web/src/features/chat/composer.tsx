"use client";

import { ArrowUp, ChartNoAxesCombined, Square } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function VisualizationToggle({ value, onChange, disabled }: { value: boolean; onChange: (value: boolean) => void; disabled?: boolean }) {
  return <Button type="button" variant={value ? "soft" : "ghost"} className={cn("rounded-full", !value && "text-muted-foreground")} aria-pressed={value} disabled={disabled}
    aria-description="Visualizations are automatic by default. Select to request one for this answer, subject to safety and document evidence."
    title={value ? "Visualization requested for this answer, subject to document evidence" : "Visualizations are automatic. Request one for this answer"} onClick={() => onChange(!value)}>
    <ChartNoAxesCombined aria-hidden="true" /> <span className="max-sm:sr-only">Visualize</span>
  </Button>;
}

/** The question box, where Enter sends except on touch screens and Shift+Enter adds a line. */
export function Composer({ value, onChange, onSend, onStop, disabled, placeholder, footer, autoFocus, className }: {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop?: () => void;
  disabled?: boolean;
  placeholder: string;
  footer?: React.ReactNode;
  autoFocus?: boolean;
  className?: string;
}) {
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSend();
      }}
      className={cn(
        "rounded-3xl border border-input bg-card shadow-[0_2px_12px_-4px_rgb(0_0_0/0.12)] transition-[border-color,box-shadow] focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/15",
        className,
      )}
    >
      <label htmlFor="question" className="sr-only">Your question</label>
      <textarea
        id="question"
        value={value}
        autoFocus={autoFocus}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          const touch = window.matchMedia("(pointer: coarse)").matches;
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && !touch) {
            event.preventDefault();
            onSend();
          }
        }}
        placeholder={placeholder}
        maxLength={2000}
        rows={1}
        className="block max-h-48 min-h-13 w-full resize-none bg-transparent px-5 pt-4 pb-1.5 text-base leading-relaxed outline-none field-sizing-content placeholder:text-muted-foreground"
      />
      <div className="flex min-w-0 items-center gap-1 px-2.5 pb-2.5">
        <div className="flex min-w-0 flex-1 items-center gap-1">{footer}</div>
        <Button type={onStop ? "button" : "submit"} size="icon-lg" aria-label={onStop ? "Stop answer" : "Send question"} onClick={onStop} disabled={!onStop && (disabled || !value.trim())}
          className="rounded-full">
          {onStop ? <Square className="fill-current" /> : <ArrowUp />}
        </Button>
      </div>
    </form>
  );
}
