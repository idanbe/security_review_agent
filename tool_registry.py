"""
Tool Registry

The registry is a safety contract: only these five tools exist.
None of them writes, deletes or executes anything - the reviewed repository is read-only.

Every caller MUST treat get_tool_metadata() == None as DENY. That is fail-closed:
a tool the LLM invents has no entry, so it can never run.

A tool marked "batch" takes {"entries": [args, ...]}: the LLM records many items in one call.
The loop splits the list, and each entry is checked and run on its own against args_model.

Run: uv run tool_registry.py
"""

from typing import Annotated, Any, Literal

from pydantic import Field

from config import MAX_LINES_PER_READ, MAX_OBSERVATIONS
from state import SECTIONS
from strict_model import LineNumber, StrictModel

WorkspacePath = Annotated[str, Field(description="Path relative to the workspace root.")]


# --- arguments of each tool: the LLM sees their JSON schema, the pre-tool guardrail validates with them ---

class ListDirArgs(StrictModel):
    path: WorkspacePath


class ReadFileArgs(StrictModel):
    path: WorkspacePath
    start_line: LineNumber = 1
    end_line: LineNumber | None = None


class RecordAttackSurfaceArgs(StrictModel):
    section: Literal[*SECTIONS]
    summary: str | None = None
    path: WorkspacePath | None = None
    start_line: LineNumber | None = None
    end_line: LineNumber | None = None
    not_found: bool | None = None
    paths_checked: list[str] | None = None


class RecordObservationArgs(StrictModel):
    title: str
    description: str
    path: WorkspacePath
    start_line: LineNumber
    end_line: LineNumber
    # Any string passes here. The pre-tool guardrail checks the level, so a bad value is
    # OBSERVATION_REJECTED, a domain rejection, rather than LLM_OUTPUT_INVALID.
    confidence: str


class RequestReportArgs(StrictModel):
    pass


TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "list_dir": {
        "description": "List the entries of a directory in the workspace. Use '.' for the root.",
        "args_model": ListDirArgs,
    },
    "read_file": {
        "description": ("Read a file, or a line range of it. Returns numbered lines and a read_id. "
                        f"At most {MAX_LINES_PER_READ} lines per call; truncated=true means ask for the next range."),
        "args_model": ReadFileArgs,
    },
    "record_attack_surface": {
        "description": (
            "Record attack surface entries, all sections in one call. Each entry cites lines you "
            "already read: give section, summary, path, start_line, end_line. Or marks a section "
            "as not found: give section, not_found=true and paths_checked (the paths you looked at)."),
        "args_model": RecordAttackSurfaceArgs,
        "batch": True,
    },
    "record_observation": {
        "description": (
            f"Record security observations (max {MAX_OBSERVATIONS} in all), all in one call, each citing "
            "lines you already read. confidence: high | medium | low."),
        "args_model": RecordObservationArgs,
        "batch": True,
    },
    "request_report": {
        "description": "Ask to finish. Accepted when every attack surface section is filled or not_found.",
        "args_model": RequestReportArgs,
    },
}


def get_tool_metadata(name: str) -> dict[str, Any] | None:
    """None means DENY."""
    return TOOL_REGISTRY.get(name)


def parameters_schema(meta: dict[str, Any]) -> dict[str, Any]:
    schema = meta["args_model"].model_json_schema()
    if not meta.get("batch"):
        return schema
    return {"type": "object", "additionalProperties": False, "required": ["entries"],
            "properties": {"entries": {"type": "array", "minItems": 1, "items": schema}}}


def openai_tools() -> list[dict[str, Any]]:
    """The registry in the OpenAI / OpenRouter `tools` format."""
    return [{"type": "function",
             "function": {"name": name, "description": meta["description"],
                          "parameters": parameters_schema(meta)}}
            for name, meta in TOOL_REGISTRY.items()]


if __name__ == "__main__":
    print("read_file    ->", get_tool_metadata("read_file")["args_model"].model_json_schema()["required"])
    print("write_file   ->", get_tool_metadata("write_file"), "(None = deny)")
