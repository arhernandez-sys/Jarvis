from collections.abc import Iterator

from app.brain import Brain, BrainError
from app.config import Settings
from app.conversation import Conversation
from app.main import chat_once, voice_turn


class FakeBrain(Brain):
    def __init__(self, reply: list[str] | None = None, fail: bool = False) -> None:
        super().__init__(Settings(), client=None)  # client unused: stream_reply is overridden
        self.reply = reply or ["Good evening."]
        self.fail = fail
        self.calls = 0

    def stream_reply(self, conversation: Conversation) -> Iterator[str]:
        self.calls += 1
        if self.fail:
            raise BrainError("down")
        yield from self.reply


def test_voice_turn_sends_transcript_to_model_and_speaks_reply() -> None:
    brain, conv = FakeBrain(), Conversation(system_prompt="SYS")
    spoken: list[str] = []
    assert voice_turn(lambda: "Jarvis, are you there?", brain, conv, spoken.append) == (
        "Good evening."
    )
    assert spoken == ["Good evening."]
    assert conv.messages()[1:] == [
        {"role": "user", "content": "Jarvis, are you there?"},
        {"role": "assistant", "content": "Good evening."},
    ]


def test_voice_turn_with_no_speech_does_not_call_model_or_speak() -> None:
    brain, conv = FakeBrain(), Conversation()
    spoken: list[str] = []
    assert voice_turn(lambda: None, brain, conv, spoken.append) is None
    assert voice_turn(lambda: "", brain, conv, spoken.append) is None
    assert brain.calls == 0
    assert spoken == []


def test_failed_reply_is_not_spoken_and_leaves_no_dangling_message() -> None:
    conv = Conversation()
    spoken: list[str] = []
    assert voice_turn(lambda: "hello", FakeBrain(fail=True), conv, spoken.append) is None
    assert spoken == []
    assert conv.turn_count == 0


def test_chat_once_returns_reply_text() -> None:
    assert chat_once(FakeBrain(reply=["Hi ", "there."]), Conversation(), "hello") == "Hi there."
