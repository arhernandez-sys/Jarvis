from pathlib import Path

import pytest

from app.speech_text import clean_for_speech, split_sentences
from app.voice_output import Speaker, VoiceOutputError


def test_clean_strips_markdown_links_and_emoji() -> None:
    text = "**Done!** See [the docs](https://example.com) \U0001f680\n- item one\n1. step"
    assert clean_for_speech(text) == "Done! See the docs item one step"


def test_clean_turns_dashes_into_pauses() -> None:
    assert clean_for_speech("Cane Pay—your payroll app") == "Cane Pay, your payroll app"


def test_split_sentences_merges_short_fragments() -> None:
    text = "Yes. I'm here, sir. The pipeline is working nicely today. Anything else?"
    assert split_sentences(text, min_chars=10) == [
        "Yes. I'm here, sir.",
        "The pipeline is working nicely today.",
        "Anything else?",
    ]


def test_split_sentences_empty() -> None:
    assert split_sentences("") == []


def test_missing_model_files_give_setup_hint(tmp_path: Path) -> None:
    with pytest.raises(VoiceOutputError, match="download_models.py"):
        Speaker(tmp_path, "bm_george")
