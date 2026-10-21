"""Turning model output into speakable text: cleanup and sentence splitting.

Kept free of audio/model imports so the chat loop can use it cheaply.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

_EMOJI = re.compile("[\\U0001f300-\\U0001faff\\u2600-\\u27bf\\ufe0f]")
_MARKDOWN = re.compile(r"(\*\*|__|`+|^#+\s*|^\s*[-*]\s+|^\s*\d+\.\s+)", re.M)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_DASHES = re.compile("[\\u2013\\u2014]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# Sentence end: . ! ? (optionally followed by quotes/brackets), then whitespace.
_BOUNDARY = re.compile(r"[.!?][\"')\]]*\s+")
_ABBREVIATIONS = ("mr.", "mrs.", "ms.", "dr.", "st.", "e.g.", "i.e.", "etc.", "vs.")


def clean_for_speech(text: str) -> str:
    """Strip markdown, links and emoji that would otherwise be read out or mispronounced."""
    text = _LINK.sub(r"\1", text)
    text = _MARKDOWN.sub("", text)
    text = _EMOJI.sub("", text)
    text = _DASHES.sub(", ", text)  # em/en dashes read as pauses
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str, min_chars: int = 20) -> list[str]:
    """Split into sentences, merging very short ones so each synthesis call is worthwhile."""
    parts = [p.strip() for p in _SENTENCE_END.split(text) if p.strip()]
    merged: list[str] = []
    for part in parts:
        if merged and len(merged[-1]) < min_chars:
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


class SentenceBuffer:
    """Accumulates streamed text chunks and releases complete sentences."""

    def __init__(self, min_chars: int = 12) -> None:
        self.min_chars = min_chars
        self._buf = ""

    def feed(self, chunk: str) -> list[str]:
        self._buf += chunk
        out: list[str] = []
        start = 0
        for m in _BOUNDARY.finditer(self._buf):
            if self._buf[: m.start() + 1].lower().endswith(_ABBREVIATIONS):
                continue  # "Dr. Smith" is not a sentence end
            candidate = self._buf[start : m.end()].strip()
            if len(candidate) < self.min_chars:
                continue  # too short to be worth a synthesis call; keep accumulating
            out.append(candidate)
            start = m.end()
        self._buf = self._buf[start:]
        return out

    def flush(self) -> str:
        rest, self._buf = self._buf.strip(), ""
        return rest


def sentences_from_chunks(chunks: Iterable[str], min_chars: int = 12) -> Iterator[str]:
    """Turn a stream of text chunks into a stream of speakable sentences."""
    buf = SentenceBuffer(min_chars)
    for chunk in chunks:
        yield from buf.feed(chunk)
    rest = buf.flush()
    if rest:
        yield rest
