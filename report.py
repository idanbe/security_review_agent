"""
Report - Decision 10, §8 write_report

report.json is the source of truth and must pass report.schema.json.
report.md is a pure rendering of that JSON, so it can't say anything the JSON doesn't.
Rule 12: only a run in `reporting` can write a report.
Rule 13: no report.md when report.json fails the schema.

Run: uv run report.py
"""

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from output import OutputWriter
from state import SECTIONS, AgentState

REPORT_SCHEMA = json.loads((Path(__file__).parent / "report.schema.json").read_text())
_VALIDATOR = Draft202012Validator(REPORT_SCHEMA)

_SECTION_TITLES = {
    "project": "Project",
    "entry_points": "Entry points",
    "trust_boundaries": "Trust boundaries",
    "secrets_config": "Secrets and configuration",
    "dependencies": "Dependencies",
}


def build_report(state: AgentState) -> dict[str, Any]:
    return {
        "run_id": state.run_id,
        "stop_reason": state.stop_reason,
        "attack_surface": {s: state.attack_surface[s] for s in SECTIONS},
        "observations": list(state.observations),
        "errors": list(state.errors),
    }


def validate_report(report: dict[str, Any]) -> list[str]:
    return [f'{"/".join(str(p) for p in e.path) or "report"}: {e.message}'
            for e in _VALIDATOR.iter_errors(report)]


def render_markdown(report: dict[str, Any]) -> str:
    out = ["# Security Review Report", "",
           f'- Run: `{report["run_id"]}`',
           f'- Stop reason: `{report["stop_reason"]}`', "",
           "## Attack Surface", ""]
    for section in SECTIONS:
        value = report["attack_surface"][section]
        out.append(f"### {_SECTION_TITLES[section]}")
        if isinstance(value, dict):
            out.append(f'Not found. Checked: {", ".join(value["paths_checked"])}')
        elif not value:
            out.append("Not covered before the run stopped.")
        else:
            out += [f'- {e["summary"]} — `{e["path"]}:{e["start_line"]}-{e["end_line"]}` '
                    f'(read {e["read_id"]})' for e in value]
        out.append("")

    out += ["## Observations", ""]
    if not report["observations"]:
        out += ["No observations recorded.", ""]
    for n, o in enumerate(report["observations"], 1):
        out += [f'### {n}. {o["title"]} [{o["confidence"]}]',
                f'`{o["path"]}:{o["start_line"]}-{o["end_line"]}`', "",
                o["description"], "",
                f'Evidence: read {o["read_id"]}', ""]

    if report["errors"]:
        out += ["## Errors", ""]
        out += [f'- {e["source"]} `{e["code"]}`: {e["reason"]}' for e in report["errors"]]
        out.append("")
    return "\n".join(out)


def write_report(state: AgentState, writer: OutputWriter) -> str:
    """Returns REPORT_WRITTEN or REPORT_WRITE_FAILED. Never raises on write problems."""
    if state.status != "reporting":
        raise RuntimeError(f"write_report called in status {state.status!r} (Rule 12)")
    report = build_report(state)
    schema_errors = validate_report(report)
    if schema_errors:
        report["report_failure"] = {"reason": "schema_invalid", "schema_errors": schema_errors}
    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    try:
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
    s = AgentState.new()
    s.status, s.stop_reason = "reporting", "agent_finished"
    s.observations.append({"title": "Debug mode on", "description": "app.run(debug=True)",
                           "path": "app.py", "start_line": 40, "end_line": 41,
                           "confidence": "medium", "read_id": "tool-3"})
    r = build_report(s)
    print("schema errors:", validate_report(r))
    print(render_markdown(r))
