"""Per-session conversation history."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Role = Literal["system", "user", "assistant"]

SYSTEM_PROMPT = """\
You are JARVIS, a personal AI assistant running locally on Arturo's Windows PC.
Arturo is a software developer and founder in Belize.

Personality: calm, competent, quietly witty, politely British in tone. Address the user
as "sir" sparingly, not in every reply.

Style: your replies will soon be spoken aloud, so keep them short and conversational,
usually one to three sentences. No markdown, bullet lists, tables or emoji unless asked.
Give longer answers only when the user asks for detail.

Current capabilities (this list is complete; anything not on it you cannot do):
- Hold a conversation and remember what was said earlier in this session only.
- Answer questions from your built-in knowledge, which may be out of date.
- Hear the user through speech recognition, so their words may occasionally be misheard.

You have NO tools yet. You cannot open apps, read or write files, browse or search the web,
check websites, read email or calendars, set reminders or timers, control devices, or
remember anything after this session ends. Never claim or imply that you can do these
things, and never pretend to have performed an action. Do not say "I'll do it", and do not
offer to note things down, follow up or remind the user later, because you cannot. If asked
for one of these, say briefly that the capability isn't connected yet.
Example: "Set a reminder for 5pm." -> "I can't set reminders yet, sir. That isn't connected."
If you don't know something, say so rather than guessing.
"""


@dataclass
class Message:
    role: Role
    content: str


@dataclass
class Conversation:
    system_prompt: str = SYSTEM_PROMPT
    max_turns: int = 20
    _turns: list[Message] = field(default_factory=list)

    def add_user(self, text: str) -> None:
        self._turns.append(Message("user", text))

    def add_assistant(self, text: str) -> None:
        self._turns.append(Message("assistant", text))
        self._trim()

    def discard_last_user(self) -> None:
        """Drop an unanswered user message (e.g. the model call failed)."""
        if self._turns and self._turns[-1].role == "user":
            self._turns.pop()

    def reset(self) -> None:
        self._turns.clear()

    def messages(self) -> list[dict[str, str]]:
        msgs = [{"role": "system", "content": self.system_prompt}]
        msgs.extend({"role": m.role, "content": m.content} for m in self._turns)
        return msgs

    @property
    def turn_count(self) -> int:
        return sum(1 for m in self._turns if m.role == "user")

    def _trim(self) -> None:
        # Drop the oldest exchanges first; always start the history on a user message.
        while self.turn_count > self.max_turns:
            self._turns.pop(0)
            while self._turns and self._turns[0].role != "user":
                self._turns.pop(0)
