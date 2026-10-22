"""Strict tool registry: the model can only call functions registered here, with validated args.

Every call goes through Registry.execute(), which never raises: unknown tools, invalid
arguments and tool failures all come back as an error ToolResult the model can read.
"""

from __future__ import annotations

import logging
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

    def schema(self) -> dict[str, Any]:
        params = _strip_titles(self.args.model_json_schema())
        params.setdefault("properties", {})
        params.setdefault("required", [])
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }


class Registry:
    def __init__(self, tools: list[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools or []:
            self.register(tool)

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
        try:
            content = tool.run(args)
        except ToolError as exc:
            audit.info("tool %s args=%s status=failed", name, args.model_dump())
            return ToolResult(False, str(exc))
        except Exception as exc:
            audit.exception("tool %s crashed", name)
            return ToolResult(False, f"{name} failed unexpectedly ({type(exc).__name__}).")
        audit.info("tool %s args=%s status=ok", name, args.model_dump())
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
