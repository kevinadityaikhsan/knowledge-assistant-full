"use client";

import { ArrowUp, ChartNoAxesCombined, Square } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function VisualizationToggle({ value, onChange, disabled }: { value: boolean; onChange: (value: boolean) => void; disabled?: boolean }) {
  return <Button type="button" size="sm" variant={value ? "soft" : "ghost"} aria-pressed={value} disabled={disabled}
    aria-description="Visualizations are automatic by default. Select to request one for this answer, subject to safety and document evidence."
    title={value ? "Visualization requested for this answer, subject to document evidence" : "Visualizations are automatic. Request one for this answer"} onClick={() => onChange(!value)}>
    <ChartNoAxesCombined aria-hidden="true" /> Visualize
  </Button>;
}

/** The question box: Enter sends and Shift+Enter adds a line; on touch screens Enter adds a line. */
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
        "relative rounded-2xl border bg-card shadow-sm transition-shadow focus-within:border-primary/40 focus-within:ring-3 focus-within:ring-ring/15",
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
        rows={2}
        className="block max-h-48 min-h-18 w-full resize-none bg-transparent pt-3 pr-16 pb-3 pl-4 text-base leading-relaxed sm:text-[15px] outline-none field-sizing-content placeholder:text-muted-foreground"
      />
      <Button type={onStop ? "button" : "submit"} size="icon" aria-label={onStop ? "Stop answer" : "Send question"} onClick={onStop} disabled={!onStop && (disabled || !value.trim())}
        className="absolute top-3 right-3 rounded-full">
        {onStop ? <Square className="fill-current" /> : <ArrowUp />}
      </Button>
      {footer && <div className="min-w-0 border-t px-3 py-2.5">{footer}</div>}
    </form>
  );
}
