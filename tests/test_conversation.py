from app.conversation import Conversation, ToolCall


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


def test_tool_messages_are_serialized_for_ollama() -> None:
    conv = Conversation(system_prompt="SYS")
    conv.add_user("time?")
    conv.add_assistant("", [ToolCall("get_datetime", {})])
    conv.add_tool_result("get_datetime", "Wednesday")
    conv.add_assistant("It's Wednesday.")
    assert conv.messages()[2:] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "get_datetime", "arguments": {}}}],
        },
        {"role": "tool", "content": "Wednesday", "tool_name": "get_datetime"},
        {"role": "assistant", "content": "It's Wednesday."},
    ]


def test_end_turn_closes_or_drops_unfinished_turns() -> None:
    conv = Conversation()
    conv.add_user("q")
    conv.end_turn("")  # nothing said, no tools: drop
    assert conv.turn_count == 0
    conv.add_user("q")
    conv.end_turn("partial")
    assert conv.messages()[-1] == {"role": "assistant", "content": "partial"}
    conv.end_turn("again")  # already closed: no-op
    assert len(conv.messages()) == 3


def test_char_budget_drops_old_exchanges_but_keeps_latest() -> None:
    conv = Conversation(max_chars=100)
    conv.add_user("old")
    conv.add_assistant("a" * 80)
    conv.add_user("new")
    conv.add_assistant("b" * 80)
    assert [m["content"] for m in conv.messages()[1:]] == ["new", "b" * 80]
    conv.add_user("huge")
    conv.add_assistant("c" * 500)  # alone over budget, but the latest exchange is kept
    assert conv.turn_count == 1
