import logging
from pathlib import Path

import pytest

from app.conversation import Conversation, build_system_prompt
from app.main import answer_confirmation
from app.memory import (
    MAX_CHARS,
    MAX_MEMORIES,
    MemoryRefused,
    MemoryStore,
    looks_secret,
    prompt_section,
)
from app.tools.memory_tools import build_memory_tools
from app.tools.registry import Registry, classify_answer

# Fake key-shaped strings, assembled at runtime so no secret scanner flags this file.
FAKE_API_KEY = "sk" + "_live_" + "abcdef1234567890ABCDEF"
FAKE_GH_TOKEN = "gh" + "p_" + "aB3dE5fG7hI9jK1lM3nO5pQ7"


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore(":memory:")


class Turn:
    def __init__(self) -> None:
        self.text = ""


@pytest.fixture
def turn() -> Turn:
    return Turn()


def make(store: MemoryStore, turn: Turn) -> Registry:
    return Registry(build_memory_tools(store, lambda: turn.text))


# --- store --------------------------------------------------------------------------------


def test_add_get_delete(store: MemoryStore) -> None:
    m, created = store.add("  Arturo's   sister is Maria. ")
    assert created and m.text == "Arturo's sister is Maria."
    assert store.get(m.id) == m
    assert store.delete(m.id)
    assert store.get(m.id) is None
    assert not store.delete(m.id)


def test_duplicates_are_not_stored_twice(store: MemoryStore) -> None:
    a, _ = store.add("Cane Pay launches in March.")
    b, created = store.add("cane pay launches in march.")
    assert not created and a.id == b.id
    assert store.count() == 1


def test_sql_injection_text_is_stored_literally(store: MemoryStore) -> None:
    evil = "Robert'); DROP TABLE memories;--"
    m, _ = store.add(evil)
    stored = store.get(m.id)
    assert stored is not None and stored.text == evil
    assert store.search("DROP TABLE") == [m]
    assert store.count() == 1


def test_persists_across_connections(tmp_path: Path) -> None:
    db = tmp_path / "sub" / "jarvis.db"
    first = MemoryStore(db)
    first.add("The office wifi is on the second floor.")
    first.close()
    assert [m.text for m in MemoryStore(db).all()] == ["The office wifi is on the second floor."]


def test_limits(store: MemoryStore) -> None:
    with pytest.raises(MemoryRefused, match="too long"):
        store.add("x" * (MAX_CHARS + 1))
    with pytest.raises(MemoryRefused, match="nothing"):
        store.add("   ")
    for i in range(MAX_MEMORIES):
        store.add(f"fact number {i}")
    with pytest.raises(MemoryRefused, match="full"):
        store.add("one too many")


@pytest.mark.parametrize(
    "text",
    [
        "My bank password is hunter2",
        "The wifi passcode is 1234",
        "My PIN is 4321",
        "Card 4111 1111 1111 1111 expires soon",
        f"The api key is {FAKE_API_KEY}",
        f"Deploy token: {FAKE_GH_TOKEN}",
        "My seed phrase is apple banana cherry",
    ],
)
def test_secrets_are_refused(store: MemoryStore, text: str) -> None:
    assert looks_secret(text)
    with pytest.raises(MemoryRefused, match="password manager"):
        store.add(text)
    assert store.count() == 0


@pytest.mark.parametrize(
    "text",
    [
        "Remember to pass the butter",
        "My sister's birthday is 12 May",
        "Cane Pay runs payroll on the 15th and 30th",
        "Call 501-555-1234 for the plumber",
    ],
)
def test_ordinary_facts_are_not_secrets(text: str) -> None:
    assert not looks_secret(text)


def test_search_ranks_by_shared_words(store: MemoryStore) -> None:
    sister, _ = store.add("Arturo's sister Maria's birthday is 12 May.")
    store.add("The pharmacy SaaS demo is on Friday.")
    store.add("Maria likes orchids.")
    found = store.search("When is my sister's birthday?")
    assert found[0] == sister
    assert store.search("unrelated quantum") == []


def test_prompt_section_respects_budget(store: MemoryStore) -> None:
    assert "empty" in prompt_section(store)
    for i in range(30):
        store.add(f"Fact {i}: " + "detail " * 8)
    section = prompt_section(store, budget_chars=300)
    assert "#30: Fact 29" in section  # newest first
    assert "older memories not shown" in section
    assert len(section) < 600


def test_prompt_mentions_memory_only_when_enabled() -> None:
    without = build_system_prompt(["x"])
    assert "remember anything after this session ends" in without
    with_mem = build_system_prompt(["x"], "Long-term memory: empty.")
    assert "remember anything after this session ends" not in with_mem
    assert "Memory rules" in with_mem


# --- tools ---------------------------------------------------------------------------------


def test_remember_requires_an_explicit_request(store: MemoryStore, turn: Turn) -> None:
    reg = make(store, turn)
    turn.text = "My sister is called Maria."  # mentioned, not asked to remember
    result = reg.execute("remember", {"fact": "Arturo's sister is Maria."})
    assert not result.ok and "explicitly" in result.content
    assert store.count() == 0
    turn.text = "Remember that my sister is called Maria."
    result = reg.execute("remember", {"fact": "Arturo's sister is Maria."})
    assert result.ok and result.content == "Saved as memory #1."


@pytest.mark.parametrize(
    "said",
    ["Please remember my dentist is Dr Lee", "Don't forget the demo is Friday", "Note that X"],
)
def test_explicit_phrasings(store: MemoryStore, turn: Turn, said: str) -> None:
    turn.text = said
    assert make(store, turn).execute("remember", {"fact": said}).ok


def test_remember_refuses_secrets(store: MemoryStore, turn: Turn) -> None:
    turn.text = "Remember my password is hunter2"
    result = make(store, turn).execute("remember", {"fact": "Arturo's password is hunter2"})
    assert not result.ok and "password manager" in result.content


def test_recall(store: MemoryStore, turn: Turn) -> None:
    reg = make(store, turn)
    assert reg.execute("recall", {"query": "sister"}).content == "Memory is empty."
    store.add("Arturo's sister is Maria.")
    assert "#1" in reg.execute("recall", {"query": "sister"}).content
    assert reg.execute("recall", {"query": "zebra"}).content == "No memories match."


def test_forget_waits_for_user_yes(store: MemoryStore, turn: Turn) -> None:
    m, _ = store.add("Maria likes orchids.")
    reg = make(store, turn)
    result = reg.execute("forget", {"memory_id": m.id})
    assert result.ok and result.content.startswith("NOT DONE YET")
    assert "Shall I forget 'Maria likes orchids.'?" in result.content
    # The model calling forget again does not confirm it.
    reg.execute("forget", {"memory_id": m.id})
    assert store.get(m.id) is not None
    outcome = reg.answer_pending("Yes, please.")
    assert outcome is not None and outcome.ok
    assert store.get(m.id) is None
    assert reg.pending is None


def test_forget_no_cancels(store: MemoryStore, turn: Turn) -> None:
    m, _ = store.add("Maria likes orchids.")
    reg = make(store, turn)
    reg.execute("forget", {"memory_id": m.id})
    outcome = reg.answer_pending("No")
    assert outcome is not None and "Cancelled" in outcome.content
    assert store.get(m.id) is not None


def test_unrelated_reply_drops_pending_action(store: MemoryStore, turn: Turn) -> None:
    m, _ = store.add("Maria likes orchids.")
    reg = make(store, turn)
    reg.execute("forget", {"memory_id": m.id})
    assert reg.answer_pending("What time is it?") is None
    assert reg.pending is None
    assert reg.answer_pending("yes") is None  # a later yes can't trigger the old action
    assert store.get(m.id) is not None


def test_forget_unknown_id(store: MemoryStore, turn: Turn) -> None:
    reg = make(store, turn)
    result = reg.execute("forget", {"memory_id": 99})
    assert not result.ok and reg.pending is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", True),
        ("Yes, sir.", True),
        ("Jarvis, go ahead", True),
        ("no", False),
        ("No thanks.", False),
        ("never mind", False),
        ("yes but first tell me the time", None),
        ("what?", None),
    ],
)
def test_classify_answer(text: str, expected: bool | None) -> None:
    assert classify_answer(text) is expected


def test_memory_text_is_not_written_to_the_audit_log(
    store: MemoryStore, turn: Turn, caplog: pytest.LogCaptureFixture
) -> None:
    turn.text = "remember this"
    reg = make(store, turn)
    with caplog.at_level(logging.INFO, logger="jarvis.tools"):
        reg.execute("remember", {"fact": "Maria likes orchids."})
        reg.execute("recall", {"query": "orchids"})
        reg.execute("remember", {"fact": "x" * 400})  # invalid args path
    assert caplog.records
    assert "orchids" not in caplog.text
    assert "xxxx" not in caplog.text


# --- main ----------------------------------------------------------------------------------


def test_answer_confirmation_settles_yes_in_code(store: MemoryStore, turn: Turn) -> None:
    m, _ = store.add("Maria likes orchids.")
    reg = make(store, turn)
    conv = Conversation()
    assert not answer_confirmation(reg, conv, "yes")  # nothing pending
    reg.execute("forget", {"memory_id": m.id})
    assert answer_confirmation(reg, conv, "yes")
    assert store.count() == 0
    assert conv.messages()[-1]["content"].startswith("Done. I've forgotten memory")


def test_answer_confirmation_passes_other_text_through(store: MemoryStore, turn: Turn) -> None:
    m, _ = store.add("Maria likes orchids.")
    reg = make(store, turn)
    reg.execute("forget", {"memory_id": m.id})
    conv = Conversation()
    assert not answer_confirmation(reg, conv, "Actually, open VS Code")
    assert conv.turn_count == 0
    assert store.count() == 1
