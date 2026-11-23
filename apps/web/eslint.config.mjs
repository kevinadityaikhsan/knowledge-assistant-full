import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

// Features in dependency order: each may import the ones before it, never the ones after, so the
// feature graph stays acyclic. Shared code in src/components and src/lib imports no feature.
const FEATURES = ["auth", "account", "memories", "graph", "documents", "chat", "admin"];

// Code in another folder comes through @/, so the boundaries below see every import.
const RELATIVE = { group: ["..", "../*", "./../*"], message: "Import code from another folder through @/." };

const featureBoundaries = FEATURES.map((feature, rank) => {
  const later = FEATURES.slice(rank + 1);
  return {
    files: [`src/features/${feature}/**`],
    rules: {
      "no-restricted-imports": ["error", { patterns: [RELATIVE, ...(later.length ? [{
        group: later.flatMap((name) => [`@/features/${name}`, `@/features/${name}/**`]),
        message: `${feature} may import only the features before it: ${FEATURES.slice(0, rank).join(", ") || "none"}.`,
      }] : [])] }],
    },
  };
});

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  { linterOptions: { reportUnusedDisableDirectives: "error" } },
  ...featureBoundaries,
  {
    files: ["src/components/**", "src/lib/**"],
    rules: {
      "no-restricted-imports": ["error", { patterns: [RELATIVE, { group: ["@/features", "@/features/**"], message: "Shared code imports no feature." }] }],
    },
  },
  globalIgnores([
    ".next/**",
    "out/**",
    "build/**",
    "public/visualization-assets/**",
    "next-env.d.ts",
  ]),
]);

export default eslintConfig;
