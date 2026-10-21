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


def test_voice_turn_sends_transcript_to_model() -> None:
    brain, conv = FakeBrain(), Conversation(system_prompt="SYS")
    assert voice_turn(lambda: "Jarvis, are you there?", brain, conv) is True
    assert brain.calls == 1
    assert conv.messages()[1:] == [
        {"role": "user", "content": "Jarvis, are you there?"},
        {"role": "assistant", "content": "Good evening."},
    ]


def test_voice_turn_with_no_speech_does_not_call_model() -> None:
    brain, conv = FakeBrain(), Conversation()
    assert voice_turn(lambda: None, brain, conv) is False
    assert voice_turn(lambda: "", brain, conv) is False
    assert brain.calls == 0
    assert conv.turn_count == 0


def test_failed_reply_does_not_leave_dangling_user_message() -> None:
    conv = Conversation()
    assert chat_once(FakeBrain(fail=True), conv, "hello") is False
    assert conv.turn_count == 0
