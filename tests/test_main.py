from collections.abc import Iterable, Iterator

from app.brain import Brain, BrainError
from app.config import Settings
from app.conversation import Conversation
from app.main import respond, voice_turn


class FakeBrain(Brain):
    def __init__(self, reply: list[str] | None = None, fail: bool = False) -> None:
        super().__init__(Settings(), client=None)  # client unused: stream_reply is overridden
        self.reply = reply or ["Good evening."]
        self.fail = fail
        self.calls = 0
        self.chunks_sent = 0

    def stream_reply(self, conversation: Conversation) -> Iterator[str]:
        self.calls += 1
        if self.fail:
            raise BrainError("down")
        for chunk in self.reply:
            self.chunks_sent += 1
            yield chunk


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


def test_voice_turn_sends_transcript_and_speaks_reply() -> None:
    brain, conv, speech = FakeBrain(), Conversation(system_prompt="SYS"), FakeSpeech()
    assert voice_turn(lambda: "Jarvis, are you there?", brain, conv, speech) == "Good evening."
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


def test_voice_turn_with_no_speech_does_not_call_model_or_speak() -> None:
    brain, conv, speech = FakeBrain(), Conversation(), FakeSpeech()
    assert voice_turn(lambda: None, brain, conv, speech) is None
    assert voice_turn(lambda: "", brain, conv, speech) is None
    assert brain.calls == 0
    assert speech.spoken == []


def test_failed_reply_is_not_spoken_and_leaves_no_dangling_message() -> None:
    conv, speech = Conversation(), FakeSpeech()
    assert voice_turn(lambda: "hello", FakeBrain(fail=True), conv, speech) is None
    assert speech.spoken == []
    assert conv.turn_count == 0


def test_respond_without_speech_returns_text() -> None:
    assert respond(FakeBrain(reply=["Hi ", "there."]), Conversation(), "hello") == "Hi there."
