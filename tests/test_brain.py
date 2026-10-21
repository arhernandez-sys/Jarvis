from collections.abc import Iterator
from typing import Any, cast

import ollama
import pytest

from app.brain import Brain, BrainError
from app.config import Settings
from app.conversation import Conversation


class FakeClient:
    def __init__(
        self,
        chunks: list[str] | None = None,
        models: list[str] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.chunks = chunks or []
        self.models = models if models is not None else ["qwen3:8b"]
        self.error = error
        self.last_kwargs: dict[str, Any] = {}

    def list(self) -> ollama.ListResponse:
        if self.error:
            raise self.error
        return ollama.ListResponse(models=[ollama.ListResponse.Model(model=m) for m in self.models])

    def generate(self, **kwargs: Any) -> None:
        self.last_kwargs = kwargs
        if self.error:
            raise self.error

    def chat(self, **kwargs: Any) -> Iterator[ollama.ChatResponse]:
        self.last_kwargs = kwargs
        if self.error:
            raise self.error
        for c in self.chunks:
            yield ollama.ChatResponse(message=ollama.Message(role="assistant", content=c))


def make_brain(client: FakeClient) -> Brain:
    return Brain(Settings(), client=cast(ollama.Client, client))


def test_stream_reply_yields_chunks_and_sends_history() -> None:
    client = FakeClient(chunks=["Good ", "evening."])
    conv = Conversation(system_prompt="SYS")
    conv.add_user("Jarvis, are you there?")
    assert "".join(make_brain(client).stream_reply(conv)) == "Good evening."
    assert client.last_kwargs["messages"][-1]["content"] == "Jarvis, are you there?"
    assert client.last_kwargs["think"] is False
    assert client.last_kwargs["options"]["num_ctx"] == 8192


def test_connection_error_becomes_brain_error() -> None:
    brain = make_brain(FakeClient(error=ConnectionError("down")))
    conv = Conversation()
    conv.add_user("hi")
    with pytest.raises(BrainError, match="Lost connection"):
        list(brain.stream_reply(conv))


def test_response_error_becomes_brain_error() -> None:
    brain = make_brain(FakeClient(error=ollama.ResponseError("model crashed", 500)))
    conv = Conversation()
    conv.add_user("hi")
    with pytest.raises(BrainError, match="model crashed"):
        list(brain.stream_reply(conv))


def test_check_reports_unreachable_server() -> None:
    with pytest.raises(BrainError, match="Can't reach Ollama"):
        make_brain(FakeClient(error=ConnectionError("down"))).check()


def test_check_reports_missing_model() -> None:
    with pytest.raises(BrainError, match="ollama pull qwen3:8b"):
        make_brain(FakeClient(models=["llama3.1:8b"])).check()


def test_warmup_loads_model_with_keep_alive() -> None:
    client = FakeClient()
    make_brain(client).warmup()
    assert client.last_kwargs["model"] == "qwen3:8b"
    assert client.last_kwargs["keep_alive"] == "30m"


def test_warmup_failure_becomes_brain_error() -> None:
    with pytest.raises(BrainError, match="Could not load"):
        make_brain(FakeClient(error=ConnectionError("down"))).warmup()
