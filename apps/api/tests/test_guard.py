import pytest

from knowledge_assistant.chatrooms.guard import MAX_CHARS, UNCLEAR_REPLY, format_problem


@pytest.mark.parametrize("text", ["", "   ", "???!!!", "a" * (MAX_CHARS + 1)])
def test_unclear_messages_get_the_canned_reply(text: str) -> None:
    assert format_problem(text) == UNCLEAR_REPLY


@pytest.mark.parametrize("text", ["What is the claim deadline?", "Cuti tahunan berapa hari?"])
def test_clear_questions_pass(text: str) -> None:
    assert format_problem(text) is None
