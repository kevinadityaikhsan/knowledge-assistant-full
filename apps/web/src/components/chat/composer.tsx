"use client";

import { ArrowUp } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** For a footer's row of chips: on phones one row that scrolls sideways, so the box stays low. */
export const CHIP_ROW = "max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:[scrollbar-width:none] max-sm:*:shrink-0";

/** The question box: Enter sends and Shift+Enter adds a line; on touch screens Enter adds a line. */
export function Composer({ value, onChange, onSend, disabled, placeholder, footer, autoFocus, className }: {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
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
        "rounded-2xl border bg-card shadow-sm transition-shadow focus-within:border-primary/40 focus-within:ring-3 focus-within:ring-ring/15",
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
        className="block max-h-48 min-h-14 w-full resize-none bg-transparent px-4 pt-3 text-base leading-relaxed sm:text-[15px] outline-none field-sizing-content placeholder:text-muted-foreground"
      />
      <div className="flex items-center justify-between gap-3 px-3 pt-1 pb-3">
        <div className="min-w-0">{footer}</div>
        <Button type="submit" size="icon" aria-label="Send question" disabled={disabled || !value.trim()} className="rounded-full">
          <ArrowUp />
        </Button>
      </div>
    </form>
  );
}
