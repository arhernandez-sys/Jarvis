"""LLM access via the local Ollama server."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import httpx
import ollama

from app.config import Settings
from app.conversation import Conversation

log = logging.getLogger(__name__)


class BrainError(Exception):
    """The model could not produce a reply. Message is safe to show the user."""


class Brain:
    def __init__(self, settings: Settings, client: ollama.Client | None = None) -> None:
        self._settings = settings
        self._client = client or ollama.Client(host=settings.ollama_host, timeout=120)

    def check(self) -> None:
        """Verify the server is reachable and the configured model is installed."""
        try:
            installed = {m.model for m in self._client.list().models}
        except (ConnectionError, httpx.HTTPError) as exc:
            raise BrainError(
                f"Can't reach Ollama at {self._settings.ollama_host}. "
                "Start the Ollama app (or run `ollama serve`) and try again."
            ) from exc
        if self._settings.model not in installed:
            raise BrainError(
                f"Model {self._settings.model!r} is not installed. "
                f"Run: ollama pull {self._settings.model}"
            )

    def warmup(self) -> None:
        """Load the model into VRAM now so the first real reply isn't delayed by ~5 s."""
        try:
            self._client.generate(
                model=self._settings.model,
                prompt="",
                keep_alive=self._settings.keep_alive,
                options={"num_ctx": self._settings.num_ctx},
            )
        except (ConnectionError, httpx.HTTPError, ollama.ResponseError) as exc:
            raise BrainError(f"Could not load {self._settings.model!r}: {exc}") from exc

    def stream_reply(self, conversation: Conversation) -> Iterator[str]:
        """Yield the assistant reply in text chunks as the model generates it."""
        try:
            stream = self._client.chat(
                model=self._settings.model,
                messages=conversation.messages(),
                stream=True,
                think=False,
                options={
                    "num_ctx": self._settings.num_ctx,
                    "temperature": self._settings.temperature,
                    "num_predict": self._settings.max_reply_tokens,
                },
                keep_alive=self._settings.keep_alive,
            )
            for chunk in stream:
                text = chunk.message.content
                if text:
                    yield text
        except (ConnectionError, httpx.HTTPError) as exc:
            log.warning("ollama connection failed: %s", type(exc).__name__)
            raise BrainError("Lost connection to Ollama. Is it still running?") from exc
        except ollama.ResponseError as exc:
            log.warning("ollama response error: status=%s", exc.status_code)
            raise BrainError(f"Ollama returned an error: {exc.error}") from exc
