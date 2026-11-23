import { Document, ImageRun, Packer, Paragraph } from "docx";

export async function createWordDocument(snapshot: string, title: string): Promise<Blob> {
  const image = new Image();
  image.src = snapshot;
  await image.decode();
  const width = 600;
  const pageHeight = 900;
  const scale = width / image.naturalWidth;
  const height = image.naturalHeight * scale;
  const paragraphs: Paragraph[] = [];
  for (let top = 0; top < height; top += pageHeight) {
    const sliceHeight = Math.min(pageHeight, height - top);
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth;
    canvas.height = Math.ceil(sliceHeight / scale);
    const context = canvas.getContext("2d");
    if (!context) throw new Error("This visualization could not be downloaded as a document.");
    context.drawImage(image, 0, top / scale, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height);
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
