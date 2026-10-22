from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import Any

from app.brain import Brain, BrainError
from app.config import Settings
from app.conversation import Conversation, ToolCall
from app.main import MAX_TOOL_ROUNDS, respond
from app.tools.builtin import Allowlist, build_registry

Chunk = str | ToolCall


class FakeBrain(Brain):
    """Plays back one scripted reply per model call (the last one repeats)."""

    def __init__(
        self,
        reply: list[Chunk] | None = None,
        fail: bool = False,
        rounds: list[list[Chunk]] | None = None,
        fail_on_call: int | None = None,
    ) -> None:
        super().__init__(Settings(), client=None)  # client unused: stream_reply is overridden
        self.rounds = rounds or [reply or ["Good evening."]]
        self.fail_on_call = 1 if fail else fail_on_call
        self.calls = 0
        self.chunks_sent = 0
        self.tools_offered: list[list[dict[str, Any]] | None] = []
        self.seen: list[list[dict[str, Any]]] = []

    def stream_reply(
        self, conversation: Conversation, tools: list[dict[str, Any]] | None = None
    ) -> Iterator[Chunk]:
        self.calls += 1
        self.tools_offered.append(tools)
        self.seen.append(conversation.messages())
        if self.calls == self.fail_on_call:
            raise BrainError("down")
        for chunk in self.rounds[min(self.calls, len(self.rounds)) - 1]:
            self.chunks_sent += 1
            yield chunk


def make_registry() -> Any:
    return build_registry(Allowlist(), now=lambda: datetime(2026, 10, 21, 15, 42))


class FakeSpeech:
    def __init__(self, stop_after: int | None = None) -> None:
        self.spoken: list[str] = []
        self.stop_after = stop_after

    def say_stream(self, sentences: Iterable[str]) -> bool:
        for s in sentences:
            self.spoken.append(s)
            if self.stop_after is not None and len(self.spoken) >= self.stop_after:
                return False  # simulates the user interrupting
        return True

    def stop(self) -> None:
        pass


def test_respond_sends_text_and_speaks_reply() -> None:
    brain, conv, speech = FakeBrain(), Conversation(system_prompt="SYS"), FakeSpeech()
    assert respond(brain, conv, "Jarvis, are you there?", speech) == "Good evening."
    assert speech.spoken == ["Good evening."]
    assert conv.messages()[1:] == [
        {"role": "user", "content": "Jarvis, are you there?"},
        {"role": "assistant", "content": "Good evening."},
    ]


def test_sentences_are_spoken_as_they_stream() -> None:
    chunks = ["Good evening", ", sir. All sys", "tems are online. ", "Anything else?"]
    speech = FakeSpeech()
    respond(FakeBrain(reply=chunks), Conversation(), "hi", speech)
    assert speech.spoken == ["Good evening, sir.", "All systems are online.", "Anything else?"]


def test_interrupting_speech_stops_generation_and_keeps_partial_reply() -> None:
    chunks = ["First sentence here. ", "Second sentence here. ", "Third one. ", "Fourth. "]
    brain, conv, speech = FakeBrain(reply=chunks), Conversation(), FakeSpeech(stop_after=1)
    reply = respond(brain, conv, "talk", speech)
    assert speech.spoken == ["First sentence here."]
    assert brain.chunks_sent < len(chunks)  # stopped pulling from the model
    assert reply == "First sentence here."
    assert conv.turn_count == 1


def test_failed_reply_is_not_spoken_and_leaves_no_dangling_message() -> None:
    conv, speech = Conversation(), FakeSpeech()
    assert respond(FakeBrain(fail=True), conv, "hello", speech) is None
    assert speech.spoken == []
    assert conv.turn_count == 0


def test_respond_without_speech_returns_text() -> None:
    assert respond(FakeBrain(reply=["Hi ", "there."]), Conversation(), "hello") == "Hi there."


def test_tool_call_runs_and_result_goes_back_to_the_model() -> None:
    brain = FakeBrain(rounds=[[ToolCall("get_datetime", {})], ["It's ", "3:42 PM, sir."]])
    conv, speech = Conversation(system_prompt="SYS"), FakeSpeech()
    reply = respond(brain, conv, "What time is it?", speech, make_registry())
    assert reply == "It's 3:42 PM, sir."
    assert speech.spoken == ["It's 3:42 PM, sir."]
    assert brain.tools_offered[0] is not None
    tool_msg = brain.seen[1][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_name"] == "get_datetime"
    assert "Wednesday 21 October 2026, 15:42" in tool_msg["content"]
    roles = [m["role"] for m in conv.messages()]
    assert roles == ["system", "user", "assistant", "tool", "assistant"]


def test_unknown_tool_returns_error_to_model_and_nothing_runs() -> None:
    brain = FakeBrain(rounds=[[ToolCall("format_disk", {"drive": "C"})], ["I can't do that."]])
    conv = Conversation()
    assert respond(brain, conv, "wipe C", None, make_registry()) == "I can't do that."
    assert brain.seen[1][-1]["content"].startswith("ERROR: There is no tool named")


def test_tool_rounds_are_capped_and_last_round_offers_no_tools() -> None:
    brain = FakeBrain(rounds=[[ToolCall("get_datetime", {})]] * MAX_TOOL_ROUNDS + [["Done."]])
    reply = respond(brain, Conversation(), "loop", None, make_registry())
    assert reply == "Done."
    assert brain.calls == MAX_TOOL_ROUNDS + 1
    assert brain.tools_offered[-1] is None
    assert all(t is not None for t in brain.tools_offered[:-1])


def test_tool_call_without_registry_is_ignored() -> None:
    brain = FakeBrain(rounds=[["Sure. ", ToolCall("get_datetime", {})]])
    conv = Conversation()
    assert respond(brain, conv, "time?", None, None) == "Sure."
    assert brain.calls == 1
    assert [m["role"] for m in conv.messages()] == ["system", "user", "assistant"]


def test_model_failure_after_a_tool_ran_keeps_a_closed_history() -> None:
    brain = FakeBrain(rounds=[[ToolCall("get_datetime", {})]], fail_on_call=2)
    conv = Conversation()
    assert respond(brain, conv, "time?", None, make_registry()) is None
    msgs = conv.messages()
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool", "assistant"]
    assert msgs[-1]["content"] == "(interrupted)"
