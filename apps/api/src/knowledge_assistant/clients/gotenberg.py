"""Client for Gotenberg, which converts Office files and images to PDF with LibreOffice."""

import httpx

from knowledge_assistant.settings import settings


async def convert_to_pdf(filename: str, data: bytes, *, one_page_per_sheet: bool = False) -> bytes:
    # Each spreadsheet sheet becomes one page, with its rows whole.
    form = {"singlePageSheets": "true"} if one_page_per_sheet else {}
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            f"{settings.gotenberg_url}/forms/libreoffice/convert",
            files={"files": (filename, data)},
            data=form,
        )
    response.raise_for_status()
    return response.content
