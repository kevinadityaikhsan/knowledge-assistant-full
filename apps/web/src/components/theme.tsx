"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";

import { SegmentedControl } from "@/components/ui/segmented-control";

export const THEMES = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
] as const;

export type ThemeName = (typeof THEMES)[number]["value"];

/** Light, dark, or the device's setting; next-themes keeps the choice in this browser. */
export function ThemeControl({ className }: { className?: string }) {
  const { theme, setTheme } = useTheme();
  return (
    <SegmentedControl label="Theme" options={THEMES.map(({ value, label }) => ({ value, label }))}
      value={(theme ?? "system") as ThemeName} onChange={setTheme} className={className} />
  );
}
