import { copyFile, cp, mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);
const output = new URL("../public/visualization-assets/", import.meta.url);
await mkdir(output, { recursive: true });
await copyFile(join(dirname(require.resolve("chart.js")), "chart.umd.js"), new URL("chart.umd.js", output));
await copyFile(join(dirname(require.resolve("d3")), "../dist/d3.min.js"), new URL("d3.min.js", output));
await copyFile(join(dirname(require.resolve("@dagrejs/dagre")), "dagre.min.js"), new URL("dagre.min.js", output));
await copyFile(join(dirname(require.resolve("html-to-image")), "../dist/html-to-image.js"), new URL("html-to-image.js", output));
await copyFile(join(dirname(require.resolve("html-to-image")), "../LICENSE"), new URL("html-to-image.LICENSE", output));
await copyFile(join(dirname(require.resolve("pdf-lib")), "../LICENSE.md"), new URL("pdf-lib.LICENSE.md", output));
await copyFile(join(dirname(require.resolve("docx")), "../LICENSE"), new URL("docx.LICENSE", output));
await copyFile(join(dirname(require.resolve("@dagrejs/dagre")), "dagre.min.js.LEGAL.txt"), new URL("dagre.LICENSE", output));
await copyFile(join(dirname(require.resolve("chart.js")), "../LICENSE.md"), new URL("chart.LICENSE.md", output));
await copyFile(join(dirname(require.resolve("d3")), "../LICENSE"), new URL("d3.LICENSE", output));
await copyFile(join(dirname(require.resolve("@copilotkit/react-core/package.json")), "LICENSE"), new URL("copilotkit.LICENSE", output));
await copyFile(join(dirname(require.resolve("@jetbrains/websandbox")), "../LICENSE.txt"), new URL("websandbox.LICENSE.txt", output));
await copyFile(join(dirname(require.resolve("echarts/package.json")), "LICENSE"), new URL("echarts.LICENSE", output));

// Read by the page viewer, which decodes fonts and scanned images with them.
const pdf = dirname(require.resolve("pdfjs-dist/package.json"));
const viewer = new URL("../public/pdf-assets/", import.meta.url);
for (const folder of ["cmaps", "iccs", "standard_fonts", "wasm"]) await cp(join(pdf, folder), new URL(folder, viewer), { recursive: true });
await copyFile(join(pdf, "legacy/build/pdf.worker.min.mjs"), new URL("pdf.worker.min.mjs", viewer));
await copyFile(join(pdf, "LICENSE"), new URL("LICENSE", viewer));
