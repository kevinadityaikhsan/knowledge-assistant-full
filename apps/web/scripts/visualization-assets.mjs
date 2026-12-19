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

// Read by the page viewer, which finds quotes on scanned pages and filled forms with them.
const tesseract = dirname(require.resolve("tesseract.js/package.json"));
const core = dirname(createRequire(join(tesseract, "package.json")).resolve("tesseract.js-core/package.json"));
const reader = new URL("../public/ocr-assets/", import.meta.url);
await mkdir(reader, { recursive: true });
await copyFile(join(tesseract, "dist/worker.min.js"), new URL("worker.min.js", reader));
await copyFile(join(tesseract, "LICENSE.md"), new URL("tesseract.LICENSE.md", reader));
await copyFile(join(dirname(require.resolve("approx-string-match/package.json")), "LICENSE"), new URL("approx-string-match.LICENSE", reader));
// The reader loads the one its browser can run.
for (const kind of ["", "-simd", "-relaxedsimd"]) await copyFile(join(core, `tesseract-core${kind}-lstm.wasm.js`), new URL(`tesseract-core${kind}-lstm.wasm.js`, reader));
for (const language of ["eng", "ind"]) {
  const data = dirname(require.resolve(`@tesseract.js-data/${language}`));
  await copyFile(join(data, `4.0.0_best_int/${language}.traineddata.gz`), new URL(`${language}.traineddata.gz`, reader));
}
