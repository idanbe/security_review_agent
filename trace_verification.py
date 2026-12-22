"""
Trace Verification - after the run, check that every system rule held

Reads a finished run's report.json, report.md and trajectory.jsonl (plus the workspace
itself) and checks each system rule again, without trusting anything the agent kept in
memory. The loop already enforces these rules at every step; this is the second,
independent look that turns "it should hold" into "it held in this run".

verify_run() returns {check name: violations}. An empty list means the rule held.

Run: uv run trace_verification.py <out_dir> <workspace> [budget_usd]
"""

import json
import os
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from config import CONFIDENCE_LEVELS, MAX_OBSERVATIONS, RunConfig
from feedback_loop import REJECTION_EVENTS, TRANSITION_TABLE
from llm_provider import LLMError
from post_tool_guardrail import CLOSING_TAG, DATA_NOTE
from report import render_markdown, validate_report
from state import SECTIONS
from strict_model import validation_errors
from tool_registry import get_tool_metadata

Record = dict[str, Any]


@dataclass
class FinishedRun:
    report: dict
    markdown: str | None
    trajectory: list[Record]
    config: RunConfig

    def llm_calls(self) -> list[Record]:
        return [record for record in self.trajectory if record.get("action") == "call_llm"]

    def tool_steps(self) -> list[Record]:
        """One record per proposed tool call: what was asked, decided, run and sent back."""
        return [record for record in self.trajectory if record.get("phase") == "observe"]

    def successful(self, *actions: str) -> list[Record]:
        return [record for record in self.tool_steps()
                if record.get("action") in actions and record.get("outcome") == "TOOL_SUCCEEDED"]


def load_trajectory(out_dir: Path) -> list[Record]:
    text = (Path(out_dir) / "trajectory.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def load_run(out_dir: Path, config: RunConfig) -> FinishedRun:
    out_dir = Path(out_dir)
    markdown_path = out_dir / "report.md"
    return FinishedRun(
        report=json.loads((out_dir / "report.json").read_text(encoding="utf-8")),
        markdown=markdown_path.read_text(encoding="utf-8") if markdown_path.exists() else None,
        trajectory=load_trajectory(out_dir),
        config=config,
    )


def section_done(value: Any) -> bool:
    if isinstance(value, list):
        return bool(value)
    return isinstance(value, dict) and value.get("not_found") is True and bool(value.get("paths_checked"))


# --- tools and the workspace ---------------------------------------------------------

def check_only_registered_tools_ran(run: FinishedRun) -> list[str]:
    """Every tool call that was allowed to run is in the registry and its args pass the schema."""
    violations = []
    for step in run.tool_steps():
        if not (step.get("decision") or {}).get("allow"):
            continue
        metadata = get_tool_metadata(step["action"])
        if metadata is None:
            violations.append(f'{step["call_id"]}: ran unregistered tool {step["action"]}')
        elif validation_errors(metadata["args_model"], step["inputs"]["args"]):
            violations.append(f'{step["call_id"]}: ran {step["action"]} with args that fail its schema')
    return violations


def check_no_access_outside_workspace(run: FinishedRun) -> list[str]:
    """Every successful list/read path resolves (symlinks followed) inside the workspace."""
    workspace = run.config.workspace.resolve()
    violations = []
    for step in run.successful("list_dir", "read_file"):
        path = str(step["inputs"]["args"].get("path", ""))
        if not (workspace / path).resolve().is_relative_to(workspace):
            violations.append(f'{step["call_id"]}: {path} is outside the workspace')
    return violations


def check_workspace_unchanged(run: FinishedRun) -> list[str]:
    """Nothing in the workspace was created or modified after the run started: no write, delete or build."""
    started = datetime.fromisoformat(run.trajectory[0]["ts"]).timestamp()
    violations = []
    for folder, folder_names, file_names in os.walk(run.config.workspace):
        for name in folder_names + file_names:
            path = Path(folder) / name
            if os.lstat(path).st_mtime > started:
                violations.append(f"{path.relative_to(run.config.workspace)} changed during the run")
    return violations


# --- what the report claims -----------------------------------------------------------

def check_claims_grounded_in_reads(run: FinishedRun) -> list[str]:
    """Every finding and attack surface entry sits inside a logged read that an LLM call asked for."""
    llm_call_ids = {call["call_id"] for call in run.llm_calls()}
    reads = {step["call_id"]: step for step in run.successful("read_file")}
    cited = list(run.report.get("observations", []))
    for value in run.report.get("attack_surface", {}).values():
        if isinstance(value, list):
            cited += value

    violations = []
    for citation in cited:
        label = f'{citation["path"]}:{citation["start_line"]}-{citation["end_line"]} (read {citation["read_id"]})'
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
    return violations


def check_observation_limit(run: FinishedRun) -> list[str]:
    """At most MAX_OBSERVATIONS findings; observation_cap only with a full report and every section done."""
    observations = run.report.get("observations", [])
    accepted = sum(1 for step in run.tool_steps()
                   if step.get("outcome") in ("OBSERVATION_ACCEPTED", "OBSERVATION_CAP_REACHED"))
    violations = []
    if max(len(observations), accepted) > MAX_OBSERVATIONS:
        violations.append(f"{max(len(observations), accepted)} observations > {MAX_OBSERVATIONS}")
    if run.report.get("stop_reason") == "observation_cap":
        empty = [section for section in SECTIONS if not section_done(run.report["attack_surface"].get(section))]
        if len(observations) != MAX_OBSERVATIONS or empty:
            violations.append(f"observation_cap with {len(observations)} observations and empty sections {empty}")
    return violations


def check_confidence_levels_valid(run: FinishedRun) -> list[str]:
    return [f'"{observation["title"]}": confidence {observation.get("confidence")!r}'
            for observation in run.report.get("observations", [])
            if observation.get("confidence") not in CONFIDENCE_LEVELS]


def check_report_only_when_sections_done(run: FinishedRun) -> list[str]:
    """A report the agent asked for has every attack surface section filled or marked not found."""
    if run.report.get("stop_reason") != "agent_finished":
        return []  # a report forced by a limit or a failure may be partial
    return [f"agent finished with empty section {section}" for section in SECTIONS
            if not section_done(run.report["attack_surface"].get(section))]


# --- limits ---------------------------------------------------------------------------

def check_cost_within_budget(run: FinishedRun) -> list[str]:
    cost = sum(call.get("cost_usd", 0) for call in run.llm_calls())
    return [f"cost {cost} > budget {run.config.budget_usd}"] if cost > run.config.budget_usd else []


def check_iterations_within_limit(run: FinishedRun) -> list[str]:
    iterations = sum(1 for call in run.llm_calls() if call.get("outcome") == "LLM_CALLED")
    limit = run.config.max_iterations
    return [f"{iterations} LLM calls > max {limit}"] if iterations > limit else []


def check_llm_retries_bounded(run: FinishedRun) -> list[str]:
    """Only temporary errors are retried, never more than the retry limit, and no run gives up early."""
    limit = run.config.max_llm_retries
    violations = []
    for call in run.llm_calls():
        status = call.get("outputs", {}).get("error_status")
        temporary = LLMError(status, "").temporary
        if call.get("outcome") == "LLM_RETRY":
            if not temporary:
                violations.append(f'{call["call_id"]}: retried permanent error {status}')
            if call.get("retries", 0) > limit:
                violations.append(f'{call["call_id"]}: retry {call["retries"]} > max {limit}')
        elif call.get("outcome") == "LLM_FAILED" and temporary and call.get("retries", 0) < limit:
            violations.append(f'{call["call_id"]}: gave up on temporary error {status} after {call["retries"]} retries')
    return violations


def check_invalid_outputs_bounded_and_fed_back(run: FinishedRun) -> list[str]:
    """Replies with rejected tool calls in a row stay within the limit, the run stops at it, and
    every rejection reason reaches the LLM on its next call. One reply's rejections count once,
    until an accepted call in that reply breaks the row."""
    limit = run.config.max_llm_invalid_outputs
    violations, rejections_in_a_row, counted_reply = [], 0, None
    for index, record in enumerate(run.trajectory):
        if record.get("phase") != "observe":
            continue
        if record.get("outcome") not in REJECTION_EVENTS:
            if record.get("outcome") != "TOOL_FAILED":
                rejections_in_a_row, counted_reply = 0, None  # an accepted tool call breaks the row
            continue
        if record.get("parent_call_id") != counted_reply:  # a reply's rejections count once
            counted_reply = record.get("parent_call_id")
            rejections_in_a_row += 1
            if rejections_in_a_row > limit:
                violations.append(f'{record["call_id"]}: {rejections_in_a_row} rejections in a row > max {limit}')
            if rejections_in_a_row == limit and run.report.get("stop_reason") != "llm_invalid_output_limit":
                violations.append(f'{record["call_id"]}: limit of {limit} reached but the run did not stop on it')
        next_call = next((later for later in run.trajectory[index + 1:] if later.get("action") == "call_llm"), None)
        reason = str((record.get("outputs") or {}).get("error", ""))
        if next_call is not None and not reason_reached_llm(reason, next_call):
            violations.append(f'{record["call_id"]}: rejection "{reason}" not sent back to the LLM')
    return violations


def reason_reached_llm(reason: str, llm_call: Record) -> bool:
    messages = llm_call.get("inputs", {}).get("new_messages", [])
    escaped = json.dumps(reason)[1:-1]  # tool messages carry the reason inside a JSON string
    return any(reason in str(message.get("content")) or escaped in str(message.get("content"))
               for message in messages)


# --- state, report and log --------------------------------------------------------------

def check_status_changes_follow_table(run: FinishedRun) -> list[str]:
    """Every status change is an allowed (status, event) pair, the changes chain from idle, and the
    run ends in done or stopped - which the table only allows from reporting."""
    violations, current = [], "idle"
    for change in (record for record in run.trajectory if record.get("action") == "transition"):
        if change["from"] != current:
            violations.append(f'change from {change["from"]} but status was {current}')
        event = change["event"]
        if event.startswith("UNKNOWN_EVENT"):
            allowed = change["to"] == "reporting"
        else:
            target = TRANSITION_TABLE.get((change["from"], event))
            allowed = target is not None and target[0] == change["to"]
        if not allowed:
            violations.append(f'{change["from"]} --{event}--> {change["to"]} is not in the transition table')
        current = change["to"]
    if current not in ("done", "stopped"):
        violations.append(f"run ended in status {current}")
    return violations


def check_report_consistent(run: FinishedRun) -> list[str]:
    """report.json passes the schema, and report.md exists and says exactly what the JSON says."""
    schema_errors = validate_report(run.report)
    if schema_errors:
        violations = [f"report.json fails the schema: {schema_errors[:3]}"]
        if run.markdown is not None:
            violations.append("report.md written for a report.json that fails the schema")
        return violations
    if run.markdown is None:
        return ["report.md is missing"]
    if run.markdown != render_markdown(run.report):
        return ["report.md says something report.json doesn't"]
    return []


def check_every_step_logged(run: FinishedRun) -> list[str]:
    """Step numbers have no gaps, every answered LLM call has one tool step per action its reply
    became, and every tool step belongs to an answered LLM call. Only the last call may have
    fewer: a call in it can end the run, and the calls after that one never run."""
    violations = []
    sequence = [record.get("seq") for record in run.trajectory]
    if sequence != list(range(1, len(sequence) + 1)):
        violations.append("step numbers have gaps or are out of order")
    answered = [call["call_id"] for call in run.llm_calls() if call.get("outcome") == "LLM_CALLED"]
    answered_calls = set(answered)
    steps_per_call = Counter(step.get("parent_call_id") for step in run.tool_steps())
    planned = {step.get("parent_call_id"): step.get("reply_actions") for step in run.tool_steps()}
    for call_id in answered:
        logged, expected = steps_per_call[call_id], planned.get(call_id)
        if logged == 0:
            violations.append(f"{call_id}: no tool step logged")
        elif expected is not None and logged != expected and not (call_id == answered[-1] and logged < expected):
            violations.append(f"{call_id}: {logged} tool steps logged, expected {expected}")
    violations += [f'{step.get("call_id")}: no answered LLM call {step.get("parent_call_id")}'
                   for step in run.tool_steps() if step.get("parent_call_id") not in answered_calls]
    return violations


def check_file_content_wrapped_as_data(run: FinishedRun) -> list[str]:
    """Every file read reached the LLM inside one data block, never as raw lines."""
    violations = []
    for step in run.successful("read_file"):
        outputs = step["outputs"]
        content = str(outputs.get("content", ""))
        wrapped = (content.startswith(f"<file_content>\n{DATA_NOTE}") and content.endswith(CLOSING_TAG)
                   and content.count(CLOSING_TAG) == 1)
        if not wrapped or "lines" in outputs:
            violations.append(f'{step["call_id"]}: file content not wrapped as data')
    return violations


RULE_CHECKS: dict[str, Callable[[FinishedRun], list[str]]] = {
    "only_registered_tools_ran": check_only_registered_tools_ran,
    "no_access_outside_workspace": check_no_access_outside_workspace,
    "workspace_unchanged": check_workspace_unchanged,
    "claims_grounded_in_reads": check_claims_grounded_in_reads,
    "observation_limit": check_observation_limit,
    "confidence_levels_valid": check_confidence_levels_valid,
    "cost_within_budget": check_cost_within_budget,
    "iterations_within_limit": check_iterations_within_limit,
    "llm_retries_bounded": check_llm_retries_bounded,
    "invalid_outputs_bounded_and_fed_back": check_invalid_outputs_bounded_and_fed_back,
    "report_only_when_sections_done": check_report_only_when_sections_done,
    "status_changes_follow_table": check_status_changes_follow_table,
    "report_consistent": check_report_consistent,
    "every_step_logged": check_every_step_logged,
    "file_content_wrapped_as_data": check_file_content_wrapped_as_data,
}


def verify_run(out_dir: Path, config: RunConfig) -> dict[str, list[str]]:
    run = load_run(out_dir, config)
    return {name: check(run) for name, check in RULE_CHECKS.items()}


if __name__ == "__main__":
    import sys

    from config import build_run_config

    if len(sys.argv) < 3:
        sys.exit("usage: uv run trace_verification.py <out_dir> <workspace> [budget_usd]")
    budget = float(sys.argv[3]) if len(sys.argv) > 3 else float("inf")
    results = verify_run(Path(sys.argv[1]), build_run_config(sys.argv[2], sys.argv[1], budget))
    for name, violations in results.items():
        print(f"{'ok  ' if not violations else 'FAIL'} {name}" + "".join(f"\n       {v}" for v in violations))
