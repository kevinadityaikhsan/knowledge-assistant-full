import { copyFile, mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);
const output = new URL("../public/visualization-assets/", import.meta.url);
await mkdir(output, { recursive: true });
await copyFile(join(dirname(require.resolve("chart.js")), "chart.umd.js"), new URL("chart.umd.js", output));
await copyFile(join(dirname(require.resolve("d3")), "../dist/d3.min.js"), new URL("d3.min.js", output));
await copyFile(join(dirname(require.resolve("@dagrejs/dagre")), "dagre.min.js"), new URL("dagre.min.js", output));
await copyFile(join(dirname(require.resolve("@dagrejs/dagre")), "dagre.min.js.LEGAL.txt"), new URL("dagre.LICENSE", output));
await copyFile(join(dirname(require.resolve("chart.js")), "../LICENSE.md"), new URL("chart.LICENSE.md", output));
await copyFile(join(dirname(require.resolve("d3")), "../LICENSE"), new URL("d3.LICENSE", output));
await copyFile(join(dirname(require.resolve("@copilotkit/react-core/package.json")), "LICENSE"), new URL("copilotkit.LICENSE", output));
await copyFile(join(dirname(require.resolve("@jetbrains/websandbox")), "../LICENSE.txt"), new URL("websandbox.LICENSE.txt", output));
