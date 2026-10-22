from app.speech_text import SentenceBuffer, sentences_from_chunks


def test_buffer_releases_sentences_only_when_complete() -> None:
    buf = SentenceBuffer()
    assert buf.feed("Good evening, sir") == []
    assert buf.feed(".") == []  # no whitespace after "." yet: could be "3.5" or "e.g."
    assert buf.feed(" How may I") == ["Good evening, sir."]
    assert buf.feed(" help?") == []
    assert buf.flush() == "How may I help?"


def test_short_sentences_are_merged() -> None:
    assert list(sentences_from_chunks(["Yes. ", "Of course, sir. ", "Done."])) == [
        "Yes. Of course, sir.",
        "Done.",
    ]


def test_abbreviations_do_not_split() -> None:
    out = list(sentences_from_chunks(["Dr. Smith said hello to you. ", "Then he left."]))
    assert out == ["Dr. Smith said hello to you.", "Then he left."]


def test_decimals_do_not_split() -> None:
    assert list(sentences_from_chunks(["The model uses 6.2 GB of memory today."])) == [
        "The model uses 6.2 GB of memory today."
    ]


def test_empty_stream() -> None:
    assert list(sentences_from_chunks([])) == []


def test_filler_sentences_are_not_spoken() -> None:
    chunks = ["I've opened VS Code, sir. ", "Let me know if you need anything else."]
    assert list(sentences_from_chunks(chunks)) == ["I've opened VS Code, sir."]
    chunks = ["Done. Is there anything else I can help with? ", "Shall I forget 'X'?"]
    assert list(sentences_from_chunks(chunks)) == [
        "Done. Is there anything else I can help with?",
        "Shall I forget 'X'?",
    ]


def test_is_filler() -> None:
    from app.speech_text import is_filler

    for s in [
        "Let me know if you need anything else, sir.",
        "Feel free to ask!",
        "Is there anything else I can help you with?",
        "Anything else you'd like?",
        "I hope this helps.",
        "Enjoy!",
    ]:
        assert is_filler(s), s
    for s in [
        "Shall I forget 'Maria likes orchids.'?",
        "Would you like the weather too?",
        "Enjoy your trip to Belize, sir.",
        "Let's see: the tests passed.",
    ]:
        assert not is_filler(s), s


def test_strip_filler_for_history() -> None:
    from app.speech_text import strip_filler

    assert (
        strip_filler("It's 3 PM, sir. Let me know if you need anything else.") == "It's 3 PM, sir."
    )
    assert strip_filler("Let me know.") == "Let me know."  # not filler without "if"


def test_first_clause_is_released_early_for_long_first_sentence() -> None:
    buf = SentenceBuffer(first_clause_chars=60)
    out = buf.feed("The pharmacy lint failed because ESLint is not installed in that repo")
    assert out == []  # no comma yet
    out = buf.feed(", so you will need to run npm install there before linting again")
    assert out == ["The pharmacy lint failed because ESLint is not installed in that repo,"]
    assert buf.feed(". Then it should pass. ") == [
        "so you will need to run npm install there before linting again.",
        "Then it should pass.",
    ]


def test_first_clause_only_applies_once_and_not_to_short_sentences() -> None:
    buf = SentenceBuffer(first_clause_chars=60)
    assert buf.feed("Certainly, sir. ") == ["Certainly, sir."]
    long = "After that the second sentence is very long indeed, with a comma in it and more words"
    assert buf.feed(long) == []  # first-clause release is only for the first sentence


def test_first_clause_needs_a_comma_after_20_chars() -> None:
    buf = SentenceBuffer(first_clause_chars=30)
    assert buf.feed("Well, sir, this is a rather long opening sentence without") == []


def test_code_blocks_are_not_read_aloud() -> None:
    chunks = [
        "You can use slicing. For example:\n\n```python\nx = [1, 2, 3]\n",
        "y = x[::-1]  # reversed. Done.\n```\n\nLet me know if you'd like more detail.",
    ]
    assert list(sentences_from_chunks(chunks)) == [
        "You can use slicing.",
        "For example: The code is on screen.",
    ]


def test_unclosed_code_block_at_end() -> None:
    assert list(sentences_from_chunks(["Here it is. ```python\nprint('hi')"])) == [
        "Here it is.",
        "The code is on screen.",
    ]
