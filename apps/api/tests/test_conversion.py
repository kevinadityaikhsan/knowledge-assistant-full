import io

import pytest
from pypdf import PdfWriter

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
        ("scan.JPG", b"\xff\xd8\xffrest", "jpg"),
        ("budget.csv", b"name,amount\nTiket,100\n", "csv"),
    ],
)
def test_accepted_formats(filename: str, data: bytes, expected: str) -> None:
    assert check_format(filename, data) == expected


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("renamed.pdf", b"PK\x03\x04rest"),
        ("binary.csv", b"a,b\x00\x01"),
        ("script.exe", b"MZ\x90\x00"),
        ("no-extension", b"%PDF-1.7"),
    ],
)
def test_rejected_files(filename: str, data: bytes) -> None:
    with pytest.raises(ApiError) as caught:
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
