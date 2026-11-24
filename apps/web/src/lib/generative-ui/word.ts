import { Document, ImageRun, Packer, Paragraph } from "docx";

export async function createWordDocument(snapshot: string, title: string): Promise<Blob> {
  const image = new Image();
  image.src = snapshot;
  await image.decode();
  // A capture is at most 8,000 by 24,000 pixels and 16 megapixels.
  const { naturalWidth, naturalHeight } = image;
  if (!naturalWidth || !naturalHeight || naturalWidth > 8000 || naturalHeight > 24_000 || naturalWidth * naturalHeight > 16_000_000) {
    throw new Error("This visualization could not be downloaded as a document.");
  }
  const pageHeight = 900;
  // A panel narrower than the 600-point column keeps its own width instead of being enlarged.
  const scale = Math.min(1, 600 / naturalWidth);
  const width = naturalWidth * scale;
  // Pages are cut in whole image pixels, so scaling can't leave a sliver of a page at the end.
  const pageRows = naturalWidth > 600 ? Math.floor((pageHeight * naturalWidth) / 600) : pageHeight;
  const paragraphs: Paragraph[] = [];
  for (let top = 0; top < naturalHeight; top += pageRows) {
    const rows = Math.min(pageRows, naturalHeight - top);
    const sliceHeight = rows * scale;
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth;
    canvas.height = rows;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("This visualization could not be downloaded as a document.");
    context.drawImage(image, 0, top, canvas.width, rows, 0, 0, canvas.width, rows);
    const data = await (await fetch(canvas.toDataURL("image/png"))).arrayBuffer();
    paragraphs.push(new Paragraph({
      pageBreakBefore: top > 0,
      spacing: { before: 0, after: 0 },
      children: [new ImageRun({ type: "png", data, transformation: { width, height: sliceHeight },
        altText: { name: title, title, description: title } })],
    }));
  }
  return Packer.toBlob(new Document({
    title,
    sections: [{ properties: { page: {
      size: { width: 11906, height: 16838 },
      margin: { top: 1440, right: 1440, bottom: 1440, left: 1440 },
    } }, children: paragraphs }],
  }));
}
