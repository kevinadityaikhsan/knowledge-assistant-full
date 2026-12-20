"""Upload checks, conversion to PDF, and page counting."""

import io
import logging
import unicodedata
from pathlib import PurePath

import httpx
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError

from knowledge_assistant.clients.gotenberg import convert_to_pdf
from knowledge_assistant.shared.errors import ApiError

logger = logging.getLogger(__name__)

ZIP = b"PK\x03\x04"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# The leading bytes per extension, where a CSV has none and is checked when it is read.
SIGNATURES = {
    "pdf": b"%PDF",
    "docx": ZIP,
    "xlsx": ZIP,
    "pptx": ZIP,
    "doc": OLE,
    "xls": OLE,
    "ppt": OLE,
    "csv": b"",
}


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


def check_format(filename: str, data: bytes) -> str:
    """Returns the format when the extension is accepted and the content matches it."""
    extension = PurePath(filename).suffix.lower().lstrip(".")
    if extension not in SIGNATURES:
        raise _unsupported(
            "Only PDF, Word, Excel, PowerPoint and CSV files are accepted. "
            "Save the file as a PDF and upload that."
        )
    if not data:
        raise ApiError(422, "EMPTY_DOCUMENT", "The file is empty.")
    if not data.startswith(SIGNATURES[extension]):
        raise _unsupported(
            f"This isn't a readable .{extension} file. Remove its password if it has one, "
            f"or save it as .{extension} again."
        )
    return extension


def _unsupported(message: str) -> ApiError:
    return ApiError(415, "UNSUPPORTED_FILE_TYPE", message, {"allowed": list(SIGNATURES)})


async def to_pdf(filename: str, file_format: str, data: bytes) -> bytes:
    if file_format == "pdf":
        return data
    try:
        return await convert_to_pdf(filename, data)
    except httpx.HTTPError as exc:
        logger.warning("Conversion failed for %s: %s", filename, exc)
        message = "The file couldn't be converted to PDF. Remove its password if it has one."
        raise ApiError(422, "CONVERSION_FAILED", message) from exc


def page_count(pdf: bytes) -> int:
    try:
        pages = len(PdfReader(io.BytesIO(pdf)).pages)
    except FileNotDecryptedError as exc:
        message = "The PDF has a password. Remove it and upload the file again."
        raise ApiError(422, "CONVERSION_FAILED", message) from exc
    # A damaged PDF can break the parser anywhere.
    except Exception as exc:
        message = "The PDF is damaged and can't be read. Save it again and upload that."
        raise ApiError(422, "CONVERSION_FAILED", message) from exc
    if pages == 0:
        raise ApiError(422, "EMPTY_DOCUMENT", "The document has no pages.")
    return pages
