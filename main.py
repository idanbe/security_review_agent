"""
main.py - CLI and start_run

Every exit path ends with a report, because a run without one is a failure: a failed start check writes an
error report, and any crash or Ctrl-C becomes UNKNOWN_EVENT -> fatal_error -> report.

Exit codes: 0 review finished, 2 report written but the run stopped early, 1 no report.

Run: uv run main.py --workspace /path/to/repo --out /path/outside/repo --budget 0.10
"""

import argparse
import json
import sys

from config import RunConfig, build_run_config, check_start, load_env_file
from feedback_loop import run_agent_loop, apply_event
from llm_provider import LLMProvider, OpenRouterProvider
from output import OutputWriter
from report import write_report
from state import AgentState
from trace_verification import verify_run
from workspace import WorkspaceReader

EXIT_FINISHED = 0       # the agent finished its review and the report is written
EXIT_NO_REPORT = 1      # no report file could be written
EXIT_STOPPED_EARLY = 2  # a report is written, but the run stopped on a limit or a failure

# Terminal state map: how each stop_reason ends the process, once the report is written.
TERMINAL_EXIT_CODES = {
    "agent_finished": EXIT_FINISHED,           # the agent asked for the report
    "observation_cap": EXIT_FINISHED,          # the report holds the maximum number of findings
    "budget": EXIT_STOPPED_EARLY,              # the next LLM call would pass --budget
    "iteration_limit": EXIT_STOPPED_EARLY,     # out of LLM calls
    "llm_failed": EXIT_STOPPED_EARLY,          # the model API failed for good (bad key, retries used up)
    "llm_invalid_output_limit": EXIT_STOPPED_EARLY,  # too many invalid tool calls in a row
    "fatal_error": EXIT_STOPPED_EARLY,         # the run could not start, or crashed
}


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Static security review of a code repository.")
    parser.add_argument("--workspace", required=True, help="repository to review (read-only)")
    parser.add_argument("--out", required=True,
                        help="output folder outside the workspace, for report.json, report.md, trajectory.jsonl, trajectory.json")
    parser.add_argument("--budget", required=True, type=float, help="hard spending limit in USD")
    return parser.parse_args(argv)


def start_run(config: RunConfig, state: AgentState, writer: OutputWriter,
              provider: LLMProvider | None) -> None:
    start_errors = check_start(config)
    if start_errors:
        for error_name in start_errors:
            state.add_error("validator", error_name, error_name)
        apply_event(state, "RUN_START_FAILED", writer)
        apply_event(state, write_report(state, writer), writer)
        return
    apply_event(state, "RUN_STARTED", writer)
    provider = provider or OpenRouterProvider(config.model, config.max_tokens_per_call)
    run_agent_loop(config, provider, WorkspaceReader(config.workspace), writer, state)


def report_crash(state: AgentState, writer: OutputWriter, crash: BaseException) -> None:
    """Turn any crash into UNKNOWN_EVENT -> fatal_error -> report, never a stack trace."""
    state.add_error("validator", type(crash).__name__, str(crash) or type(crash).__name__)
    if state.report_status != "pending":
        return
    try:
        apply_event(state, "UNKNOWN_EVENT", writer)
        apply_event(state, write_report(state, writer), writer)
    except Exception as write_error:  # the output folder itself is failing: last resort is stdout
        state.status = "stopped"
        state.add_error("validator", type(write_error).__name__, str(write_error))
        print(json.dumps({"run_id": state.run_id, "stop_reason": state.stop_reason,
                          "errors": state.errors}, default=str))


def print_trace_check(config: RunConfig) -> None:
    """After the run, re-check every system rule from the files it wrote."""
    try:
        results = verify_run(config.out_path, config)
    except Exception as check_error:
        print(f"trace_check: failed ({type(check_error).__name__}: {check_error})")
        return
    broken = {name: violations for name, violations in results.items() if violations}
    print(f"trace_check: {len(results) - len(broken)}/{len(results)} rules held")
    for name, violations in broken.items():
        print(f"  BROKEN {name}: {violations[0]}" + (f" (+{len(violations) - 1} more)" if len(violations) > 1 else ""))


def print_error_without_report(state: AgentState, code: str, reason: str) -> int:
    """No output folder we may write to: the error goes to stdout instead."""
    print(json.dumps({"run_id": state.run_id, "stop_reason": "fatal_error",
                      "errors": [{"source": "validator", "code": code, "reason": reason}]}))
    return EXIT_NO_REPORT


def exit_code(state: AgentState) -> int:
    if state.report_status != "written":
        return EXIT_NO_REPORT
    return TERMINAL_EXIT_CODES.get(state.stop_reason, EXIT_STOPPED_EARLY)


def main(argv: list[str] | None = None, provider: LLMProvider | None = None) -> int:
    args = parse_args(argv)
    config = build_run_config(args.workspace, args.out, args.budget)
    state = AgentState.new()
    # Checked before anything is created: the reviewed repository is read-only, even for our own output.
    if config.out_path.is_relative_to(config.workspace):
        return print_error_without_report(state, "out_inside_workspace", str(config.out_path))
    try:
        writer = OutputWriter(config.out_path, state.run_id)
    except OSError as out_error:
        return print_error_without_report(state, "out_not_writable", str(out_error))

    try:
        start_run(config, state, writer, provider)
    except (Exception, KeyboardInterrupt) as crash:
        report_crash(state, writer, crash)

    try:
        writer.write_readable_trajectory()
    except (OSError, ValueError) as copy_error:  # only a copy: trajectory.jsonl still has every step
        print(f"trajectory.json not written ({type(copy_error).__name__}: {copy_error})")

    print(f"status={state.status} stop_reason={state.stop_reason} "
          f"observations={len(state.observations)} cost=${state.cost_spent_usd:.4f} out={config.out_path}")
    if state.report_status == "written":
        print_trace_check(config)
    return exit_code(state)


def run_cli() -> int:
    """The command-line entry point: settings and the API key come from .env."""
    load_env_file()
    return main()


if __name__ == "__main__":
    sys.exit(run_cli())
