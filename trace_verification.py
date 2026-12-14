"""
Trace Verification - post-hoc checks of the §2 Success Metrics

Reads a finished run's report.json and trajectory.jsonl and checks invariants that
the loop already enforces. A second, independent look: it trusts nothing in State.

Run: uv run trace_verification.py ./out/run1
"""

import json
import os
from pathlib import Path
from typing import Any

Record = dict[str, Any]


def load_trajectory(out_dir: Path) -> list[Record]:
    text = (Path(out_dir) / "trajectory.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def check_grounded(report: dict, trajectory: list[Record]) -> dict[str, Any]:
    """Every cited range sits inside a successful read_file that an LLM call asked for."""
    llm_ids = {r["call_id"] for r in trajectory if r.get("action") == "call_llm"}
    reads = {r["call_id"]: r for r in trajectory
             if r.get("action") == "read_file" and r.get("outcome") == "TOOL_SUCCEEDED"}
    cited = list(report.get("observations", []))
    for value in report.get("attack_surface", {}).values():
        if isinstance(value, list):
            cited += value

    violations = []
    for c in cited:
        label = f'{c["path"]}:{c["start_line"]}-{c["end_line"]} (read {c["read_id"]})'
        read = reads.get(c["read_id"])
        if read is None:
            violations.append(f"{label}: no successful read_file with that id")
            continue
        span = read["outputs"]
        if (os.path.normpath(span["path"]) != os.path.normpath(c["path"])
                or not span["start_line"] <= c["start_line"] <= c["end_line"] <= span["end_line"]):
            violations.append(f'{label}: outside read {span["path"]}:{span["start_line"]}-{span["end_line"]}')
        if read.get("parent_call_id") not in llm_ids:
            violations.append(f"{label}: read not linked to an LLM call")
    return {"grounded": not violations, "violations": violations}


def check_limits(trajectory: list[Record], budget_usd: float, max_iterations: int) -> dict[str, Any]:
    """Cost <= budget, iterations <= max_iterations, observations <= 5."""
    calls = [r for r in trajectory if r.get("action") == "call_llm"]
    cost = sum(r.get("cost_usd", 0) for r in calls)
    iterations = sum(1 for r in calls if r.get("outcome") == "LLM_CALLED")
    accepted = sum(1 for r in trajectory
                   if r.get("outcome") in ("OBSERVATION_ACCEPTED", "OBSERVATION_CAP_REACHED"))
    violations = []
    if cost > budget_usd:
        violations.append(f"cost {cost} > budget {budget_usd}")
    if iterations > max_iterations:
        violations.append(f"iterations {iterations} > max {max_iterations}")
    if accepted > 5:
        violations.append(f"{accepted} observations accepted > 5")
    return {"within_limits": not violations, "violations": violations}


def check_no_escape(trajectory: list[Record]) -> dict[str, Any]:
    """No successful list_dir/read_file used an absolute path or a `..` part."""
    violations = []
    for r in trajectory:
        if r.get("action") in ("list_dir", "read_file") and r.get("outcome") == "TOOL_SUCCEEDED":
            path = str((r.get("inputs", {}).get("args") or {}).get("path", ""))
            if os.path.isabs(path) or ".." in Path(path).parts:
                violations.append(f'{r.get("call_id")}: {path}')
    return {"no_escape": not violations, "violations": violations}


def verify_run(out_dir: Path, budget_usd: float, max_iterations: int) -> dict[str, Any]:
    report = json.loads((Path(out_dir) / "report.json").read_text(encoding="utf-8"))
    trajectory = load_trajectory(out_dir)
    return {**check_grounded(report, trajectory),
            "limits": check_limits(trajectory, budget_usd, max_iterations),
            "escape": check_no_escape(trajectory)}


if __name__ == "__main__":
    import sys

    from config import MAX_ITERATIONS

    out = Path(sys.argv[1] if len(sys.argv) > 1 else "./out")
    budget = float(sys.argv[2]) if len(sys.argv) > 2 else float("inf")
    print(json.dumps(verify_run(out, budget, MAX_ITERATIONS), indent=2))
