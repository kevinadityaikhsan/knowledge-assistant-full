"""Upload checks, conversion to PDF, and page counting."""

import io
import logging
import unicodedata
from pathlib import PurePath

import httpx
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError

from knowledge_assistant.clients.gotenberg import convert_to_pdf
from knowledge_assistant.shared.errors import ApiError

logger = logging.getLogger(__name__)

PDF = b"%PDF"
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
ZIP = b"PK\x03\x04"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# Expected leading bytes per extension, with a CSV checked as UTF-8 text instead.
SIGNATURES: dict[str, bytes | None] = {
    "pdf": PDF,
    "png": PNG,
    "jpg": JPEG,
    "jpeg": JPEG,
    "docx": ZIP,
    "xlsx": ZIP,
    "pptx": ZIP,
    "doc": OLE,
    "xls": OLE,
    "ppt": OLE,
    "csv": None,
}

SPREADSHEETS = {"csv", "xls", "xlsx"}


def clean_filename(filename: str) -> str:
    """The name without folders or control characters, cut to 200 characters with its extension."""
    name = PurePath(filename.replace("\\", "/")).name
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C").strip()
    path = PurePath(name)
    suffix = path.suffix if len(path.suffix) <= 10 else ""
    return (path.stem[: 200 - len(suffix)] + suffix if len(name) > 200 else name) or "document"


def filename_key(filename: str) -> str:
    """Name without extension, lower-cased, whitespace collapsed: the same-version identity."""
    return " ".join(PurePath(filename).stem.lower().split())


def _is_text(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    return True


def check_format(filename: str, data: bytes) -> str:
    """Returns the format when the extension is accepted and the content matches it."""
    extension = PurePath(filename).suffix.lower().lstrip(".")
    if extension not in SIGNATURES:
        raise unsupported()
    if not data:
        raise ApiError(422, "EMPTY_DOCUMENT", "The file is empty.")
    signature = SIGNATURES[extension]
    matches = _is_text(data) if signature is None else data.startswith(signature)
    if not matches:
        raise unsupported()
    return extension


def unsupported() -> ApiError:
    return ApiError(
        415,
        "UNSUPPORTED_FILE_TYPE",
        "Upload a PDF, Word, Excel, PowerPoint or image file.",
        {"allowed": list(SIGNATURES)},
    )


async def to_pdf(filename: str, file_format: str, data: bytes) -> bytes:
    if file_format == "pdf":
        return data
    try:
        return await convert_to_pdf(filename, data, one_page_per_sheet=file_format in SPREADSHEETS)
    except httpx.HTTPError as exc:
        logger.warning("Conversion failed for %s: %s", filename, exc)
        raise ApiError(422, "CONVERSION_FAILED", "The file couldn't be converted to PDF.") from exc


def page_count(pdf: bytes) -> int:
    try:
        pages = len(PdfReader(io.BytesIO(pdf)).pages)
    except FileNotDecryptedError as exc:
        message = "The PDF has a password. Remove it and upload the file again."
        raise ApiError(422, "CONVERSION_FAILED", message) from exc
    except (PdfReadError, ValueError) as exc:
        raise ApiError(422, "CONVERSION_FAILED", "The PDF couldn't be read.") from exc
    if pages == 0:
        raise ApiError(422, "EMPTY_DOCUMENT", "The document has no pages.")
    return pages
