import { capturePanel } from "@/lib/generative-ui/sandbox";

export type DownloadFormat = "pdf" | "png" | "docx";

export async function downloadPanel(panel: HTMLElement, title: string, format: DownloadFormat): Promise<void> {
  await downloadSnapshot(await capturePanel(panel, format === "pdf" ? "jpeg" : "png"), title, format);
}

/** Saves a captured image, a JPEG data URL for PDF and a PNG one otherwise, in the chosen format. */
export async function downloadSnapshot(snapshot: string, title: string, format: DownloadFormat): Promise<void> {
  let blob: Blob;
  if (format === "pdf") {
    const { PDFDocument } = await import("pdf-lib");
    const pdf = await PDFDocument.create();
    const image = await pdf.embedJpg(snapshot);
    const { width, height } = image.scale(Math.min(0.75, 14000 / Math.max(image.width, image.height)));
    const margin = 20;
    pdf.setTitle(title);
    pdf.addPage([width + margin * 2, height + margin * 2])
      .drawImage(image, { x: margin, y: margin, width, height });
    blob = new Blob([Uint8Array.from(await pdf.save()).buffer], { type: "application/pdf" });
  } else if (format === "docx") {
    const { createWordDocument } = await import("@/lib/generative-ui/word");
    blob = await createWordDocument(snapshot, title);
  } else {
    blob = await (await fetch(snapshot)).blob();
  }
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  const filename = title.replace(/[^\p{L}\p{N} -]+/gu, " ").slice(0, 80).trim() || "Visualization";
  link.download = `${filename}.${format}`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
