"""Strict tool registry: the model can only call functions registered here, with validated args.

Every call goes through Registry.execute(), which never raises: unknown tools, invalid
arguments and tool failures all come back as an error ToolResult the model can read.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

audit = logging.getLogger("jarvis.tools")


class ToolError(Exception):
    """An expected tool failure. The message is shown to the model (and maybe spoken)."""


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    content: str

    def for_model(self) -> str:
        return self.content if self.ok else f"ERROR: {self.content}"


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    # One line for the system prompt's capability list.
    summary: str
    args: type[BaseModel]
    run: Callable[[Any], str]
    # For consequential actions: returns the yes/no question to ask the user, None if
    # these particular args need no confirmation, or raises ToolError. A question makes
    # the action wait for the user's next message; the model can't confirm it for them.
    confirm: Callable[[Any], str | None] | None = None
    # False for tools whose arguments are private (e.g. memory text): log field names only.
    log_args: bool = True
    # Data-flow flags, enforced per user turn (see Registry.execute): a tool that reads
    # the user's private data and one that sends data off the PC never run in the same
    # turn, and an external tool runs at most once per turn. This stops injected web
    # content from steering the model into leaking files or memories in a search query.
    reads_private: bool = False
    sends_external: bool = False

    def schema(self) -> dict[str, Any]:
        params = _strip_titles(self.args.model_json_schema())
        params.setdefault("properties", {})
        params.setdefault("required", [])
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }


@dataclass(frozen=True)
class Pending:
    tool: Tool
    args: BaseModel
    question: str


YES = frozenset(
    [
        "yes",
        "yeah",
        "yep",
        "yup",
        "sure",
        "confirm",
        "confirmed",
        "do it",
        "go ahead",
        "please do",
        "yes please",
        "yes do it",
        "affirmative",
        "correct",
        "ok",
        "okay",
    ]
)
NO = frozenset(
    [
        "no",
        "nope",
        "nah",
        "cancel",
        "stop",
        "don't",
        "do not",
        "never mind",
        "nevermind",
        "no thanks",
        "no thank you",
        "leave it",
        "keep it",
        "negative",
    ]
)


def classify_answer(text: str) -> bool | None:
    """True for a plain yes, False for a plain no, None for anything else."""
    words = re.sub(r"[^a-z' ]", " ", text.lower()).split()
    words = [w for w in words if w not in ("jarvis", "sir", "hey")]
    phrase = " ".join(words)
    if phrase in YES:
        return True
    if phrase in NO:
        return False
    return None


class Registry:
    def __init__(self, tools: list[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        self.pending: Pending | None = None
        self._read_private = False  # this turn
        self._sent_external = False  # this turn
        for tool in tools or []:
            self.register(tool)

    def begin_turn(self) -> None:
        """Call once per user message, before the model's first tool call."""
        self._read_private = self._sent_external = False

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool {tool.name!r}")
        self._tools[tool.name] = tool

    @property
    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self._tools.values()]

    def execute(self, name: str, raw_args: Mapping[str, Any] | None) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            audit.warning("tool call rejected: unknown tool")
            return ToolResult(False, f"There is no tool named {name!r}.")
        try:
            args = tool.args.model_validate(dict(raw_args or {}))
        except ValidationError as exc:
            # Only field names are logged; values may be arbitrary model output.
            fields = sorted(".".join(map(str, e["loc"])) for e in exc.errors())
            audit.warning("tool call rejected: %s invalid args %s", name, fields)
            return ToolResult(False, f"Invalid arguments for {name}: {_describe(exc)}")
        blocked = self._flow_violation(tool)
        if blocked:
            audit.warning("tool call blocked by data-flow rule: %s", name)
            return ToolResult(False, blocked)
        if tool.confirm is not None:
            try:
                question = tool.confirm(args)
            except ToolError as exc:
                audit.info("tool %s args=%s status=failed", name, _loggable(tool, args))
                return ToolResult(False, str(exc))
            if question is None:
                return self._run(tool, args)
            self.pending = Pending(tool, args, question)
            audit.info("tool %s args=%s status=awaiting_confirmation", name, _loggable(tool, args))
            return ToolResult(
                True,
                f"NOT DONE YET. It needs the user's confirmation. Ask exactly: {question} "
                "It will only happen if the user answers yes.",
            )
        return self._run(tool, args)

    def answer_pending(self, text: str) -> ToolResult | None:
        """Resolve a waiting confirmation with the user's reply.

        Returns the outcome for a plain yes/no. Any other reply cancels the pending action
        (so a stale confirmation can't be triggered later) and returns None.
        """
        pending, self.pending = self.pending, None
        if pending is None:
            return None
        answer = classify_answer(text)
        if answer is None:
            audit.info("tool %s confirmation dropped", pending.tool.name)
            return None
        if not answer:
            audit.info("tool %s cancelled by user", pending.tool.name)
            return ToolResult(True, "Cancelled. Nothing was changed.")
        return self._run(pending.tool, pending.args)

    def _flow_violation(self, tool: Tool) -> str:
        if tool.sends_external and self._sent_external:
            return "Only one web search per request. Answer with the results you have."
        if tool.sends_external and self._read_private:
            return (
                "Web search isn't allowed in the same request as reading files or memory, "
                "to keep private data off the internet. Ask the user to make it a separate "
                "request."
            )
        if tool.reads_private and self._sent_external:
            return (
                "Reading files or memory isn't allowed after a web search in the same "
                "request. Ask the user to make it a separate request."
            )
        return ""

    def _run(self, tool: Tool, args: BaseModel) -> ToolResult:
        name = tool.name
        # Marked before running: even a failed attempt may have sent or read data.
        self._read_private |= tool.reads_private
        self._sent_external |= tool.sends_external
        try:
            content = tool.run(args)
        except ToolError as exc:
            audit.info("tool %s args=%s status=failed", name, _loggable(tool, args))
            return ToolResult(False, str(exc))
        except Exception as exc:
            audit.exception("tool %s crashed", name)
            return ToolResult(False, f"{name} failed unexpectedly ({type(exc).__name__}).")
        audit.info("tool %s args=%s status=ok", name, _loggable(tool, args))
        return ToolResult(True, content)


def _describe(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors(include_url=False, include_input=False):
        loc = ".".join(map(str, err["loc"])) or "arguments"
        parts.append(f"{loc}: {err['msg']}")
    return "; ".join(parts)


def _strip_titles(node: Any) -> Any:
    """Drop pydantic's auto-generated 'title' keys (they only cost prompt tokens), and
    write a one-choice Literal as an enum like the others instead of a 'const'."""
    if isinstance(node, dict):
        out = {
            k: _strip_titles(v)
            for k, v in node.items()
            if not (k == "title" and isinstance(v, str))
        }
        if "const" in out and "enum" not in out:
            out["enum"] = [out.pop("const")]
        return out
    if isinstance(node, list):
        return [_strip_titles(v) for v in node]
    return node


def _loggable(tool: Tool, args: BaseModel) -> object:
    """Arguments for the audit log; private tools log field names only."""
    return args.model_dump() if tool.log_args else sorted(type(args).model_fields)
