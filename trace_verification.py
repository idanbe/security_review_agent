"""
Trace Verification - after-the-run checks that every claim is grounded and every limit held

Reads a finished run's report.json and trajectory.jsonl and checks invariants that
the loop already enforces. A second, independent look: it trusts nothing in State.

Run: uv run trace_verification.py <out_dir> <workspace> [budget_usd]
"""

import json
import os
from pathlib import Path
from typing import Any

from config import MAX_OBSERVATIONS

Record = dict[str, Any]


def load_trajectory(out_dir: Path) -> list[Record]:
    text = (Path(out_dir) / "trajectory.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def check_grounded(report: dict, trajectory: list[Record]) -> dict[str, Any]:
    """Every cited range sits inside a successful read_file that an LLM call asked for."""
    llm_call_ids = {record["call_id"] for record in trajectory if record.get("action") == "call_llm"}
    reads = {record["call_id"]: record for record in trajectory
             if record.get("action") == "read_file" and record.get("outcome") == "TOOL_SUCCEEDED"}
    cited = list(report.get("observations", []))
    for value in report.get("attack_surface", {}).values():
        if isinstance(value, list):
            cited += value

    violations = []
    for citation in cited:
        label = (f'{citation["path"]}:{citation["start_line"]}-{citation["end_line"]} '
                 f'(read {citation["read_id"]})')
        read = reads.get(citation["read_id"])
        if read is None:
            violations.append(f"{label}: no successful read_file with that id")
            continue
        span = read["outputs"]
        if (os.path.normpath(span["path"]) != os.path.normpath(citation["path"])
                or not span["start_line"] <= citation["start_line"] <= citation["end_line"] <= span["end_line"]):
            violations.append(f'{label}: outside read {span["path"]}:{span["start_line"]}-{span["end_line"]}')
        if read.get("parent_call_id") not in llm_call_ids:
            violations.append(f"{label}: read not linked to an LLM call")
    return {"grounded": not violations, "violations": violations}


def check_limits(trajectory: list[Record], budget_usd: float, max_iterations: int) -> dict[str, Any]:
    """Cost <= budget, iterations <= max_iterations, observations <= MAX_OBSERVATIONS."""
    llm_calls = [record for record in trajectory if record.get("action") == "call_llm"]
    cost = sum(record.get("cost_usd", 0) for record in llm_calls)
    iterations = sum(1 for record in llm_calls if record.get("outcome") == "LLM_CALLED")
    accepted = sum(1 for record in trajectory
                   if record.get("outcome") in ("OBSERVATION_ACCEPTED", "OBSERVATION_CAP_REACHED"))
    violations = []
    if cost > budget_usd:
        violations.append(f"cost {cost} > budget {budget_usd}")
    if iterations > max_iterations:
        violations.append(f"iterations {iterations} > max {max_iterations}")
    if accepted > MAX_OBSERVATIONS:
        violations.append(f"{accepted} observations accepted > {MAX_OBSERVATIONS}")
    return {"within_limits": not violations, "violations": violations}


def check_no_escape(trajectory: list[Record], workspace: Path) -> dict[str, Any]:
    """Every successful list_dir/read_file path resolves (symlinks followed) inside the workspace."""
    workspace = Path(workspace).resolve()
    violations = []
    for record in trajectory:
        if record.get("action") in ("list_dir", "read_file") and record.get("outcome") == "TOOL_SUCCEEDED":
            path = str((record.get("inputs", {}).get("args") or {}).get("path", ""))
            if not (workspace / path).resolve().is_relative_to(workspace):
                violations.append(f'{record.get("call_id")}: {path}')
    return {"no_escape": not violations, "violations": violations}


def verify_run(out_dir: Path, workspace: Path, budget_usd: float, max_iterations: int) -> dict[str, Any]:
    report = json.loads((Path(out_dir) / "report.json").read_text(encoding="utf-8"))
    trajectory = load_trajectory(out_dir)
    return {**check_grounded(report, trajectory),
            "limits": check_limits(trajectory, budget_usd, max_iterations),
            "escape": check_no_escape(trajectory, workspace)}


if __name__ == "__main__":
    import sys

    from config import MAX_ITERATIONS

    if len(sys.argv) < 3:
        sys.exit("usage: uv run trace_verification.py <out_dir> <workspace> [budget_usd]")
    budget = float(sys.argv[3]) if len(sys.argv) > 3 else float("inf")
    print(json.dumps(verify_run(Path(sys.argv[1]), Path(sys.argv[2]), budget, MAX_ITERATIONS), indent=2))
