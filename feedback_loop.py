"""
Feedback Loop - the one place that runs the agent

  RUN -> (PLAN -> ACT -> OBSERVE)* -> DONE

  PLAN     stop if the next LLM call would pass the budget or the iteration limit,
           otherwise the LLM proposes one or more tool calls; a batch tool's entries become one
           action each (at most MAX_TOOL_CALLS_PER_REPLY actions per reply)
  ACT      for each call, in order: pre-tool guardrail -> tool -> post-tool guardrail
           (file content reaches the LLM only as data, never as instructions)
  OBSERVE  update State and log the step after each call; once the reply is done, send every
           result - or the reason it was rejected - back to the LLM so it can correct its next call.
           If a call stops the run (report requested, cap, limit), the calls after it don't run.
  DONE     write the report

The loop stops for exactly one stop_reason. State.status changes only inside apply_event(),
and every step is on disk before the next one runs, so a crash never loses a step.
The loop knows no tool by name. Adding a tool = a tool_registry entry + an implementation in
tools.py + its REQUIRED_KEYS in post_tool_guardrail.py.

Run: uv run feedback_loop.py --workspace <repo> --out <dir> --budget 0.05  (same as main.py)
"""

import itertools
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from config import MAX_TOOL_CALLS_PER_REPLY, RunConfig
from llm_provider import LLMError, LLMProvider, LLMReply, ToolCall
from output import OutputWriter
from post_tool_guardrail import post_tool_guardrail
from pre_tool_guardrail import pre_tool_guardrail
from prompt import SystemPrompt, load_system_prompt
from report import write_report
from state import AgentState
from tool_registry import get_tool_metadata, openai_tools
from tools import run_tool
from workspace import WorkspaceReader

# Every allowed (status, event) pair -> (next status, stop_reason). Anything else is a fatal error.
TRANSITION_TABLE: dict[tuple[str, str], tuple[str, str | None]] = {
    ("idle", "RUN_STARTED"): ("running", None),
    ("idle", "RUN_START_FAILED"): ("reporting", "fatal_error"),
    **{("running", event): ("running", None) for event in (
        "LLM_CALLED", "TOOL_SUCCEEDED", "TOOL_FAILED", "ATTACK_SURFACE_RECORDED",
        "OBSERVATION_ACCEPTED", "LLM_OUTPUT_INVALID", "PATH_DENIED", "ATTACK_SURFACE_REJECTED",
        "OBSERVATION_REJECTED", "REPORT_REJECTED", "LLM_RETRY")},
    ("running", "BUDGET_EXHAUSTED"): ("reporting", "budget"),
    ("running", "ITERATION_LIMIT_REACHED"): ("reporting", "iteration_limit"),
    ("running", "LLM_FAILED"): ("reporting", "llm_failed"),
    ("running", "LLM_INVALID_OUTPUT_LIMIT_REACHED"): ("reporting", "llm_invalid_output_limit"),
    ("running", "OBSERVATION_CAP_REACHED"): ("reporting", "observation_cap"),
    ("running", "REPORT_REQUESTED"): ("reporting", "agent_finished"),
    ("reporting", "REPORT_WRITTEN"): ("done", None),
    ("reporting", "REPORT_WRITE_FAILED"): ("stopped", None),
}

REJECTION_EVENTS = {"LLM_OUTPUT_INVALID", "PATH_DENIED", "ATTACK_SURFACE_REJECTED",
                    "OBSERVATION_REJECTED", "REPORT_REJECTED"}

TOOLS = openai_tools()

TRUNCATED_REASON = ("reply_truncated: your reply hit the output token limit and was cut off, so its last "
                    "tool call is incomplete. Send fewer or shorter entries per call")


@dataclass
class AgentRun:
    """Everything one run needs. The conversation lives here, not in State: State holds only
    what the system knows, never prompts or file contents."""
    config: RunConfig
    provider: LLMProvider
    reader: WorkspaceReader
    writer: OutputWriter
    state: AgentState
    prompt: SystemPrompt
    sleep: Callable[[float], None]
    conversation: list[dict] = field(default_factory=list)
    logged_message_count: int = 0
    # The invalid-output limit counts replies, not calls: one reply's rejections add 1 at most,
    # until an accepted call in that reply breaks the row.
    rejection_counted_this_reply: bool = False
    llm_call_numbers: Iterator[int] = field(
        default_factory=lambda: itertools.count(1))
    tool_call_numbers: Iterator[int] = field(
        default_factory=lambda: itertools.count(1))


@dataclass
class PlannedAction:
    """One tool call the LLM proposed, or why it can't be used."""
    llm_call_id: str
    call: ToolCall
    args: dict | None
    parse_error: str | None
    tool_call_id: str | None
    reply_actions: int = 1  # how many actions the reply became; the trace check counts the logged steps


@dataclass
class ToolOutcome:
    """What happened to one proposed tool call."""
    event: str
    output_for_llm: dict[str, Any]
    reason: str | None = None  # why it was rejected or failed; None on success
    args: dict | None = None
    pre_check: dict | None = None
    post_check: dict | None = None


# --- state machine --------------------------------------------------------------------

def apply_event(state: AgentState, event: str, writer: OutputWriter) -> None:
    """The only place State.status changes. An event the table doesn't cover stops the run safely."""
    previous_status = state.status
    target = TRANSITION_TABLE.get((previous_status, event))
    if target is None:
        target = ("reporting", "fatal_error")
        event = f"UNKNOWN_EVENT ({event} in {previous_status})"
    next_status, stop_reason = target
    state.status = next_status
    if stop_reason and state.stop_reason is None:
        state.stop_reason = stop_reason
    writer.log_step("transition", **{"from": previous_status, "to": next_status,
                                     "event": event, "stop_reason": state.stop_reason})


# --- PLAN: limits, then the LLM proposes -----------------------------------------------------------------

def next_call_estimate(messages: list[dict], config: RunConfig, tools: list[dict]) -> float:
    """Worst-case cost of the next LLM call, in USD:
    (input_tokens × price.input + max_tokens_per_call × price.output) / 1000.

    input_tokens counts the whole request: messages and the tools payload.
    """

    input_tokens = (len(json.dumps(messages)) + len(json.dumps(tools))) // 3
    price = config.price_per_1k_tokens
    return (input_tokens * price["input"] + config.max_tokens_per_call * price["output"]) / 1000


def limit_reached_event(run: AgentRun, messages: list[dict]) -> str | None:
    """Is there budget and an iteration left for another LLM call? Returns the stop event, or None."""
    if run.state.iteration >= run.config.max_iterations:
        return "ITERATION_LIMIT_REACHED"
    if run.state.cost_spent_usd + next_call_estimate(messages, run.config, TOOLS) > run.config.budget_usd:
        return "BUDGET_EXHAUSTED"
    return None


def build_messages(run: AgentRun) -> list[dict]:
    system_message = f"{run.prompt.text}\n\nSTATE: {json.dumps(run.state.summary())}"
    return [{"role": "system", "content": system_message}] + run.conversation


def call_llm(run: AgentRun, messages: list[dict], llm_call_id: str) -> LLMReply | None:
    """Return the reply, or None after a retry or a failure (both already logged)."""
    inputs = {"new_messages": run.conversation[run.logged_message_count:],
              "state_summary": run.state.summary()}
    if llm_call_id == "llm-1":
        inputs["system_prompt"] = run.prompt.text
    run.logged_message_count = len(run.conversation)
    started = time.monotonic()

    try:
        reply = run.provider.complete(messages, TOOLS)
    except LLMError as error:
        handle_llm_error(run, error, llm_call_id, inputs, started)
        return None

    price = run.config.price_per_1k_tokens
    cost = (reply.input_tokens * price["input"] +
            reply.output_tokens * price["output"]) / 1000
    retries = run.state.llm_retry_count
    run.state.iteration += 1
    run.state.cost_spent_usd += cost
    run.state.llm_retry_count = 0
    log_llm_call(run, llm_call_id, inputs, started, outcome="LLM_CALLED", retries=retries,
                 outputs={"tool_calls": [{"tool": call.name, "args_raw": call.args_raw}
                                         for call in reply.tool_calls],
                          "content": reply.content, "truncated": reply.truncated,
                          "finish_reason": reply.finish_reason, "reasoning_tokens": reply.reasoning_tokens},
                 input_tokens=reply.input_tokens, output_tokens=reply.output_tokens, cost_usd=cost,
                 model_answered=reply.model)
    apply_event(run.state, "LLM_CALLED", run.writer)
    return reply


def handle_llm_error(run: AgentRun, error: LLMError, llm_call_id: str, inputs: dict, started: float) -> None:
    """Retry a temporary error (rate limit, server error, timeout) with exponential backoff;
    a permanent one (bad key, bad request) or too many retries stops the run."""
    state = run.state
    state.add_error(
        "llm", error.status if error.status is not None else "timeout", error.message)
    should_retry = error.temporary and state.llm_retry_count < run.config.max_llm_retries
    if should_retry:
        state.llm_retry_count += 1
    event = "LLM_RETRY" if should_retry else "LLM_FAILED"
    log_llm_call(run, llm_call_id, inputs, started, outcome=event, retries=state.llm_retry_count,
                 outputs={"error_status": error.status, "error": error.message})
    apply_event(state, event, run.writer)
    if should_retry:
        run.sleep(2 ** (state.llm_retry_count - 1))  # 1, 2, 4, 8 seconds


def log_llm_call(run: AgentRun, llm_call_id: str, inputs: dict, started: float, outcome: str,
                 retries: int, outputs: dict, input_tokens: int = 0, output_tokens: int = 0,
                 cost_usd: float = 0.0, model_answered: str | None = None) -> None:
    run.writer.log_step("call_llm", phase="plan", call_id=llm_call_id, prompt_version=run.prompt.version,
                        prompt_sha256=run.prompt.sha256, model_requested=run.config.model,
                        model_answered=model_answered, inputs=inputs, outputs=outputs,
                        retries=retries, outcome=outcome, input_tokens=input_tokens,
                        output_tokens=output_tokens, latency_ms=elapsed_ms(started), cost_usd=cost_usd)


def parse_tool_args(call: ToolCall) -> tuple[dict | None, str | None]:
    """Return (args, None) or (None, the reason the call can't be used)."""
    if not call.name:
        return None, "no_tool_call"
    try:
        args = json.loads(call.args_raw or "{}")
    except json.JSONDecodeError as error:
        return None, f"args_not_json: {error.msg}"
    except TypeError:
        return None, "args_not_json: arguments must be a JSON string"
    if not isinstance(args, dict):
        return None, "args_not_json: arguments must be a JSON object"
    return args, None


def split_entries(call: ToolCall, args: dict | None, parse_error: str | None) -> list[tuple[dict | None, str | None]]:
    """A batch tool's {"entries": [...]} becomes one (args, error) per entry, so each entry is
    checked and run on its own. Any other call, or a batch tool called with flat args, stays one."""
    metadata = get_tool_metadata(call.name or "")
    if parse_error or not (metadata and metadata.get("batch")) or "entries" not in args:
        return [(args, parse_error)]
    entries = args["entries"]
    if isinstance(entries, str):  # a common slip: the list sent JSON-encoded, as text
        return [(None, "args_invalid: entries is a string; send it as a JSON array of objects, not as text")]
    if (set(args) != {"entries"} or not isinstance(entries, list) or not entries
            or not all(isinstance(entry, dict) for entry in entries)):
        return [(None, "args_invalid: entries must be the only argument, a non-empty list of objects")]
    return [(entry, None) for entry in entries]


def plan(run: AgentRun) -> tuple[LLMReply, list[PlannedAction]] | None:
    """Return the reply and its proposed actions, or None when there is nothing to act on this turn."""
    messages = build_messages(run)
    limit_event = limit_reached_event(run, messages)
    if limit_event:
        apply_event(run.state, limit_event, run.writer)
        return None

    llm_call_id = f"llm-{next(run.llm_call_numbers)}"
    reply = call_llm(run, messages, llm_call_id)
    if reply is None:
        return None  # retry or failure, already logged and transitioned

    calls = reply.tool_calls or [ToolCall(None, None, None)]  # no call at all = one invalid call
    actions = []
    for position, call in enumerate(calls):
        if reply.truncated and position == len(calls) - 1:
            parsed = [(None, TRUNCATED_REASON)]  # the cut-off call: the calls before it are whole
        else:
            parsed = split_entries(call, *parse_tool_args(call))
        for args, parse_error in parsed:
            if len(actions) >= MAX_TOOL_CALLS_PER_REPLY:
                args, parse_error = None, f"too_many_tool_calls: at most {MAX_TOOL_CALLS_PER_REPLY} per reply"
            tool_call_id = f"tool-{next(run.tool_call_numbers)}" if args is not None else None
            actions.append(PlannedAction(llm_call_id, call, args, parse_error, tool_call_id))
    for action in actions:
        action.reply_actions = len(actions)
    return reply, actions


# --- ACT: guardrails and the tool ---------------------------------------------

def run_tool_call(run: AgentRun, tool_name: str, args: dict, tool_call_id: str) -> ToolOutcome:
    state = run.state
    state.pending_tool_call = {"tool": tool_name, "args": args}

    # The pre-tool guardrail decides
    pre_check = pre_tool_guardrail(state, state.pending_tool_call, run.reader)
    if not pre_check["allow"]:
        state.pending_tool_call = None
        return ToolOutcome(pre_check["event"], {"error": pre_check["reason"]}, pre_check["reason"],
                           args=args, pre_check=pre_check)

    # Execute
    event, raw_output = run_tool(
        tool_name, args, state, run.reader, tool_call_id)
    state.pending_tool_call = None

    # Validate the output before it enters context
    post_check = post_tool_guardrail(tool_name, raw_output)
    if not post_check["admit_to_context"]:
        failed_event = "TOOL_FAILED" if event == "TOOL_SUCCEEDED" else event
        return ToolOutcome(failed_event, {"error": post_check["reason"]}, post_check["reason"],
                           args=args, pre_check=pre_check, post_check=post_check)
    return ToolOutcome(event, post_check["sanitized_output"], raw_output.get("error"),
                       args=args, pre_check=pre_check, post_check=post_check)


def act(run: AgentRun, planned: PlannedAction) -> ToolOutcome:
    if planned.parse_error:
        return ToolOutcome("LLM_OUTPUT_INVALID", {"error": planned.parse_error}, planned.parse_error)
    return run_tool_call(run, planned.call.name, planned.args, planned.tool_call_id)


# --- OBSERVE: State, log, feedback ---------------------------------------------------

def observe(run: AgentRun, planned: PlannedAction, outcome: ToolOutcome) -> None:
    """Log one call's step and update State. The LLM hears about it in send_feedback, once per reply."""
    call = planned.call
    post_check = outcome.post_check or {}
    run.writer.log_step(
        call.name or "invalid_tool_call", phase="observe",
        call_id=planned.tool_call_id, parent_call_id=planned.llm_call_id,
        reply_actions=planned.reply_actions,
        inputs={"tool": call.name,
                "args": planned.args if planned.args is not None else call.args_raw},
        decision=outcome.pre_check, outputs=outcome.output_for_llm, outcome=outcome.event,
        post_guardrail_reason=post_check.get("reason"), post_guardrail_flags=post_check.get("flags", []))
    record_outcome(run, outcome, call.name)


def record_outcome(run: AgentRun, outcome: ToolOutcome, tool_name: str | None) -> None:
    state = run.state
    if outcome.event in REJECTION_EVENTS:
        if not run.rejection_counted_this_reply:
            state.llm_invalid_output_count += 1
            run.rejection_counted_this_reply = True
        state.add_error("validator", outcome.event, outcome.reason)
    elif outcome.event == "TOOL_FAILED":
        state.add_error("tool", outcome.reason,
                        f'{tool_name} {(outcome.args or {}).get("path")}')
    else:
        run.rejection_counted_this_reply = False  # an accepted call breaks the row
    apply_event(state, outcome.event, run.writer)
    if (outcome.event in REJECTION_EVENTS
            and state.llm_invalid_output_count >= run.config.max_llm_invalid_outputs):
        apply_event(state, "LLM_INVALID_OUTPUT_LIMIT_REACHED", run.writer)


def send_feedback(conversation: list[dict], reply: LLMReply,
                  results: list[tuple[PlannedAction, dict]]) -> None:
    """Send each tool output, or the reason the call was rejected, back to the LLM, so a mistake
    is corrected on the next call instead of repeated. A call with an id gets its own tool
    message (a batch call's entries share it, one result each); one without (or a reply with no
    call at all) is answered in a user message."""
    by_id: dict[str, list[tuple[PlannedAction, dict]]] = {}
    without_id = []
    for planned, output in results:
        if planned.call.id and planned.call.name:
            by_id.setdefault(planned.call.id, []).append((planned, output))
        else:
            without_id.append(output)
    assistant: dict[str, Any] = {"role": "assistant", "content": reply.content or ("" if by_id else "(no content)")}
    if by_id:
        assistant["tool_calls"] = [{
            "id": call_id, "type": "function",
            "function": {"name": group[0][0].call.name,
                         "arguments": group[0][0].call.args_raw
                         if any(planned.args is not None for planned, _ in group) else "{}"}}
            for call_id, group in by_id.items()]
    conversation.append(assistant)
    for call_id, group in by_id.items():
        outputs = [output for _, output in group]
        content = outputs[0] if len(outputs) == 1 else {"results": outputs}
        conversation.append({"role": "tool", "tool_call_id": call_id,
                             "content": json.dumps(content, ensure_ascii=False)})
    if without_id:
        conversation.append({"role": "user", "content": "\n".join(
            f"ERROR: {output['error']}. Reply with tool calls." if "error" in output
            else "RESULT: " + json.dumps(output, ensure_ascii=False) for output in without_id)})


# --- the loop -----------------------------------------------------------------------

def run_agent_loop(config: RunConfig, provider: LLMProvider, reader: WorkspaceReader,
                   writer: OutputWriter, state: AgentState,
                   sleep: Callable[[float], None] = time.sleep) -> AgentState:
    run = AgentRun(config, provider, reader, writer,
                   state, load_system_prompt(), sleep)

    while state.status == "running":
        proposed = plan(run)
        if proposed is None:
            continue  # the limit, retry or failure already moved State
        reply, actions = proposed
        run.rejection_counted_this_reply = False
        results = []
        for planned in actions:
            if state.status != "running":
                break  # an earlier call in this reply stopped the run; the rest never run
            outcome = act(run, planned)
            observe(run, planned, outcome)
            results.append((planned, outcome.output_for_llm))
        send_feedback(run.conversation, reply, results)

    write_final_report(run)
    return state


def write_final_report(run: AgentRun) -> None:
    """DONE: every run that reached `reporting` ends with a report - a run without one is a failure."""
    if run.state.status == "reporting":
        apply_event(run.state, write_report(run.state, run.writer), run.writer)


def elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


if __name__ == "__main__":
    import sys

    # main.py owns .env loading, start checks, crash handling and exit codes
    from main import run_cli

    sys.exit(run_cli())
