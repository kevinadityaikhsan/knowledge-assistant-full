import { useTheme } from "next-themes";

/** Entity classes in two color families, with gray for concepts. */
export const FAMILIES = [
  { id: "people", label: "People and organizations", types: ["person", "group", "organization"] },
  { id: "procedures", label: "Works, activities and things", types: ["work", "activity", "artifact", "event", "place"] },
  { id: "other", label: "Concepts", types: ["concept"] },
] as const;

// `halo` matches the card surface around labels, and `dim` fades unrelated entities.
const PALETTES = {
  light: {
    people: "#2a78d6",
    procedures: "#eb6834",
    other: "#898781",
    hub: "#314158",
    hubIcon: "#ffffff",
    hubEdge: "#eef2f6",
    edge: "#cad5e2",
    edgeActive: "#90a1b9",
    label: "#314158",
    halo: "#ffffff",
    dim: "#e2e8f0",
  },
  dark: {
    people: "#3987e5",
    procedures: "#d95926",
    other: "#898781",
    hub: "#cad5e2",
    hubIcon: "#0f172b",
    hubEdge: "#1d293d",
    edge: "#314158",
    edgeActive: "#62748e",
    label: "#cad5e2",
    halo: "#0f172b",
    dim: "#1d293d",
  },
};

export type GraphPalette = (typeof PALETTES)["light"];

export function familyOf(type: string): (typeof FAMILIES)[number] {
  return FAMILIES.find((family) => (family.types as readonly string[]).includes(type)) ?? FAMILIES[2];
}

/** The palette of the current theme, read from React state so the canvas redraws with it. */
export function useGraphPalette(): GraphPalette {
  const { resolvedTheme } = useTheme();
  return PALETTES[resolvedTheme === "dark" ? "dark" : "light"];
}
