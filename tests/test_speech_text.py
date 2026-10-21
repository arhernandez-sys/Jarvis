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
