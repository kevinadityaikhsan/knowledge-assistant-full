# Third-party software

CopilotKit supplies the generative UI runtime and the standard components that draw visual answers, with charts drawn by Recharts. html-to-image, pdf-lib and docx turn a visual into a downloaded PNG, PDF or Word file.

The build copies their license notices to `public/visualization-assets/`: `copilotkit.LICENSE`, `recharts.LICENSE`, `html-to-image.LICENSE`, `pdf-lib.LICENSE.md` and `docx.LICENSE`.

PDF.js (Apache-2.0) draws document pages. Its license and those of its image decoders are in `public/pdf-assets/`.

Tesseract.js and its Tesseract build (Apache-2.0) read the words of scanned pages and filled forms, with Tesseract's English and Indonesian data (Apache-2.0), and approx-string-match (MIT) finds quotes among them. Their licenses are in `public/ocr-assets/`.
