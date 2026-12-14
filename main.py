"""
main.py - CLI and start_run (§8 start_run, Decision 1)

Every exit path ends with a report (§3 "No report"): a failed start check writes an
error report, and any crash or Ctrl-C becomes UNKNOWN_EVENT -> fatal_error -> report.

Run: uv run --env-file .env main.py --workspace /path/to/repo --out /path/outside/repo --budget 0.10
"""

import argparse
import json
import sys

from config import RunConfig, build_run_config, check_start
from feedback_loop import run_agent_loop, transition
from llm_provider import LLMProvider, OpenRouterProvider
from output import OutputWriter
from report import write_report
from state import AgentState
from trace_verification import verify_run
from workspace import WorkspaceReader


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Static security review of a code repository.")
    parser.add_argument("--workspace", required=True, help="repository to review (read-only)")
    parser.add_argument("--out", required=True,
                        help="output folder outside the workspace, for report.json, report.md, trajectory.jsonl")
    parser.add_argument("--budget", required=True, type=float, help="hard spending limit in USD")
    return parser.parse_args(argv)


def start_run(config: RunConfig, state: AgentState, writer: OutputWriter,
              provider: LLMProvider | None) -> None:
    start_errors = check_start(config)
    if start_errors:
        for error_name in start_errors:
            state.add_error("validator", error_name, error_name)
        transition(state, "RUN_START_FAILED", writer)
        transition(state, write_report(state, writer), writer)
        return
    transition(state, "RUN_STARTED", writer)
    provider = provider or OpenRouterProvider(config.model, config.max_tokens_per_call)
    run_agent_loop(config, provider, WorkspaceReader(config.workspace), writer, state)


def report_crash(state: AgentState, writer: OutputWriter, crash: BaseException) -> None:
    """Turn any crash into UNKNOWN_EVENT -> fatal_error -> report, never a stack trace."""
    state.add_error("validator", type(crash).__name__, str(crash) or type(crash).__name__)
    if state.report_status != "pending":
        return
    try:
        transition(state, "UNKNOWN_EVENT", writer)
        transition(state, write_report(state, writer), writer)
    except Exception as write_error:  # the output folder itself is failing: last resort is stdout
        state.status = "stopped"
        state.add_error("validator", type(write_error).__name__, str(write_error))
        print(json.dumps({"run_id": state.run_id, "stop_reason": state.stop_reason,
                          "errors": state.errors}, default=str))


def print_trace_check(config: RunConfig) -> None:
    try:
        result = verify_run(config.out_path, config.budget_usd, config.max_iterations)
    except Exception as check_error:
        print(f"trace_check: failed ({type(check_error).__name__}: {check_error})")
        return
    print(f'trace_check: grounded={result["grounded"]} '
          f'within_limits={result["limits"]["within_limits"]} '
          f'no_escape={result["escape"]["no_escape"]}')


def main(argv: list[str] | None = None, provider: LLMProvider | None = None) -> int:
    args = parse_args(argv)
    config = build_run_config(args.workspace, args.out, args.budget)
    state = AgentState.new()
    try:
        writer = OutputWriter(config.out_path, state.run_id)
    except OSError as out_error:
        print(json.dumps({"run_id": state.run_id, "stop_reason": "fatal_error", "errors": [
            {"source": "validator", "code": "out_not_writable", "reason": str(out_error)}]}))
        return 1

    try:
        start_run(config, state, writer, provider)
    except (Exception, KeyboardInterrupt) as crash:
        report_crash(state, writer, crash)

    print(f"status={state.status} stop_reason={state.stop_reason} "
          f"observations={len(state.observations)} cost=${state.cost_spent_usd:.4f} out={config.out_path}")
    if state.report_status == "written":
        print_trace_check(config)
    return 0 if state.status == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
