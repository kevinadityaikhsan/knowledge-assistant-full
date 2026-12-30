import io

import httpx
import pytest
from pypdf import PdfWriter

from knowledge_assistant.clients import gotenberg
from knowledge_assistant.documents.conversion import (
    check_format,
    clean_filename,
    filename_key,
    page_count,
)
from knowledge_assistant.shared.errors import ApiError


@pytest.mark.parametrize(
    ("filename", "data", "expected"),
    [
        ("policy.pdf", b"%PDF-1.7\n...", "pdf"),
        ("Form.DOCX", b"PK\x03\x04rest", "docx"),
        ("legacy.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "xls"),
        ("Policy.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "doc"),
        ("budget.csv", b"name,amount\nTiket,100\n", "csv"),
    ],
)
def test_accepted_formats(filename: str, data: bytes, expected: str) -> None:
    assert check_format(filename, data) == expected


@pytest.mark.parametrize(
    ("filename", "data", "reason"),
    [
        ("renamed.pdf", b"PK\x03\x04rest", "isn't a readable .pdf file"),
        # Office saves a .docx with a password in the container of an old Office file.
        ("locked.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "Remove its password"),
        ("scan.jpg", b"\xff\xd8\xffrest", "Save the file as a PDF"),
        ("no-extension", b"%PDF-1.7", "Save the file as a PDF"),
    ],
)
def test_a_refused_file_says_what_to_do(filename: str, data: bytes, reason: str) -> None:
    with pytest.raises(ApiError, match=reason) as caught:
        check_format(filename, data)
    assert caught.value.code == "UNSUPPORTED_FILE_TYPE"


def test_filename_key_ignores_extension_case_and_spacing() -> None:
    assert filename_key("Reimbursement  Policy.DOCX") == filename_key("reimbursement policy.pdf")


@pytest.mark.parametrize(
    ("raw", "clean"),
    [("../../etc/passwd", "passwd"), ("C:\\Users\\me\\Policy.pdf", "Policy.pdf"), ("", "document")],
)
def test_clean_filename_keeps_only_the_base_name(raw: str, clean: str) -> None:
    assert clean_filename(raw) == clean


def test_a_long_filename_keeps_its_extension() -> None:
    cleaned = clean_filename("a" * 220 + ".pdf")
    assert len(cleaned) == 200 and cleaned.endswith(".pdf")
    assert check_format(cleaned, b"%PDF-1.7 fixture") == "pdf"


def test_a_pdf_without_pages_is_refused() -> None:
    from io import BytesIO

    from pypdf import PdfWriter

    empty = BytesIO()
    PdfWriter().write(empty)
    with pytest.raises(ApiError) as refused:
        page_count(empty.getvalue())
    assert refused.value.code == "EMPTY_DOCUMENT"


def test_a_locked_pdf_and_an_empty_file_say_what_is_wrong() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.encrypt("secret", algorithm="RC4-128")
    locked = io.BytesIO()
    writer.write(locked)
    with pytest.raises(ApiError, match="has a password"):
        page_count(locked.getvalue())
    with pytest.raises(ApiError, match="file is empty"):
        check_format("Policy.pdf", b"")


async def test_a_form_in_word_is_converted_with_its_answers_as_print(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[bytes] = []

    async def convert(request: httpx.Request) -> httpx.Response:
        asked.append(await request.aread())
        return httpx.Response(200, content=b"%PDF")

    client = httpx.AsyncClient(transport=httpx.MockTransport(convert))
    monkeypatch.setattr(gotenberg.httpx, "AsyncClient", lambda **_: client)
    assert await gotenberg.convert_to_pdf("Form.docx", b"word") == b"%PDF"
    # A field would cut an answer longer than its line, and hide it from the page's own text.
    assert b'name="exportFormFields"\r\n\r\nfalse\r\n' in asked[0] and b"word" in asked[0]
