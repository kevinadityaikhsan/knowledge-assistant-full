"""Word documents with tracked changes, which upload refuses since a preview shows both texts."""

import io
import re
import zipfile
import zlib

from defusedxml.ElementTree import iterparse

from knowledge_assistant.documents import packages
from knowledge_assistant.shared.errors import ApiError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Insertions, deletions and moves of text, and inserted or deleted table cells.
REVISIONS = {W + name for name in ("ins", "del", "moveFrom", "moveTo", "cellIns", "cellDel")}
PARTS = re.compile(r"word/(document\d*|header\d*|footer\d*|footnotes|endnotes)\.xml", re.I)


def _revised(archive: zipfile.ZipFile, name: str) -> bool:
    with archive.open(name) as part:
        for _, element in iterparse(part, events=("end",)):
            if element.tag in REVISIONS:
                return True
            # Each finished element is released, so a large part streams in bounded memory.
            element.clear()
    return False


def check(data: bytes) -> None:
    """Refuses a .docx whose body, headers, footers or notes hold tracked changes."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if found := packages.problem(archive):
                raise ApiError(422, "DOCUMENT_INVALID", f"The file {found}.")
            revised = [name for name in dict.fromkeys(archive.namelist()) if PARTS.fullmatch(name)]
            revised = [name for name in revised if _revised(archive, name)]
    except (
        zipfile.BadZipFile,
        RuntimeError,
        NotImplementedError,
        zlib.error,
        ValueError,
        SyntaxError,
    ) as error:
        raise ApiError(422, "DOCUMENT_INVALID", "The Word document could not be read.") from error
    if revised:
        raise ApiError(
            422,
            "DOCUMENT_HAS_REVISIONS",
            "The Word document has tracked changes. Accept or reject them in Word, then upload "
            "it again.",
            {"parts": revised},
        )
