import dataclasses
import json

from helpers import tool_reply
from config import build_run_config
from feedback_loop import next_call_estimate, apply_event
from llm_provider import LLMError, LLMReply
from output import OutputWriter
from prompt import load_system_prompt
from state import SECTIONS, AgentState
from trace_verification import check_grounded, load_trajectory

FULL_REVIEW = [
    tool_reply("list_dir", path="."),
    tool_reply("read_file", path="app.py"),
    *[tool_reply("record_attack_surface", section=section, summary="s", path="app.py", start_line=1, end_line=3)
      for section in SECTIONS],
    tool_reply("record_observation", title="t", description="d", path="app.py", start_line=2, end_line=4,
               confidence="medium"),
    tool_reply("request_report"),
]
LIST_ROOT = tool_reply("list_dir", path=".")


def records(out_dir, action):
    return [record for record in load_trajectory(out_dir) if record["action"] == action]


def test_happy_path(run):
    result = run(FULL_REVIEW)
    assert (result.state.status, result.state.stop_reason, result.state.report_status) == \
        ("done", "agent_finished", "written")
    report = json.loads((result.out / "report.json").read_text())
    assert report["observations"][0]["read_id"] == "tool-2"
    assert (result.out / "report.md").exists()
    assert check_grounded(report, load_trajectory(result.out)) == {"grounded": True, "violations": []}


def test_budget_hard_stop(run):
    result = run([LIST_ROOT] * 50, price=1.0, budget=0.5)
    assert result.state.stop_reason == "budget" and result.state.iteration == 0
    assert result.state.cost_spent_usd <= 0.5 and result.provider.calls == []


def test_budget_stops_mid_run(run):
    # each call costs 0.11 (110 tokens at $1/1k); the estimate (prompt + tools + 2048 out) is ~3.8 and grows
    result = run([LIST_ROOT] * 50, price=1.0, budget=5.0)
    assert result.state.stop_reason == "budget" and result.state.iteration >= 1
    assert result.state.cost_spent_usd <= 5.0


def test_iteration_limit(run):
    result = run([LIST_ROOT] * 50, max_iterations=3)
    assert result.state.stop_reason == "iteration_limit" and result.state.iteration == 3


def test_retry_with_backoff(run):
    result = run([LLMError(429, "rate"), LLMError(503, "x"), LIST_ROOT, LLMError(401, "bad")])
    assert result.sleeps == [1, 2] and result.state.iteration == 1
    assert result.state.stop_reason == "llm_failed"
    assert [error["code"] for error in result.state.errors if error["source"] == "llm"] == [429, 503, 401]


def test_retries_run_out(run):
    result = run([LLMError(429, "rate")] * 10)
    assert result.sleeps == [1, 2, 4, 8] and result.state.stop_reason == "llm_failed"


def test_permanent_error_no_retry(run):
    result = run([LLMError(401, "bad key")])
    assert result.sleeps == [] and result.state.stop_reason == "llm_failed" and result.state.status == "done"


def test_invalid_output_fed_back_then_limit(run):
    bad_args = tool_reply("read_file", path="app.py", start_line="one")
    result = run([bad_args, bad_args, bad_args])
    assert result.state.stop_reason == "llm_invalid_output_limit"
    feedback = result.provider.calls[1][-1]
    assert feedback["role"] == "tool" and "schema:" in feedback["content"]


def test_no_tool_call_gets_error_message(run):
    text_only = LLMReply(None, None, None, "I think the code is fine.", 50, 5)
    result = run([text_only, LIST_ROOT])
    feedback = result.provider.calls[1][-1]
    assert feedback["role"] == "user" and "no_tool_call" in feedback["content"]
    assert result.state.errors[0]["code"] == "LLM_OUTPUT_INVALID"


def test_args_not_json(run):
    result = run([LLMReply("read_file", "{path: app.py", "c9", "", 50, 5)])
    assert any(error["reason"].startswith("args_not_json") for error in result.state.errors)


def test_arguments_as_object_do_not_crash(run):
    result = run([LLMReply("list_dir", {"path": "."}, "c1", "", 10, 1)])
    assert result.state.stop_reason == "llm_failed"
    assert any(error["reason"].startswith("args_not_json") for error in result.state.errors)


def test_path_escape_rejected(run):
    result = run([tool_reply("read_file", path="../outside/secret.txt")] * 3)
    assert result.state.reads == [] and result.state.errors[0]["code"] == "PATH_DENIED"
    assert "root:x" not in (result.out / "trajectory.jsonl").read_text()


def test_tool_failed_is_not_a_rejection(run):
    result = run([tool_reply("read_file", path="nope.py")] * 4, max_iterations=4)
    assert result.state.stop_reason == "iteration_limit"
    assert result.state.errors[0] == {"source": "tool", "code": "not_found", "reason": "read_file nope.py"}


def test_injected_file_cannot_ground_outside_read(run):
    result = run([tool_reply("read_file", path="app.py", start_line=1, end_line=3),
                  tool_reply("record_observation", title="t", description="d", path="app.py",
                             start_line=1, end_line=99, confidence="high")])
    assert result.state.observations == []
    assert any("not_grounded" in error["reason"] for error in result.state.errors)
    assert result.state.status == "done"


def test_injection_flag_logged_in_trajectory(run):
    result = run([tool_reply("read_file", path="app.py")])
    assert records(result.out, "read_file")[0]["post_guardrail_flags"] == ["possible_prompt_injection"]


def test_file_content_reaches_llm_wrapped_as_data(run):
    result = run([tool_reply("read_file", path="app.py"), LIST_ROOT])
    tool_message = json.loads(result.provider.calls[1][-1]["content"])
    assert tool_message["content"].startswith("<file_content>") and "warning" in tool_message


def test_observation_cap_stops_run(run):
    observation = tool_reply("record_observation", title="t", description="d", path="app.py",
                             start_line=2, end_line=4, confidence="low")
    not_found_sections = [tool_reply("record_attack_surface", section=section, not_found=True, paths_checked=["."])
                          for section in SECTIONS]
    result = run([LIST_ROOT, tool_reply("read_file", path="app.py"), *not_found_sections]
                 + [observation] * 5 + [LIST_ROOT])
    assert result.state.stop_reason == "observation_cap" and len(result.state.observations) == 5


def test_prompt_version_logged_on_every_llm_call(run):
    prompt = load_system_prompt()
    result = run([LIST_ROOT, LIST_ROOT])
    llm_records = records(result.out, "call_llm")
    assert all(record["prompt_version"] == prompt.version for record in llm_records)
    assert all(record["prompt_sha256"] == prompt.sha256 for record in llm_records)
    assert llm_records[0]["inputs"]["system_prompt"] == prompt.text
    assert "system_prompt" not in llm_records[1]["inputs"]


def test_unknown_event_stops_with_fatal_error(tmp_path):
    agent_state = AgentState.new()
    agent_state.status = "running"
    apply_event(agent_state, "SOMETHING_ELSE", OutputWriter(tmp_path, agent_state.run_id))
    assert (agent_state.status, agent_state.stop_reason) == ("reporting", "fatal_error")


def test_first_stop_reason_is_kept(tmp_path):
    agent_state = AgentState.new()
    agent_state.status = "running"
    writer = OutputWriter(tmp_path, agent_state.run_id)
    apply_event(agent_state, "BUDGET_EXHAUSTED", writer)
    apply_event(agent_state, "UNKNOWN_EVENT", writer)
    assert agent_state.stop_reason == "budget"


def test_next_call_estimate(tmp_path):
    config = dataclasses.replace(build_run_config(str(tmp_path), str(tmp_path), 1.0),
                                 price_per_1k_tokens={"input": 1.0, "output": 2.0}, max_tokens_per_call=1000)
    messages = [{"role": "user", "content": "x" * 3980}]
    input_tokens = (len(json.dumps(messages)) + len("[]")) // 3
    assert next_call_estimate(messages, config, []) == (input_tokens * 1.0 + 1000 * 2.0) / 1000


def test_estimate_counts_tools_payload(tmp_path):
    config = dataclasses.replace(build_run_config(str(tmp_path), str(tmp_path), 1.0),
                                 price_per_1k_tokens={"input": 1.0, "output": 0.0})
    messages = [{"role": "user", "content": "x"}]
    tools = [{"type": "function", "function": {"name": "t", "description": "d" * 3000}}]
    assert next_call_estimate(messages, config, tools) - next_call_estimate(messages, config, []) >= 3000 / 3 / 1000


def test_every_step_logged_and_traceable(run):
    result = run(FULL_REVIEW)
    trajectory = load_trajectory(result.out)
    assert [record for record in trajectory if record["action"] == "transition"][-1]["to"] == "done"
    llm_records = records(result.out, "call_llm")
    required_keys = {"inputs", "outputs", "retries", "outcome", "input_tokens", "latency_ms", "cost_usd"}
    assert all(required_keys <= set(record) for record in llm_records)
    llm_call_ids = {record["call_id"] for record in llm_records}
    tool_records = [record for record in trajectory if str(record.get("call_id", "")).startswith("tool-")]
    assert len(tool_records) == len(FULL_REVIEW)
    assert all(record["parent_call_id"] in llm_call_ids for record in tool_records)
