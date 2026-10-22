"""remember / recall / forget tools over the long-term MemoryStore."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.memory import MAX_CHARS, MemoryRefused, MemoryStore
from app.tools.registry import Tool, ToolError

# Saving is allowed only when the user's own words ask for it, so the model can't decide
# by itself to store things it overheard.
EXPLICIT_REQUEST = re.compile(
    r"\b(remember|memori[sz]e|don'?t forget|do not forget|note (that|down)|make a note|"
    r"keep in mind|save (that|this))\b",
    re.IGNORECASE,
)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RememberArgs(_Args):
    fact: str = Field(
        min_length=1,
        max_length=MAX_CHARS,
        description="The fact, written as a short third-person statement, "
        "e.g. 'Arturo's sister is called Maria.'",
    )


class RecallArgs(_Args):
    query: str = Field(default="", description="Words to search for; empty lists the newest")


class ForgetArgs(_Args):
    memory_id: int = Field(ge=1, description="The memory number, e.g. 3 for #3")


def build_memory_tools(store: MemoryStore, user_text: Callable[[], str]) -> list[Tool]:
    """user_text returns the user's message for the current turn."""

    def remember(args: Any) -> str:
        if not EXPLICIT_REQUEST.search(user_text()):
            raise ToolError(
                "Not saved: only save a memory when the user explicitly asks you to "
                "remember something."
            )
        try:
            memory, created = store.add(args.fact)
        except MemoryRefused as exc:
            raise ToolError(str(exc)) from exc
        return f"Saved as memory #{memory.id}." if created else f"Already known (#{memory.id})."

    def recall(args: Any) -> str:
        found = store.search(args.query, limit=8)
        if not found:
            return "No memories match." if store.count() else "Memory is empty."
        return "\n".join(f"#{m.id} ({m.created_at}): {m.text}" for m in found)

    def ask_forget(args: Any) -> str:
        memory = store.get(args.memory_id)
        if memory is None:
            raise ToolError(f"There is no memory #{args.memory_id}.")
        return f"Shall I forget '{memory.text}'?"

    def forget(args: Any) -> str:
        if not store.delete(args.memory_id):
            raise ToolError(f"Memory #{args.memory_id} was already gone.")
        return f"Done. I've forgotten memory #{args.memory_id}."

    return [
        Tool(
            "remember",
            "Save a fact to long-term memory. Only when the user explicitly asks you to "
            "remember something. Never for passwords or other secrets.",
            "Remember facts long-term when the user explicitly asks (remember).",
            RememberArgs,
            remember,
            log_args=False,
        ),
        Tool(
            "recall",
            "Search long-term memory for facts the user asked you to remember earlier.",
            "Look up remembered facts (recall).",
            RecallArgs,
            recall,
            reads_private=True,
            log_args=False,
        ),
        Tool(
            "forget",
            "Delete one memory by its number. The user is asked to confirm first.",
            "Forget a remembered fact after the user confirms (forget).",
            ForgetArgs,
            forget,
            confirm=ask_forget,
        ),
    ]
