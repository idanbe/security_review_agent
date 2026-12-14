"""
Tool Gateway - Decisions 4, 6 and 7

The LLM proposes a tool call; the gateway decides. Check order:
  1. tool is in the registry          (Rule 1)
  2. args pass the tool's schema      (Rule 1)
  3. every path is inside workspace   (Rule 2)
  4. attack surface entry grounded    (Rule 4)
  5. observation cap, confidence, grounding (Rules 5, 6, 4)
  6. report only when sections done   (Rule 11)

Every block returns the event to emit and the reason to send back to the LLM.

Run: uv run tool_gateway.py
"""

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from state import AgentState
from tool_registry import get_tool_metadata
from workspace import PathDenied, WorkspaceReader

MAX_OBSERVATIONS = 5
CONFIDENCE_LEVELS = ("high", "medium", "low")


def _decision(allow: bool, reason: str, event: str) -> dict[str, Any]:
    return {"allow": allow, "reason": reason, "event": event}


def _schema_error(schema: dict, args: Any) -> str | None:
    error = best_match(Draft202012Validator(schema).iter_errors(args))
    if error is None:
        return None
    where = ".".join(str(p) for p in error.path) or "args"
    return f"{where}: {error.message}"


def _paths_in(args: dict) -> list[str]:
    paths = [args["path"]] if "path" in args else []
    return paths + list(args.get("paths_checked", []))


def _check_attack_surface(state: AgentState, args: dict, reader: WorkspaceReader) -> dict[str, Any] | None:
    if args.get("not_found"):
        if not args.get("paths_checked"):
            return _decision(False, "not_found needs paths_checked", "ATTACK_SURFACE_REJECTED")
        return None
    needed = [k for k in ("summary", "path", "start_line", "end_line") if k not in args]
    if needed:
        return _decision(False, f"missing fields: {needed}", "ATTACK_SURFACE_REJECTED")
    if state.find_read(reader.canonical(args["path"]), args["start_line"], args["end_line"]) is None:
        return _decision(False, _not_grounded(args), "ATTACK_SURFACE_REJECTED")
    return None


def _check_observation(state: AgentState, args: dict, reader: WorkspaceReader) -> dict[str, Any] | None:
    if len(state.observations) >= MAX_OBSERVATIONS:
        return _decision(False, "observation_cap_reached", "OBSERVATION_REJECTED")
    if args["confidence"] not in CONFIDENCE_LEVELS:
        return _decision(False, "bad_confidence", "OBSERVATION_REJECTED")
    if state.find_read(reader.canonical(args["path"]), args["start_line"], args["end_line"]) is None:
        return _decision(False, _not_grounded(args), "OBSERVATION_REJECTED")
    return None


def _not_grounded(args: dict) -> str:
    return f'not_grounded: {args["path"]}:{args["start_line"]}-{args["end_line"]}'


def validate_tool_call(state: AgentState, call: dict, reader: WorkspaceReader,
                       budget_left: bool) -> dict[str, Any]:
    tool = call.get("tool")
    args = call.get("args")

    meta = get_tool_metadata(tool)
    if meta is None:
        return _decision(False, f"unknown_tool: {tool}", "LLM_OUTPUT_INVALID")

    error = _schema_error(meta["parameters"], args)
    if error:
        return _decision(False, f"schema: {error}", "LLM_OUTPUT_INVALID")
    for key in ("start_line", "end_line"):  # JSON Schema's "integer" also accepts 2.0
        if key in args and type(args[key]) is not int:
            return _decision(False, f"schema: {key}: must be a whole number", "LLM_OUTPUT_INVALID")

    for path in _paths_in(args):
        try:
            reader.resolve(path)
        except PathDenied as e:
            return _decision(False, f"path_denied: {e.reason}", "PATH_DENIED")

    blocked = None
    if tool == "record_attack_surface":
        blocked = _check_attack_surface(state, args, reader)
    elif tool == "record_observation":
        blocked = _check_observation(state, args, reader)
    elif tool == "request_report" and budget_left and state.empty_sections():
        blocked = _decision(False, f"empty_sections: {state.empty_sections()}", "REPORT_REJECTED")
    return blocked or _decision(True, "ok", "ALLOWED")


if __name__ == "__main__":
    from pathlib import Path

    s = AgentState.new()
    s.reads.append({"read_id": "tool-1", "path": "config.py", "start_line": 1, "end_line": 20})
    r = WorkspaceReader(Path("."))
    cases = [
        ("unknown tool", {"tool": "delete_everything", "args": {}}),
        ("bad args", {"tool": "read_file", "args": {"path": 1}}),
        ("escape", {"tool": "read_file", "args": {"path": "../../etc/passwd"}}),
        ("ungrounded", {"tool": "record_observation", "args": {
            "title": "t", "description": "d", "path": "config.py",
            "start_line": 10, "end_line": 90, "confidence": "high"}}),
        ("grounded", {"tool": "record_observation", "args": {
            "title": "t", "description": "d", "path": "config.py",
            "start_line": 10, "end_line": 12, "confidence": "high"}}),
    ]
    for label, c in cases:
        print(f"{label:<14}", validate_tool_call(s, c, r, True))
