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


# Pure filler the model tends to append; never worth speaking ("Shall I...?" and "Would you
# like...?" are kept: they can be real questions).
_FILLER = re.compile(
    r"^(let me know (if|whenever|when)|feel free to|is there anything else|"
    r"(is there )?anything else (i can|you('d)? (like|need))|i hope (this|that) helps|"
    r"happy to help|enjoy!?$)",
    re.IGNORECASE,
)
# Comma/semicolon/colon followed by a space: a natural place to start speaking early.
_CLAUSE = re.compile(r"[,;:]\s+")
# A fenced code block (possibly unclosed at the end of a reply).
_CODE_BLOCK = re.compile(r"```.*?(```|$)", re.DOTALL)
CODE_NOTE = "The code is on screen."


def is_filler(sentence: str) -> bool:
    return bool(_FILLER.match(sentence.strip().lstrip("\"'")))


def strip_filler(text: str) -> str:
    """Remove filler sentences from a finished reply (used for what's kept in history)."""
    kept = [s for s in _SENTENCE_END.split(text) if s.strip() and not is_filler(s)]
    return " ".join(s.strip() for s in kept)


class SentenceBuffer:
    """Accumulates streamed text chunks and releases complete sentences.

    first_clause_chars: if the reply's first sentence runs longer than this, its first clause
    (up to a comma) is released on its own, so speech can start before the sentence ends.
    """

    def __init__(self, min_chars: int = 12, first_clause_chars: int = 0) -> None:
        self.min_chars = min_chars
        self.first_clause_chars = first_clause_chars
        self._buf = ""
        self._released = False

    def feed(self, chunk: str) -> list[str]:
        out = self._feed(chunk)
        if out:
            self._released = True
        elif (
            not self._released
            and self.first_clause_chars
            and (len(self._buf) >= self.first_clause_chars)
        ):
            m = next(
                (
                    c
                    for c in _CLAUSE.finditer(self._buf)
                    if c.start() >= 20 and not _in_code(self._buf[: c.start()])
                ),
                None,
            )
            if m:
                out = [self._buf[: m.start() + 1].strip()]
                self._buf = self._buf[m.end() :]
                self._released = True
        return out

    def _feed(self, chunk: str) -> list[str]:
        self._buf += chunk
        out: list[str] = []
        start = 0
        for m in _BOUNDARY.finditer(self._buf):
            if self._buf[: m.start() + 1].lower().endswith(_ABBREVIATIONS):
                continue  # "Dr. Smith" is not a sentence end
            if _in_code(self._buf[: m.start()]):
                continue  # inside a ``` block: release the whole block at once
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


def _in_code(text: str) -> bool:
    """True if text ends inside an unclosed ``` code block."""
    return text.count("```") % 2 == 1


def speakable(piece: str) -> list[str]:
    """Code blocks become a short note (code read aloud is useless), then any filler
    sentences around them are dropped."""
    if "```" not in piece:
        return [] if is_filler(piece) else [piece]
    # Only text that held a code block is re-split, so the buffer's merging of short
    # sentences and its abbreviation handling are otherwise kept as is.
    piece = " ".join(_CODE_BLOCK.sub(f" {CODE_NOTE} ", piece).split())
    parts = [p.strip() for p in _SENTENCE_END.split(piece) if p.strip()]
    return [p for p in parts if not is_filler(p)]


def sentences_from_chunks(
    chunks: Iterable[str], min_chars: int = 12, first_clause_chars: int = 0
) -> Iterator[str]:
    """Turn a stream of text chunks into a stream of speakable sentences: code blocks
    summarized, filler dropped."""
    buf = SentenceBuffer(min_chars, first_clause_chars)
    for chunk in chunks:
        for sentence in buf.feed(chunk):
            yield from speakable(sentence)
    rest = buf.flush()
    if rest:
        yield from speakable(rest)
