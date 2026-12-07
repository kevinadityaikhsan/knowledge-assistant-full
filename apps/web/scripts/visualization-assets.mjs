import { copyFile, cp, mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);
const output = new URL("../public/visualization-assets/", import.meta.url);
await mkdir(output, { recursive: true });
await copyFile(join(dirname(require.resolve("html-to-image")), "../LICENSE"), new URL("html-to-image.LICENSE", output));
await copyFile(join(dirname(require.resolve("pdf-lib")), "../LICENSE.md"), new URL("pdf-lib.LICENSE.md", output));
await copyFile(join(dirname(require.resolve("docx")), "../LICENSE"), new URL("docx.LICENSE", output));
await copyFile(join(dirname(require.resolve("@copilotkit/react-core/package.json")), "LICENSE"), new URL("copilotkit.LICENSE", output));
// CopilotKit's charts are drawn with Recharts, which it brings along.
const copilotkit = createRequire(require.resolve("@copilotkit/react-core/package.json"));
await copyFile(join(dirname(copilotkit.resolve("recharts/package.json")), "LICENSE"), new URL("recharts.LICENSE", output));

// Read by the page viewer, which decodes fonts and scanned images with them.
const pdf = dirname(require.resolve("pdfjs-dist/package.json"));
const viewer = new URL("../public/pdf-assets/", import.meta.url);
for (const folder of ["cmaps", "iccs", "standard_fonts", "wasm"]) await cp(join(pdf, folder), new URL(folder, viewer), { recursive: true });
await copyFile(join(pdf, "legacy/build/pdf.worker.min.mjs"), new URL("pdf.worker.min.mjs", viewer));
await copyFile(join(pdf, "LICENSE"), new URL("LICENSE", viewer));
