"""
Tool Registry

The registry is a safety contract: only these five tools exist.
None of them writes, deletes or executes anything - the reviewed repository is read-only.

Every caller MUST treat get_tool_metadata() == None as DENY. That is fail-closed:
a tool the LLM invents has no entry, so it can never run.

Run: uv run tool_registry.py
"""

from typing import Any

from config import MAX_LINES_PER_READ, MAX_OBSERVATIONS
from state import SECTIONS

_PATH = {"type": "string", "description": "Path relative to the workspace root."}
_LINE = {"type": "integer", "minimum": 1}


def _schema(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties,
            "required": required, "additionalProperties": False}


TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "list_dir": {
        "description": "List the entries of a directory in the workspace. Use '.' for the root.",
        "parameters": _schema({"path": _PATH}, ["path"]),
    },
    "read_file": {
        "description": ("Read a file, or a line range of it. Returns numbered lines and a read_id. "
                        f"At most {MAX_LINES_PER_READ} lines per call; truncated=true means ask for the next range."),
        "parameters": _schema({"path": _PATH, "start_line": _LINE, "end_line": _LINE}, ["path"]),
    },
    "record_attack_surface": {
        "description": (
            "Record one attack surface entry, citing lines you already read: give summary, path, "
            "start_line, end_line. Or mark the section as not found: give not_found=true and "
            "paths_checked (the paths you looked at)."),
        "parameters": _schema({
            "section": {"type": "string", "enum": list(SECTIONS)},
            "summary": {"type": "string"},
            "path": _PATH,
            "start_line": _LINE,
            "end_line": _LINE,
            "not_found": {"type": "boolean"},
            "paths_checked": {"type": "array", "items": {"type": "string"}},
        }, ["section"]),
    },
    "record_observation": {
        "description": (
            f"Record one security observation (max {MAX_OBSERVATIONS}), citing lines you already read. "
            "confidence: high | medium | low."),
        "parameters": _schema({
            "title": {"type": "string"},
            "description": {"type": "string"},
            "path": _PATH,
            "start_line": _LINE,
            "end_line": _LINE,
            # Checked by the pre-tool guardrail, not the schema, so a bad value is OBSERVATION_REJECTED,
            # a domain rejection, rather than LLM_OUTPUT_INVALID.
            "confidence": {"type": "string"},
        }, ["title", "description", "path", "start_line", "end_line", "confidence"]),
    },
    "request_report": {
        "description": "Ask to finish. Accepted when every attack surface section is filled or not_found.",
        "parameters": _schema({}, []),
    },
}


def get_tool_metadata(name: str) -> dict[str, Any] | None:
    """None means DENY."""
    return TOOL_REGISTRY.get(name)


def openai_tools() -> list[dict[str, Any]]:
    """The registry in the OpenAI / OpenRouter `tools` format."""
    return [{"type": "function",
             "function": {"name": name, "description": meta["description"],
                          "parameters": meta["parameters"]}}
            for name, meta in TOOL_REGISTRY.items()]


if __name__ == "__main__":
    print("read_file    ->", get_tool_metadata("read_file")["parameters"]["required"])
    print("write_file   ->", get_tool_metadata("write_file"), "(None = deny)")
