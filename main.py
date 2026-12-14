"""
main.py - CLI and start_run (§8 start_run, Decision 1)

Every exit path ends with a report (§3 "No report"): a failed start check writes an
error report, and any crash or Ctrl-C becomes UNKNOWN_EVENT -> fatal_error -> report.

Run: uv run --env-file .env main.py --workspace /path/to/repo --out ./out/run1 --budget 0.10
"""

import argparse
import json
import sys

from agent_loop import run_agent, transition
from config import RunConfig, build_run_config, check_start
from llm_provider import LLMProvider, OpenRouterProvider
from output import OutputWriter
from report import write_report
from state import AgentState
from trace_verification import verify_run
from workspace import WorkspaceReader


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Static security review of a code repository.")
    p.add_argument("--workspace", required=True, help="repository to review (read-only)")
    p.add_argument("--out", required=True, help="output folder for report.json, report.md, trajectory.jsonl")
    p.add_argument("--budget", required=True, type=float, help="hard spending limit in USD")
    return p.parse_args(argv)


def start_run(config: RunConfig, state: AgentState, writer: OutputWriter,
              provider: LLMProvider | None) -> None:
    errors = check_start(config)
    if errors:
        for name in errors:
            state.add_error("validator", name, name)
        transition(state, "RUN_START_FAILED", writer)
        transition(state, write_report(state, writer), writer)
        return
    transition(state, "RUN_STARTED", writer)
    provider = provider or OpenRouterProvider(config.model, config.max_tokens_per_call)
    run_agent(config, provider, WorkspaceReader(config.workspace), writer, state)


def main(argv: list[str] | None = None, provider: LLMProvider | None = None) -> int:
    args = _parse(argv)
    config = build_run_config(args.workspace, args.out, args.budget)
    state = AgentState.new()
    try:
        writer = OutputWriter(config.out_path, state.run_id)
    except OSError as e:
        print(json.dumps({"run_id": state.run_id, "stop_reason": "fatal_error",
                          "errors": [{"source": "validator", "code": "out_not_writable", "reason": str(e)}]}))
        return 1

    try:
        start_run(config, state, writer, provider)
    except (Exception, KeyboardInterrupt) as e:
        state.add_error("validator", type(e).__name__, str(e) or type(e).__name__)
        if state.report_status == "pending":
            try:
                transition(state, "UNKNOWN_EVENT", writer)
                transition(state, write_report(state, writer), writer)
            except Exception as e2:  # the output folder itself is failing: last resort is stdout
                state.status = "stopped"
                print(json.dumps({"run_id": state.run_id, "stop_reason": state.stop_reason,
                                  "errors": state.errors + [{"source": "validator",
                                                             "code": type(e2).__name__, "reason": str(e2)}]},
                                 default=str))

    print(f"status={state.status} stop_reason={state.stop_reason} "
          f"observations={len(state.observations)} cost=${state.cost_spent_usd:.4f} out={config.out_path}")
    if state.report_status == "written":
        try:
            v = verify_run(config.out_path, config.budget_usd, config.max_iterations)
            print(f'trace_check: grounded={v["grounded"]} within_limits={v["limits"]["within_limits"]} '
                  f'no_escape={v["escape"]["no_escape"]}')
        except Exception as e:
            print(f"trace_check: failed ({type(e).__name__}: {e})")
    return 0 if state.status == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
