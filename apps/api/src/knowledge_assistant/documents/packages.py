"""Office files as ZIP packages, checked before any of their parts are parsed."""

import zipfile

MAX_EXPANDED_BYTES = 128 * 1024 * 1024


def problem(archive: zipfile.ZipFile) -> str | None:
    """Why a package is refused before parsing, completing "The file ...", or None."""
    if any(
        item.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
        for item in archive.infolist()
    ):
        return "uses unsupported ZIP compression"
    if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED_BYTES:
        return "exceeds 128 MiB once expanded"
    return None
