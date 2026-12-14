"""
Pre-Tool Guardrail - Decisions 4, 6 and 7

The LLM proposes a tool call; this guardrail decides whether it runs. Check order:
  1. exists in registry        (Rule 1)
  2. schema validation         (Rule 1)
  3. paths inside workspace    (Rule 2)
  4. attack surface grounding  (Rule 4)
  5. observation cap, confidence, grounding (Rules 5, 6, 4)
  6. report only when every section is done (Rule 11)

Every block returns the event to emit and the reason to send back to the LLM.

Run: uv run pre_tool_guardrail.py
"""

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from state import AgentState
from tool_registry import get_tool_metadata
from workspace import PathDenied, WorkspaceReader

MAX_OBSERVATIONS = 5
CONFIDENCE_LEVELS = ("high", "medium", "low")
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
    """The cited lines sit inside a range the agent actually read (Rule 4)."""
    real_path = reader.canonical(args["path"])
    return state.find_read(real_path, args["start_line"], args["end_line"]) is not None


def not_grounded_reason(args: dict) -> str:
    return f'not_grounded: {args["path"]}:{args["start_line"]}-{args["end_line"]}'


def check_attack_surface(state: AgentState, args: dict, reader: WorkspaceReader) -> Decision | None:
    if args.get("not_found"):
        if not args.get("paths_checked"):
            return _decision(False, "not_found needs paths_checked", "ATTACK_SURFACE_REJECTED")
        return None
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


def check_report_ready(state: AgentState, budget_left: bool) -> Decision | None:
    empty_sections = state.empty_sections()
    if budget_left and empty_sections:
        return _decision(False, f"empty_sections: {empty_sections}", "REPORT_REJECTED")
    return None


# --- the guardrail ------------------------------------------------------------------

def pre_tool_guardrail(state: AgentState, tool_call: dict, reader: WorkspaceReader,
                       budget_left: bool) -> Decision:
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
    tool_checks = {
        "record_attack_surface": lambda: check_attack_surface(state, args, reader),
        "record_observation": lambda: check_observation(state, args, reader),
        "request_report": lambda: check_report_ready(state, budget_left),
    }
    blocked = tool_checks.get(tool_name, lambda: None)()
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
        print(f"{label:<14}", pre_tool_guardrail(demo_state, tool_call, demo_reader, True))
