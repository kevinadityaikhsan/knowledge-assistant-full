import json
import re
from pathlib import Path

from knowledge_assistant.indexing.structure import (
    PASSAGE_CHARS,
    blocks,
    bodies,
    document_passages,
    sections,
)

SAMPLES = json.loads((Path(__file__).parent / "data/ocr_samples.json").read_text(encoding="utf-8"))
ATTENDANCE = SAMPLES["School attendance responsibilities pp. 3-5"]
ABSENCE = SAMPLES["Pupil absence pp. 4-6"]
FIRST_AID = SAMPLES["First aid at work pp. 1-8"]


def test_a_sentence_cut_by_a_page_joins_and_cites_both_pages() -> None:
    _, found = document_passages(bodies(ATTENDANCE))
    joined = next(p for p in found if "early help assessment. In some" in p["text"])
    assert (joined["page_start"], joined["page_end"]) == (1, 2)
    start = joined["text"].index("assessment. In some")
    assert [start, 2] in joined["page_offsets"]
    # The page's footnote follows the joined paragraph instead of splitting it.
    assert joined["text"].index("1 It is issued under") > start


def test_page_numbers_leave_the_text() -> None:
    assert all(page.rstrip()[-1].isdigit() for page in ATTENDANCE + ABSENCE)
    _, found = document_passages(bodies(ATTENDANCE + ABSENCE))
    assert not any(p["text"].rstrip().endswith(("\n3", "\n4", "\n5", "\n6")) for p in found)


def test_headings_nest_by_their_markup_level() -> None:
    page = "# A\n\nText.\n\n### B\n\nText.\n\n## C\n\nText.\n\n# D\n\nText."
    assert [s.path for s in sections(blocks([page]))] == [["A"], ["A", "B"], ["A", "C"], ["D"]]


def test_small_sections_of_one_parent_share_a_passage_with_their_headings() -> None:
    page = (
        "## Reasons\n\nThree reasons.\n\n### Illness\n\nThe most common.\n\n"
        f"### Holiday\n\nTaken in term.\n\n## Totals\n\n{'Days were missed. ' * 120}"
    )
    _, found = document_passages([page])
    grouped = next(p for p in found if "**Illness**" in p["text"])
    assert grouped["path"] == ["Reasons"] and "**Holiday**" in grouped["text"]
    assert "Days were missed" not in grouped["text"]
    assert all(len(p["text"]) <= PASSAGE_CHARS for p in found)


def test_furniture_repeated_at_page_edges_is_removed_and_kept_inside() -> None:
    pages = [
        f"Department for Education\n\n# Part {n}\n\nText {n}.\n\nPage {n} of 3" for n in (1, 2, 3)
    ]
    pages[1] += "\n\nDepartment for Education\n\nClosing line two."
    _, found = document_passages(bodies(pages))
    text = "\n".join(p["text"] for p in found)
    assert "Page 1 of 3" not in text and text.count("Department for Education") == 1


def test_furniture_is_found_however_its_transcription_varies() -> None:
    headers = [
        "# Acme Safety Board",
        "Acme Safety Board",
        "Acme Safety\nBoard",
        "*Acme Safety Board*",
    ]
    footers = ["Guide – Page {n} of 4", "Guide | Page {n} of 4", "Guide\nPage {n} of 4", "*Guide*"]
    pages = [
        f"{head}\n\n## Part {n}\n\nRule {n} applies.\n\n{foot.format(n=n)}"
        for n, (head, foot) in enumerate(zip(headers, footers, strict=True), start=1)
    ]
    found, passages = document_passages(bodies(pages))
    assert [s.path for s in found] == [[f"Part {n}"] for n in range(1, 5)]
    text = "\n".join(p["text"] for p in passages)
    assert "Acme" not in text and "Guide" not in text and "Page" not in text


def test_a_page_number_fused_to_the_last_line_leaves_it_and_its_text_stays() -> None:
    last = FIRST_AID[-1].splitlines()[-1]
    assert "INDG214(rev2)" in last and last.endswith("Page 8 of 8")
    _, found = document_passages(bodies(FIRST_AID))
    text = "\n".join(p["text"] for p in found)
    assert text.endswith("INDG214(rev2)") and "of 8" not in text
    # The header opening pages 2 to 8 leaves, and the two mentions in the body text stay.
    assert len(re.findall(r"Health and Safety\s+Executive", text)) == 2
    assert [p["path"][-1] for p in found if p["path"]][-1] == "Further information"


def test_a_table_continued_on_the_next_page_joins_and_a_new_table_does_not() -> None:
    head = "| Area | Pupils |\n|---|---|"
    pages = [
        f"# Counts\n\n{head}\n| Leeds | 5 |",
        f"{head}\n| York | 3 |",
        "| Region | Staff |\n|---|---|\n| North | 9 |",
    ]
    found = blocks(pages)
    tables = [b for b in found if b.kind == "table"]
    assert len(tables) == 2 and "York" in tables[0].text and tables[0].text.count("| Area |") == 1
    assert (tables[0].page_start, tables[0].page_end) == (1, 2)


def test_a_long_table_splits_by_rows_with_its_header_and_pages() -> None:
    head = "| Item | Rule |\n|---|---|"
    rows = [f"| Item {n} | {'x' * 120} |" for n in range(30)]
    pages = [f"# Rules\n\n{head}\n" + "\n".join(rows[:15]), "\n".join(rows[15:])]
    _, found = document_passages(pages)
    assert len(found) > 1 and all(p["text"].startswith(head) for p in found)
    assert found[0]["page_start"] == 1 and found[-1]["page_end"] == 2


def test_every_part_of_a_long_table_carries_the_label_of_its_rows() -> None:
    head = "| Item | Rule |\n|---|---|"
    groups = [
        [f"| **Group {g}** | |", *(f"| Item {g}-{n} | {'x' * 380} |" for n in range(5))]
        for g in range(6)
    ]
    rows = [row for group in groups for row in group]
    pages = [f"# Rules\n\n{head}\n" + "\n".join(rows[:17]), "\n".join(rows[17:])]
    _, found = document_passages(pages)
    items = []
    for passage in found:
        label = ""
        for line in passage["text"].removeprefix(head).strip().splitlines():
            if line.startswith("| **Group"):
                label = line[len("| **Group ")]
            else:
                assert line.startswith(f"| Item {label}-")
                items.append(line)
        assert not line.startswith("| **Group")
    assert items == [row for row in rows if row.startswith("| Item")]


def test_blank_form_fields_are_rows_of_a_long_table_and_not_labels() -> None:
    rows = [f"| Field {n} {'x' * 120} | |" for n in range(40)]
    _, found = document_passages(["# Form\n\n| Field | Answer |\n|---|---|\n" + "\n".join(rows)])
    assert len(found) > 1
    assert [r for p in found for r in p["text"].splitlines()[2:]] == rows


def test_a_long_paragraph_splits_after_sentences() -> None:
    pages = [" ".join(f"Sentence number {n} states a rule." for n in range(200))]
    _, found = document_passages(pages)
    assert len(found) > 1 and all(p["text"].endswith(".") for p in found)


def test_a_document_without_headings_is_one_untitled_section() -> None:
    found, _ = document_passages(["Plain text on page one.", "and more on page two."])
    assert [s.path for s in found] == [[]]


def test_a_heading_after_a_divider_stays_a_heading() -> None:
    found = blocks(["Intro text.\n\n---\n\n# Next part\n\n1 A real note."])
    assert [(b.kind, b.text[:9]) for b in found] == [
        ("text", "Intro tex"),
        ("heading", "Next part"),
        ("footnote", "1 A real "),
    ]


def test_text_before_the_first_heading_is_a_passage_of_its_own() -> None:
    page = "Department for Education\n\n# Guide\n\n## Part one\n\nShort.\n\n## Part two\n\nMore."
    _, found = document_passages([page])
    assert [(p["path"], p["text"]) for p in found][0] == ([], "Department for Education")
    assert found[1]["path"] == ["Guide"] and "**Part two**" in found[1]["text"]
