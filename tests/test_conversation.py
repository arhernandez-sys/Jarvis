from app.conversation import Conversation


def test_messages_start_with_system_prompt() -> None:
    conv = Conversation(system_prompt="SYS")
    conv.add_user("hi")
    conv.add_assistant("hello")
    assert conv.messages() == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]


def test_trim_keeps_most_recent_turns_and_system_prompt() -> None:
    conv = Conversation(system_prompt="SYS", max_turns=2)
    for i in range(5):
        conv.add_user(f"q{i}")
        conv.add_assistant(f"a{i}")
    msgs = conv.messages()
    assert msgs[0]["role"] == "system"
    assert [m["content"] for m in msgs[1:]] == ["q3", "a3", "q4", "a4"]
    assert conv.turn_count == 2


def test_discard_last_user_only_removes_unanswered_message() -> None:
    conv = Conversation()
    conv.add_user("q")
    conv.add_assistant("a")
    conv.discard_last_user()  # last is assistant, so nothing removed
    assert conv.turn_count == 1
    conv.add_user("q2")
    conv.discard_last_user()
    assert len(conv.messages()) == 3


def test_reset_clears_history() -> None:
    conv = Conversation()
    conv.add_user("q")
    conv.reset()
    assert conv.turn_count == 0
    assert len(conv.messages()) == 1
