"""
Report - builds, validates and writes report.json and report.md

report.json is the source of truth and must pass the Report model below.
report.md is a pure rendering of that JSON, so it can't say anything the JSON doesn't.
Only a run in status `reporting` can write a report.
No report.md is written when report.json fails that model, so the two never disagree.

Run: uv run report.py
"""

import json
import shlex
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from config import CONFIDENCE_LEVELS, MAX_OBSERVATIONS
from output import OutputWriter
from state import SECTIONS, STOP_REASONS, AgentState
from strict_model import LineNumber, StrictModel, validation_errors


TRAJECTORY_NAME = "trajectory.jsonl"


# --- the shape of report.json ----------------------------------------------------------

class Citation(StrictModel):
    """Every claim points at lines of a file and at the read that showed them."""
    path: str
    start_line: LineNumber
    end_line: LineNumber
    read_id: str


class AttackSurfaceEntry(Citation):
    summary: str


class NotFound(StrictModel):
    not_found: Literal[True]
    paths_checked: list[str] = Field(min_length=1)


Section = list[AttackSurfaceEntry] | NotFound  # an empty list: not covered before the run stopped


class AttackSurface(StrictModel):
    project: Section
    entry_points: Section
    trust_boundaries: Section
    secrets_config: Section
    dependencies: Section


class Observation(Citation):
    title: str
    description: str
    confidence: Literal[*CONFIDENCE_LEVELS]


class ReportError(StrictModel):
    source: Literal["llm", "tool", "validator"]
    code: str | int | None
    reason: str


class Report(StrictModel):
    run_id: str
    stop_reason: Literal[*STOP_REASONS]
    attack_surface: AttackSurface
    observations: list[Observation] = Field(max_length=MAX_OBSERVATIONS)
    errors: list[ReportError]
    trajectory_path: str = TRAJECTORY_NAME  # the full path, for the command in report.md; older reports have none


# --- build, validate, render, write ------------------------------------------------------

_SECTION_TITLES = {
    "project": "Project",
    "entry_points": "Entry points",
    "trust_boundaries": "Trust boundaries",
    "secrets_config": "Secrets and configuration",
    "dependencies": "Dependencies",
}


def build_report(state: AgentState, trajectory_path: Path) -> dict[str, Any]:
    return {
        "run_id": state.run_id,
        "stop_reason": state.stop_reason,
        "attack_surface": {section: state.attack_surface[section] for section in SECTIONS},
        "observations": list(state.observations),
        "errors": list(state.errors),
        "trajectory_path": str(trajectory_path.resolve()),
    }


def validate_report(report: dict[str, Any]) -> list[str]:
    return validation_errors(Report, report)


def one_line(text: str) -> str:
    """Model-written text in a heading or list item: newlines can't start new Markdown blocks."""
    return " ".join(str(text).split())


def how_to_check(report: dict[str, Any]) -> list[str]:
    """Steps for a reader, with an id from this report as the example. A read_id is the call_id of the
    trajectory step that read the cited lines."""
    entries = [entry for value in report["attack_surface"].values() if isinstance(value, list) for entry in value]
    claims = report["observations"] + entries
    if not claims:
        return []
    example = claims[0]["read_id"]
    trajectory_path = shlex.quote(report.get("trajectory_path", TRAJECTORY_NAME))
    return ["## How to check a claim", "",
            f"Every claim gives a file, line numbers and a step id, such as `{example}`.", "",
            "1. **See the code:** open the file at those lines.",
            "2. **See what the agent read:** open `trajectory.jsonl`, next to this report, and search (Ctrl+F) for "
            f"`\"call_id\": \"{example}\"`. Put the id of your claim in place of `{example}`. "
            "There is one match: the step where the agent read the file.",
            "3. **Or print that step as readable text:** run this in a terminal:", "",
            "```bash", f"jq -r 'select(.call_id == \"{example}\").outputs.content' {trajectory_path}", "```", ""]


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# Security Review Report", "",
           f'- Run: `{report["run_id"]}`',
           f'- Stop reason: `{report["stop_reason"]}`', "",
           *how_to_check(report),
           "## Attack Surface", ""]
    for section in SECTIONS:
        value = report["attack_surface"][section]
        lines.append(f"### {_SECTION_TITLES[section]}")
        if isinstance(value, dict):
            lines.append(f'Not found. Checked: {", ".join(one_line(path) for path in value["paths_checked"])}')
        elif not value:
            lines.append("Not covered before the run stopped.")
        else:
            lines += [f'- {one_line(entry["summary"])} — '
                      f'`{one_line(entry["path"])}:{entry["start_line"]}-{entry["end_line"]}` '
                      f'(step `{entry["read_id"]}`)' for entry in value]
        lines.append("")

    lines += ["## Observations", ""]
    if not report["observations"]:
        lines += ["No observations recorded.", ""]
    for number, observation in enumerate(report["observations"], 1):
        lines += [f'### {number}. {one_line(observation["title"])} [{observation["confidence"]}]',
                  f'`{one_line(observation["path"])}:{observation["start_line"]}-{observation["end_line"]}`', "",
                  observation["description"], "",
                  f'Evidence: step `{observation["read_id"]}` in `trajectory.jsonl`', ""]

    if report["errors"]:
        lines += ["## Errors", ""]
        lines += [f'- {error["source"]} `{error["code"]}`: {error["reason"]}' for error in report["errors"]]
        lines.append("")
    return "\n".join(lines)


def write_report(state: AgentState, writer: OutputWriter) -> str:
    """Returns REPORT_WRITTEN or REPORT_WRITE_FAILED. Never raises on write problems."""
    if state.status != "reporting":
        raise RuntimeError(f"write_report called in status {state.status!r}; only `reporting` may write")
    report = build_report(state, writer.trajectory_path)
    schema_errors = validate_report(report)
    if schema_errors:
        report["report_failure"] = {"reason": "schema_invalid", "schema_errors": schema_errors}
    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    try:
        # A report.md from an earlier run must never sit next to a new, failed report.json.
        (writer.out_dir / "report.md").unlink(missing_ok=True)
        writer.write_atomic("report.json", text)
        if not schema_errors:
            writer.write_atomic("report.md", render_markdown(report))
    except OSError:
        print(text)  # last resort: the partial report still reaches the user
        state.report_status = "failed"
        return "REPORT_WRITE_FAILED"
    state.report_status = "failed" if schema_errors else "written"
    return "REPORT_WRITE_FAILED" if schema_errors else "REPORT_WRITTEN"


if __name__ == "__main__":
    demo_state = AgentState.new()
    demo_state.status, demo_state.stop_reason = "reporting", "agent_finished"
    demo_state.observations.append({"title": "Debug mode on", "description": "app.run(debug=True)",
                           "path": "app.py", "start_line": 40, "end_line": 41,
                           "confidence": "medium", "read_id": "tool-3"})
    demo_report = build_report(demo_state, Path(TRAJECTORY_NAME))
    print("schema errors:", validate_report(demo_report))
    print(render_markdown(demo_report))
