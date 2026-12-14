"""
Pre-Tool Guardrail

The LLM proposes a tool call; this guardrail decides whether it runs. Check order:
  1. exists in registry        - an invented tool never runs
  2. schema validation         - arguments match the tool's JSON schema exactly
  3. paths inside workspace    - no absolute path, `..` escape or symlink pointing out
  4. attack surface grounding  - an entry cites lines the agent actually read
  5. observation rules         - at most 5, a valid confidence, cited lines actually read
  6. report readiness          - every attack surface section is filled or marked not found

Every block returns the event to emit and the reason to send back to the LLM.

Run: uv run pre_tool_guardrail.py
"""

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from config import CONFIDENCE_LEVELS, MAX_OBSERVATIONS
from state import AgentState
from tool_registry import get_tool_metadata
from workspace import PathDenied, WorkspaceReader

LINE_FIELDS = ("start_line", "end_line")
ATTACK_SURFACE_ENTRY_FIELDS = ("summary", "path", "start_line", "end_line")

Decision = dict[str, Any]


def _decision(allow: bool, reason: str, event: str) -> Decision:
    return {"allow": allow, "reason": reason, "event": event}


# --- individual checks ------------------------------------------------------------

def validate_tool_args(tool_schema: dict, args: Any) -> str | None:
    """Return a readable schema error, or None when the args are valid."""
    error = best_match(Draft202012Validator(tool_schema).iter_errors(args))
    if error is not None:
        location = ".".join(str(part) for part in error.path) or "args"
        return f"{location}: {error.message}"
    for field_name in LINE_FIELDS:  # JSON Schema's "integer" also accepts 2.0
        if field_name in args and type(args[field_name]) is not int:
            return f"{field_name}: must be a whole number"
    return None


def find_denied_path(args: dict, reader: WorkspaceReader) -> str | None:
    """Return the PathDenied reason for the first path outside the workspace, else None."""
    paths = [args["path"]] if "path" in args else []
    paths += list(args.get("paths_checked", []))
    for path in paths:
        try:
            reader.resolve(path)
        except PathDenied as denied:
            return denied.reason
    return None


def is_grounded(state: AgentState, args: dict, reader: WorkspaceReader) -> bool:
    """The cited lines sit inside a range the agent actually read: no claim without evidence."""
    real_path = reader.canonical(args["path"])
    return state.find_read(real_path, args["start_line"], args["end_line"]) is not None


def not_grounded_reason(args: dict) -> str:
    return f'not_grounded: {args["path"]}:{args["start_line"]}-{args["end_line"]}'


def check_not_found(state: AgentState, args: dict, reader: WorkspaceReader) -> Decision | None:
    """not_found is a claim too: it may only cite paths the agent listed or read, and never
    erase entries already recorded for the section."""
    section = args["section"]
    if not args.get("paths_checked"):
        return _decision(False, "not_found needs paths_checked", "ATTACK_SURFACE_REJECTED")
    if isinstance(state.attack_surface[section], list) and state.attack_surface[section]:
        return _decision(False, f"section_has_entries: {section}", "ATTACK_SURFACE_REJECTED")
    looked_at = set(state.listed_dirs) | {read["path"] for read in state.reads}
    never_looked_at = [path for path in args["paths_checked"] if reader.canonical(path) not in looked_at]
    if never_looked_at:
        return _decision(False, f"paths_not_listed_or_read: {never_looked_at}", "ATTACK_SURFACE_REJECTED")
    return None


def check_attack_surface(state: AgentState, args: dict, reader: WorkspaceReader) -> Decision | None:
    if args.get("not_found"):
        return check_not_found(state, args, reader)
    missing_fields = [name for name in ATTACK_SURFACE_ENTRY_FIELDS if name not in args]
    if missing_fields:
        return _decision(False, f"missing fields: {missing_fields}", "ATTACK_SURFACE_REJECTED")
    if not is_grounded(state, args, reader):
        return _decision(False, not_grounded_reason(args), "ATTACK_SURFACE_REJECTED")
    return None


def check_observation(state: AgentState, args: dict, reader: WorkspaceReader) -> Decision | None:
    if len(state.observations) >= MAX_OBSERVATIONS:
        return _decision(False, "observation_cap_reached", "OBSERVATION_REJECTED")
    if args["confidence"] not in CONFIDENCE_LEVELS:
        return _decision(False, "bad_confidence", "OBSERVATION_REJECTED")
    if not is_grounded(state, args, reader):
        return _decision(False, not_grounded_reason(args), "OBSERVATION_REJECTED")
    return None


def check_report_ready(state: AgentState) -> Decision | None:
    # A report with empty sections is allowed only when the budget is gone. The loop stops before
    # an LLM call it can't afford, so a request_report always arrives with budget left.
    empty_sections = state.empty_sections()
    if empty_sections:
        return _decision(False, f"empty_sections: {empty_sections}", "REPORT_REJECTED")
    return None


# --- the guardrail ------------------------------------------------------------------

def pre_tool_guardrail(state: AgentState, tool_call: dict, reader: WorkspaceReader) -> Decision:
    tool_name = tool_call.get("tool")
    args = tool_call.get("args")

    # registry - fail closed on anything unregistered
    tool_metadata = get_tool_metadata(tool_name)
    if tool_metadata is None:
        return _decision(False, f"unknown_tool: {tool_name}", "LLM_OUTPUT_INVALID")

    # schema
    schema_error = validate_tool_args(tool_metadata["parameters"], args)
    if schema_error:
        return _decision(False, f"schema: {schema_error}", "LLM_OUTPUT_INVALID")

    # workspace boundary
    denied_reason = find_denied_path(args, reader)
    if denied_reason:
        return _decision(False, f"path_denied: {denied_reason}", "PATH_DENIED")

    # tool-specific rules
    blocked = None
    if tool_name == "record_attack_surface":
        blocked = check_attack_surface(state, args, reader)
    elif tool_name == "record_observation":
        blocked = check_observation(state, args, reader)
    elif tool_name == "request_report":
        blocked = check_report_ready(state)
    return blocked or _decision(True, "ok", "ALLOWED")


if __name__ == "__main__":
    from pathlib import Path

    demo_state = AgentState.new()
    demo_state.reads.append({"read_id": "tool-1", "path": "config.py", "start_line": 1, "end_line": 20})
    demo_reader = WorkspaceReader(Path("."))
    observation = {"title": "t", "description": "d", "path": "config.py", "confidence": "high"}
    cases = [
        ("unknown tool", {"tool": "delete_everything", "args": {}}),
        ("bad args", {"tool": "read_file", "args": {"path": 1}}),
        ("escape", {"tool": "read_file", "args": {"path": "../../etc/passwd"}}),
        ("ungrounded", {"tool": "record_observation", "args": {**observation, "start_line": 10, "end_line": 90}}),
        ("grounded", {"tool": "record_observation", "args": {**observation, "start_line": 10, "end_line": 12}}),
    ]
    for label, tool_call in cases:
        print(f"{label:<14}", pre_tool_guardrail(demo_state, tool_call, demo_reader))
