"""Text split into sentences by the Unicode rules, with what holds no word kept beside them."""

from knowledge_assistant.shared.sentences import lines, sentences, worded


def test_footnotes_in_a_row_are_each_a_sentence() -> None:
    text = "¹ Estimates from the survey. ² Reports under RIDDOR. ³ Counts from death certificates."
    assert sentences(text) == [
        "¹ Estimates from the survey.",
        "² Reports under RIDDOR.",
        "³ Counts from death certificates.",
    ]


def test_a_label_mark_or_number_without_a_word_stays_with_its_sentence() -> None:
    text = "**69.** Consent is not required.¹ Staff decide.<sup>2</sup> Pupils eat first. 22"
    assert sentences(text) == [
        "**69.** Consent is not required.¹",
        "Staff decide.<sup>2</sup>",
        "Pupils eat first. 22",
    ]


def test_emphasis_closes_the_sentence_it_follows() -> None:
    text = "**Who must report?** The employer must. *Keep a record.* Then file it."
    assert sentences(text) == [
        "**Who must report?**",
        "The employer must.",
        "*Keep a record.*",
        "Then file it.",
    ]


def test_an_abbreviation_before_a_lowercase_word_ends_no_sentence() -> None:
    text = "Use PPE, e.g. gloves and goggles. Check them daily."
    assert sentences(text) == ["Use PPE, e.g. gloves and goggles.", "Check them daily."]


def test_a_number_sign_before_a_number_or_code_ends_no_sentence() -> None:
    text = (
        "Sesuai UU No. 1 Tahun 1970 tentang Keselamatan Kerja, pengusaha wajib melapor. "
        "Formulir dalam Peraturan Menteri No. PER.04/MEN/1993 dinyatakan tidak berlaku."
    )
    assert sentences(text) == [
        "Sesuai UU No. 1 Tahun 1970 tentang Keselamatan Kerja, pengusaha wajib melapor.",
        "Formulir dalam Peraturan Menteri No. PER.04/MEN/1993 dinyatakan tidak berlaku.",
    ]


def test_a_number_sign_before_a_word_or_a_footnote_ends_its_sentence() -> None:
    text = "Is a report needed? No. The employer keeps a record. The answer was No.² Days rose."
    assert sentences(text) == [
        "Is a report needed?",
        "No.",
        "The employer keeps a record.",
        "The answer was No.²",
        "Days rose.",
    ]


def test_a_title_before_a_name_ends_no_sentence() -> None:
    text = "Ditetapkan oleh Drs. Abdul Latief. Salinan dikirim ke Dr. Siti."
    assert sentences(text) == ["Ditetapkan oleh Drs. Abdul Latief.", "Salinan dikirim ke Dr. Siti."]


def test_a_sentence_ends_after_its_closing_bracket_or_quote() -> None:
    text = "Report it (see regulation 4.) The duty holder decides. The sign reads “Stop.” Wait."
    assert sentences(text) == [
        "Report it (see regulation 4.)",
        "The duty holder decides.",
        "The sign reads “Stop.”",
        "Wait.",
    ]


def test_sentences_end_in_any_script() -> None:
    assert sentences("The rate fell 12%. Éléments are listed.") == [
        "The rate fell 12%.",
        "Éléments are listed.",
    ]
    assert sentences("労働者は報告する。雇用者は記録する。") == [
        "労働者は報告する。",
        "雇用者は記録する。",
    ]


def test_characters_beyond_the_basic_plane_keep_the_sentences_whole() -> None:
    assert sentences("Wear gloves 🧤. Wash hands 👐🏽 now. Done.") == [
        "Wear gloves 🧤.",
        "Wash hands 👐🏽 now.",
        "Done.",
    ]


def test_a_word_is_two_letters_in_a_row_in_any_script() -> None:
    assert [worded(text) for text in ("²²", "12.5", "किया", "雇用", "a1")] == [
        False,
        False,
        True,
        True,
        False,
    ]


def test_a_bold_paragraph_number_starts_its_own_line() -> None:
    assert lines("Staff decide\nthe time.\n**70.** Pupils may eat.") == [
        "Staff decide the time.",
        "**70.** Pupils may eat.",
    ]
