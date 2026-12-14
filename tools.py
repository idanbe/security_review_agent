"""
Tool Execution

Reached ONLY after pre_tool_guardrail() allowed the call.
Each tool does one job and returns (event, raw_output). The raw output then goes through
post_tool_guardrail() before anything reaches the LLM.

Run: uv run tools.py
"""

from typing import Any, Callable

from config import MAX_OBSERVATIONS
from state import AgentState
from workspace import ToolFailed, WorkspaceReader

ToolResult = tuple[str, dict[str, Any]]


def list_dir(args: dict, state: AgentState, reader: WorkspaceReader, call_id: str) -> ToolResult:
    listing = reader.list_dir(args["path"])
    real_path = reader.canonical(args["path"])
    if real_path not in state.listed_dirs:
        state.listed_dirs.append(real_path)
    return "TOOL_SUCCEEDED", listing


def read_file(args: dict, state: AgentState, reader: WorkspaceReader, call_id: str) -> ToolResult:
    file_slice = reader.read_file(args["path"], args.get("start_line", 1), args.get("end_line"))
    real_path = reader.canonical(args["path"])  # `link/../x` is stored as the file actually read
    # The ledger keeps the clamped range: grounding never trusts lines that don't exist.
    state.reads.append({"read_id": call_id, "path": real_path,
                        "start_line": file_slice["start_line"], "end_line": file_slice["end_line"]})
    return "TOOL_SUCCEEDED", {**file_slice, "read_id": call_id, "path": real_path}


def record_attack_surface(args: dict, state: AgentState, reader: WorkspaceReader, call_id: str) -> ToolResult:
    section = args["section"]
    if args.get("not_found"):
        state.attack_surface[section] = {"not_found": True, "paths_checked": list(args["paths_checked"])}
    else:
        if not isinstance(state.attack_surface[section], list):
            state.attack_surface[section] = []  # an entry replaces an earlier not_found
        real_path = reader.canonical(args["path"])
        state.attack_surface[section].append({
            "summary": args["summary"], "path": real_path,
            "start_line": args["start_line"], "end_line": args["end_line"],
            "read_id": state.find_read(real_path, args["start_line"], args["end_line"]),
        })
    return "ATTACK_SURFACE_RECORDED", {"ok": True, "empty_sections": state.empty_sections()}


def record_observation(args: dict, state: AgentState, reader: WorkspaceReader, call_id: str) -> ToolResult:
    real_path = reader.canonical(args["path"])
    state.observations.append({
        "title": args["title"], "description": args["description"], "path": real_path,
        "start_line": args["start_line"], "end_line": args["end_line"],
        "confidence": args["confidence"],
        "read_id": state.find_read(real_path, args["start_line"], args["end_line"]),
    })
    output = {"ok": True, "observations": len(state.observations), "empty_sections": state.empty_sections()}
    if len(state.observations) >= MAX_OBSERVATIONS and not state.empty_sections():
        return "OBSERVATION_CAP_REACHED", output  # the 5th finding ends the run: the report is full
    return "OBSERVATION_ACCEPTED", output


def request_report(args: dict, state: AgentState, reader: WorkspaceReader, call_id: str) -> ToolResult:
    return "REPORT_REQUESTED", {"ok": True}


TOOL_IMPLEMENTATIONS: dict[str, Callable[..., ToolResult]] = {
    "list_dir": list_dir,
    "read_file": read_file,
    "record_attack_surface": record_attack_surface,
    "record_observation": record_observation,
    "request_report": request_report,
}


def run_tool(tool_name: str, args: dict, state: AgentState, reader: WorkspaceReader, call_id: str) -> ToolResult:
    implementation = TOOL_IMPLEMENTATIONS.get(tool_name)
    if implementation is None:
        raise RuntimeError(f"unregistered tool reached execution: {tool_name}")
    try:
        event, output = implementation(args, state, reader, call_id)
    except ToolFailed as failure:
        return "TOOL_FAILED", {"error": failure.reason}
    # The invalid-output limit counts mistakes *in a row*: any accepted tool call breaks the row.
    # A TOOL_FAILED returned above leaves the count alone: it is not the LLM's mistake.
    state.llm_invalid_output_count = 0
    return event, output


if __name__ == "__main__":
    from pathlib import Path

    demo_state = AgentState.new()
    demo_reader = WorkspaceReader(Path("."))
    print(run_tool("read_file", {"path": "config.py", "start_line": 1, "end_line": 4}, demo_state, demo_reader, "tool-1"))
    print("reads:", demo_state.reads)
    print(run_tool("read_file", {"path": "missing.py"}, demo_state, demo_reader, "tool-2"))
