# /// script
# requires-python = ">=3.13"
# dependencies = ["python-docx==1.2.0", "python-pptx==1.0.2", "openpyxl==3.1.5", "fpdf2==2.8.9"]
# ///
"""Builds the sample documents in evaluation/documents from the Markdown-like sources below.

Pages are separated by `---`. A page holds `#` titles, `##` headings, paragraphs, `-` bullets and
`|` table rows. Each source page becomes one PDF page after conversion.

Run: uv run evaluation/build_documents.py
"""

from pathlib import Path

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo
from pptx import Presentation
from pptx.util import Inches as SlideInches
from pptx.util import Pt as SlidePt

OUT = Path(__file__).parent / "documents"
SYNTHETIC = "Synthetic document for Knowledge Assistant demonstrations."

TRAVEL = """
# Travel and Expense Policy
## 1. Purpose and scope
This policy applies to all permanent and contract employees who travel for work.

Every business trip is approved in the travel portal before booking: at least 5 working days
before departure for domestic trips and 10 working days before departure for international trips.
---
## 2. Daily allowance and hotel caps
The daily allowance covers meals and local transport. Hotel caps apply per night.

| Grade | Domestic allowance (IDR/day) | International allowance (USD/day) | Hotel cap (IDR/night)
| Staff | 350,000 | 50 | 900,000
| Supervisor | 450,000 | 65 | 1,100,000
| Manager | 600,000 | 80 | 1,500,000
| Director | 850,000 | 110 | 2,500,000
---
## 3. Expense claims and approval
Claims are submitted with the Expense Claim Form (EC-01) within 14 calendar days after
returning. Every item above IDR 100,000 needs its original receipt.

Approval depends on the claim total: up to IDR 5,000,000 by the line manager; from
IDR 5,000,001 to IDR 25,000,000 by the Finance Manager; above IDR 25,000,000 by the Chief
Financial Officer.

Claims approved by the 20th of the month are paid with that month's payroll.
---
## 4. Transport
Flights shorter than 6 hours are booked in economy class for every grade. Directors fly business
class on flights of 6 hours or longer.

Use of a private car is reimbursed at IDR 3,500 per kilometre. Airport parking is reimbursed for
up to 3 days per trip.
"""

PETTY_CASH = """
# Petty Cash Procedure
## 1. Fund and custodian
Each department may hold a petty cash fund of IDR 10,000,000. The department head appoints one
custodian, who keeps the cash in a locked box and records every payment.
---
## 2. Spending rules
A single petty cash payment may not exceed IDR 1,000,000. Petty cash is never used for salary
advances or personal loans. Every payment needs a receipt and a Petty Cash Voucher (form PC-01)
signed by the person receiving the money.
---
## 3. Reconciliation and replenishment
The custodian reconciles the fund every month by the 5th working day. When the balance falls
below IDR 3,000,000, the custodian requests a top-up with form PC-02.

Finance audits every fund once per quarter. A difference above IDR 200,000 is reported to the
Finance Manager within 1 working day.
"""

LEAVE = """
# Leave Policy
## 1. Annual leave
Employees receive 12 working days of annual leave per year, available after the 3-month
probation period. Leave of 3 days or more is requested in the HR portal at least 7 days in
advance.
---
## 2. Carry-over
Up to 5 unused annual leave days carry over to the next year and must be taken by March 31.
Days beyond that expire. Unused leave is paid out only when an employee resigns.
---
## 3. Sick leave
Sick leave is paid. Employees notify their manager before 09:00 on the first day of absence. A
doctor's certificate is required for absences longer than 2 consecutive days.
---
## 4. Special leave
Paid special leave: marriage 3 days; birth of a child (paternity leave) 5 days; maternity leave
3 months; death of an immediate family member 2 days.
"""

ONBOARDING = """
# Employee Onboarding Guide
- Human Resources
- For new employees and their managers
---
## Your first day
- Arrive at reception at 08:30
- Collect your ID badge from Security
- Pick up your laptop at the IT desk at 09:00
---
## Buddy program
- Every new employee is paired with a buddy for the first 30 days
- Buddies meet the new employee once a week
---
## Mandatory training
- Information Security Awareness: complete within 14 days of joining
- Code of Conduct: complete within 30 days of joining
- Completion is tracked in the learning portal
---
## Probation
- Probation lasts 3 months
- Your manager holds a review meeting in week 12
- HR sends a confirmation letter after a successful review
---
## Payroll and benefits
- Salaries are paid on the 25th of each month
- Payroll changes must reach HR by the 20th
- Health insurance enrolment is completed in the first month
"""

REMOTE_WORK = """
# Remote Work Policy
## 1. Remote work arrangements
Permanent employees may work from home for up to 2 days per week with their direct supervisor's
approval. Submit requests in the Human Resources portal (HR portal) at least one working day
in advance.

Employees must be reachable during core working hours from 10:00 to 15:00 WIB.
---
## 2. Allowance and security
Employees who work remotely for at least 4 days in a month receive an internet allowance of
IDR 200,000 per month.

Office equipment may be taken home only with the Asset Loan Form (FA-03). Company data may be
accessed only through the VPN.
"""

BRAND = """
# Brand Guidelines
## 1. Logo
Keep clear space around the logo equal to the height of the logo symbol. The minimum logo width
is 24 px on screen and 10 mm in print. The logo is never rotated, stretched or recoloured.
---
## 2. Colours
The primary colour is Ocean Blue, #1F4E79. Secondary colours are Sand, #E9D8A6, and Coral,
#EE6C4D. Text on Ocean Blue is always white. Text and background keep a contrast ratio of at
least 4.5:1.
---
## 3. Typography
Digital media use Inter, with headings in weight 600. Print body text uses Source Serif 4. The
minimum body text size is 16 px on screen and 10 pt in print.
---
## 4. Tone of voice
We write clearly, warmly and confidently, and address readers as you. Headlines have at most 8
words. A piece uses at most one exclamation mark.
"""

SOCIAL = """
## Posting schedule
| Platform | Posts per week | Best time (WIB) | Owner
| Instagram | 4 | 19:00 | Content Lead
| LinkedIn | 3 | 08:00 | Communications Manager
| TikTok | 5 | 20:00 | Social Media Specialist
| X | 7 | 12:00 | Social Media Specialist
---
## Approval
| Content type | Approver | Turnaround
| Regular post | Content Lead | 1 working day
| Paid campaign | Marketing Manager | 3 working days
| Crisis response | Head of Communications | 2 hours
| Partnership announcement | Legal and Marketing Manager | 5 working days
---
## Response times
| Channel | First response target
| Instagram direct messages | 4 hours
| LinkedIn comments | 1 working day
| X mentions | 2 hours
| Complaints on any channel | 1 hour
"""

Block = tuple[str, str | list]


def parse(source: str) -> list[list[Block]]:
    """Pages of blocks: title, heading or paragraph text; bullet items or table rows."""
    pages = []
    for page in source.strip().split("\n---\n"):
        blocks: list[Block] = []
        paragraph: list[str] = []
        for line in [*page.splitlines(), ""]:
            if paragraph and (not line.strip() or line[:2] in ("# ", "##", "- ", "| ")):
                blocks.append(("paragraph", " ".join(paragraph)))
                paragraph = []
            if line.startswith("# "):
                blocks.append(("title", line[2:]))
            elif line.startswith("## "):
                blocks.append(("heading", line[3:]))
            elif line.startswith(("- ", "| ")):
                kind = "bullets" if line.startswith("- ") else "table"
                item = line[2:] if kind == "bullets" else [c.strip() for c in line[2:].split("|")]
                if blocks and blocks[-1][0] == kind:
                    blocks[-1][1].append(item)
                else:
                    blocks.append((kind, [item]))
            elif line.strip():
                paragraph.append(line.strip())
        pages.append(blocks)
    return pages


def to_docx(source: str, path: Path) -> None:
    document = Document()
    section = document.sections[0]
    section.top_margin = section.bottom_margin = Inches(0.7)
    section.left_margin = section.right_margin = Inches(0.7)
    document.styles["Normal"].font.name = "Calibri"
    document.styles["Normal"].font.color.rgb = RGBColor(0, 0, 0)
    document.styles["Title"].font.color.rgb = RGBColor(0, 0, 0)
    document.styles["Heading 1"].font.color.rgb = RGBColor(0, 0, 0)
    document.styles["Normal"].font.size = Pt(11)
    footer = section.footer.paragraphs[0]
    footer.text = SYNTHETIC
    footer.style = document.styles["Caption"]
    footer.runs[0].font.size = Pt(8)
    for number, page in enumerate(parse(source)):
        if number:
            document.add_page_break()
        for kind, value in page:
            if kind in ("title", "heading"):
                document.add_heading(value, level=0 if kind == "title" else 1)
            elif kind == "paragraph":
                document.add_paragraph(value)
            elif kind == "bullets":
                for item in value:
                    document.add_paragraph(item, style="List Bullet")
            else:
                table = document.add_table(rows=len(value), cols=len(value[0]), style="Table Grid")
                for row, cells in zip(table.rows, value, strict=True):
                    for cell, text in zip(row.cells, cells, strict=True):
                        cell.text = text
    document.save(path)


def to_pdf(source: str, path: Path) -> None:
    pdf = FPDF(format="A4")
    pdf.set_margins(20, 20, 20)
    styles = {"title": ("B", 20, 10), "heading": ("B", 14, 8), "paragraph": ("", 11, 6)}
    for page in parse(source):
        pdf.add_page()
        for kind, value in page:
            if kind in styles:
                weight, size, height = styles[kind]
                pdf.set_font("Helvetica", weight, size)
                pdf.multi_cell(0, height, value)
                pdf.set_x(pdf.l_margin)
                pdf.ln(3)
            elif kind == "bullets":
                pdf.set_font("Helvetica", "", 11)
                for item in value:
                    pdf.multi_cell(0, 6, f"- {item}")
                    pdf.set_x(pdf.l_margin)
            else:
                pdf.set_font("Helvetica", "", 10)
                with pdf.table() as table:
                    for cells in value:
                        row = table.row()
                        for text in cells:
                            row.cell(text)
        pdf.set_auto_page_break(False)
        pdf.set_y(-15)
        pdf.set_font("Helvetica", "", 8)
        pdf.cell(0, 5, SYNTHETIC)
        pdf.set_auto_page_break(True, margin=20)
    pdf.output(str(path))


def to_pptx(source: str, path: Path) -> None:
    deck = Presentation()
    for number, page in enumerate(parse(source)):
        slide = deck.slides.add_slide(deck.slide_layouts[0 if number == 0 else 1])
        texts = dict(page)
        slide.shapes.title.text = texts.get("title") or texts["heading"]
        bullets = texts.get("bullets", [])
        body = slide.placeholders[1].text_frame
        body.text = bullets[0] if bullets else ""
        for item in bullets[1:]:
            body.add_paragraph().text = item
        footer = slide.shapes.add_textbox(
            SlideInches(0.5), SlideInches(7.0), SlideInches(9), SlideInches(0.25)
        )
        footer.text_frame.text = SYNTHETIC
        footer.text_frame.paragraphs[0].font.size = SlidePt(9)
    deck.save(path)


def to_xlsx(source: str, path: Path) -> None:
    book = Workbook()
    book.remove(book.active)
    for number, page in enumerate(parse(source), start=1):
        texts = dict(page)
        sheet = book.create_sheet(texts["heading"])
        for cells in texts["table"]:
            sheet.append([int(text) if text.isdigit() else text for text in cells])
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="172554")
            cell.fill = PatternFill("solid", fgColor="E7EEF5")
        table = Table(displayName=f"Playbook{number}", ref=sheet.dimensions)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        sheet.add_table(table)
        for column in sheet.columns:
            width = min(40, max(len(str(cell.value)) for cell in column) + 4)
            sheet.column_dimensions[column[0].column_letter].width = width
        for row in sheet:
            sheet.row_dimensions[row[0].row].height = 34
            for cell in row:
                cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.cell(sheet.max_row + 2, 1, SYNTHETIC).font = Font(size=9, italic=True)
        sheet.freeze_panes = "A2"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
        sheet.page_setup.fitToWidth = sheet.page_setup.fitToHeight = 1
        sheet.print_area = sheet.dimensions
    book.save(path)


DOCUMENTS = [
    ("finance/Travel and Expense Policy.docx", TRAVEL, to_docx),
    ("finance/Petty Cash Procedure.pdf", PETTY_CASH, to_pdf),
    ("hr/Leave Policy.pdf", LEAVE, to_pdf),
    ("hr/Employee Onboarding Guide.pptx", ONBOARDING, to_pptx),
    ("hr/Remote Work Policy.docx", REMOTE_WORK, to_docx),
    ("marketing/Brand Guidelines.pdf", BRAND, to_pdf),
    ("marketing/Social Media Playbook.xlsx", SOCIAL, to_xlsx),
]


def main() -> None:
    for name, source, render in DOCUMENTS:
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        render(source, path)
        print(f"{name}: {len(parse(source))} pages, {path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
