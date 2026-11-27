"""Word documents with tracked changes are refused at upload, before conversion."""

import io
import zipfile
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from fastapi import UploadFile

from knowledge_assistant.documents import packages, revisions, router
from knowledge_assistant.shared.errors import ApiError

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CLEAN = f"<w:document {NS}><w:body><w:p><w:r><w:t>Pupils.</w:t></w:r></w:p></w:body></w:document>"


def docx(**parts: str) -> bytes:
    """A Word package holding a clean body unless a part replaces it."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        for name, xml in {"document": CLEAN, **parts}.items():
            archive.writestr(f"word/{name}.xml", xml)
    return data.getvalue()


def revised(tag: str, root: str = "w:document") -> str:
    return f"<{root} {NS}><w:p><w:{tag}><w:r><w:t>shall</w:t></w:r></w:{tag}></w:p></{root}>"


def test_a_document_without_tracked_changes_passes() -> None:
    comment = f'<w:comments {NS}><w:comment w:id="1"><w:p/></w:comment></w:comments>'
    formatting = f"<w:hdr {NS}><w:p><w:pPr><w:pPrChange/></w:pPr></w:p></w:hdr>"
    revisions.check(docx(comments=comment, header1=formatting))


@pytest.mark.parametrize(
    ("part", "xml"),
    [
        ("document", revised("del")),
        ("document", revised("ins")),
        ("document", revised("moveFrom")),
        ("header2", revised("moveTo", "w:hdr")),
        ("footer1", revised("ins", "w:ftr")),
        ("footnotes", revised("del", "w:footnotes")),
        ("endnotes", revised("ins", "w:endnotes")),
        ("document", f"<w:document {NS}><w:tc><w:tcPr><w:cellDel/></w:tcPr></w:tc></w:document>"),
    ],
)
def test_tracked_changes_in_the_body_headers_footers_or_notes_are_refused(
    part: str, xml: str
) -> None:
    with pytest.raises(ApiError, match="tracked changes") as refused:
        revisions.check(docx(**{part: xml}))
    assert refused.value.status == 422 and refused.value.details == {"parts": [f"word/{part}.xml"]}


def test_unreadable_oversized_or_unusually_compressed_packages_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ApiError, match="could not be read"):
        revisions.check(docx(document="<w:document"))
    with pytest.raises(ApiError, match="could not be read"):
        revisions.check(b"PK\x03\x04 not a package")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_BZIP2) as archive:
        archive.writestr("word/document.xml", CLEAN)
    with pytest.raises(ApiError, match="unsupported ZIP compression"):
        revisions.check(data.getvalue())
    monkeypatch.setattr(packages, "MAX_EXPANDED_BYTES", 10)
    with pytest.raises(ApiError, match="128 MiB"):
        revisions.check(docx())


async def test_an_upload_with_tracked_changes_is_refused_before_conversion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    convert = AsyncMock()
    monkeypatch.setattr(router, "require_space", AsyncMock())
    monkeypatch.setattr(router, "to_pdf", convert)
    with pytest.raises(ApiError, match="Accept or reject them in Word"):
        await router.upload(
            {"_id": ObjectId(), "role": "admin", "name": "Admin"},
            UploadFile(filename="Policy.docx", file=io.BytesIO(docx(document=revised("del")))),
            "school",
        )
    convert.assert_not_awaited()


@pytest.mark.parametrize("name", ["document2", "Document"])
def test_tracked_changes_in_any_body_part_name_are_refused(name: str) -> None:
    with pytest.raises(ApiError, match="tracked changes"):
        revisions.check(docx(**{name: revised("ins")}))


def test_an_encrypted_part_is_an_unreadable_document_not_a_server_error() -> None:
    package = bytearray(docx())
    # The encryption flag is bit 0 of each local header and each central directory entry.
    for signature, offset in ((b"PK", 6), (b"PK", 8)):
        at = package.find(signature)
        while at >= 0:
            package[at + offset] |= 0x1
            at = package.find(signature, at + 1)
    with pytest.raises(ApiError, match="could not be read"):
        revisions.check(bytes(package))
