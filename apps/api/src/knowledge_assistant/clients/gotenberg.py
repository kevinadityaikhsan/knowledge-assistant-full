"""Client for Gotenberg, which converts Word and PowerPoint files to PDF with LibreOffice."""

import httpx

from knowledge_assistant.settings import settings


async def convert_to_pdf(filename: str, data: bytes) -> bytes:
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            f"{settings.gotenberg_url}/forms/libreoffice/convert",
            files={"files": (filename, data)},
            # A form's answers become text of the page, as a field cuts one longer than its line.
            data={"exportFormFields": "false"},
        )
    response.raise_for_status()
    return response.content
