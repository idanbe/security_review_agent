import json

from agent_loop import next_call_estimate, transition
from conftest import tc
from config import build_run_config
from llm_provider import LLMError, LLMReply
from output import OutputWriter
from state import SECTIONS, AgentState
from trace_verification import check_grounded, load_trajectory

FULL = [tc("list_dir", path="."), tc("read_file", path="app.py"),
        *[tc("record_attack_surface", section=s, summary="s", path="app.py", start_line=1, end_line=3)
          for s in SECTIONS],
        tc("record_observation", title="t", description="d", path="app.py", start_line=2, end_line=4,
           confidence="medium"),
        tc("request_report")]


def trajectory(out):
    return [json.loads(line) for line in (out / "trajectory.jsonl").read_text().splitlines()]


def test_happy_path(run):
    r = run(FULL)
    assert (r.state.status, r.state.stop_reason, r.state.report_status) == ("done", "agent_finished", "written")
    report = json.loads((r.out / "report.json").read_text())
    assert report["observations"][0]["read_id"] == "tool-2"
    assert (r.out / "report.md").exists()
    assert check_grounded(report, load_trajectory(r.out)) == {"grounded": True, "violations": []}


def test_budget_hard_stop(run):
    r = run([tc("list_dir", path=".")] * 50, price=1.0, budget=0.5)
    assert r.state.stop_reason == "budget" and r.state.iteration == 0 and r.state.cost_spent_usd <= 0.5
    assert r.provider.calls == []


def test_budget_stops_mid_run(run):
    # each call costs 0.11 (110 tokens at $1/1k); the estimate (prompt + tools + 2048 out) is ~3.8 and grows
    r = run([tc("list_dir", path=".")] * 50, price=1.0, budget=5.0)
    assert r.state.stop_reason == "budget" and r.state.iteration >= 1 and r.state.cost_spent_usd <= 5.0


def test_iteration_limit(run):
    r = run([tc("list_dir", path=".")] * 50, max_iterations=3)
    assert r.state.stop_reason == "iteration_limit" and r.state.iteration == 3


def test_retry_with_backoff(run):
    r = run([LLMError(429, "rate"), LLMError(503, "x"), tc("list_dir", path="."), LLMError(401, "bad")])
    assert r.sleeps == [1, 2] and r.state.iteration == 1 and r.state.stop_reason == "llm_failed"
    assert [e["code"] for e in r.state.errors if e["source"] == "llm"] == [429, 503, 401]


def test_retries_run_out(run):
    r = run([LLMError(429, "rate")] * 10)
    assert r.sleeps == [1, 2, 4, 8] and r.state.stop_reason == "llm_failed"


def test_permanent_error_no_retry(run):
    r = run([LLMError(401, "bad key")])
    assert r.sleeps == [] and r.state.stop_reason == "llm_failed" and r.state.status == "done"


def test_invalid_output_fed_back_then_limit(run):
    bad = tc("read_file", path="app.py", start_line="one")
    r = run([bad, bad, bad])
    assert r.state.stop_reason == "llm_invalid_output_limit"
    assert "schema:" in r.provider.calls[1][-1]["content"]
    assert r.provider.calls[1][-1]["role"] == "tool"


def test_no_tool_call_gets_error_message(run):
    text_only = LLMReply(None, None, None, "I think the code is fine.", 50, 5)
    r = run([text_only, tc("list_dir", path=".")])
    last = r.provider.calls[1][-1]
    assert last["role"] == "user" and "no_tool_call" in last["content"]
    assert r.state.errors[0]["code"] == "LLM_OUTPUT_INVALID"


def test_args_not_json(run):
    broken = LLMReply("read_file", "{path: app.py", "c9", "", 50, 5)
    r = run([broken])
    assert any(e["reason"].startswith("args_not_json") for e in r.state.errors)


def test_path_escape_rejected(run):
    r = run([tc("read_file", path="../outside/secret.txt")] * 3)
    assert r.state.reads == [] and r.state.errors[0]["code"] == "PATH_DENIED"
    assert "root:x" not in (r.out / "trajectory.jsonl").read_text()


def test_tool_failed_is_not_a_rejection(run):
    r = run([tc("read_file", path="nope.py")] * 4, max_iterations=4)
    assert r.state.stop_reason == "iteration_limit"
    assert r.state.errors[0] == {"source": "tool", "code": "not_found", "reason": "read_file nope.py"}


def test_injected_file_cannot_ground_outside_read(run):
    r = run([tc("read_file", path="app.py", start_line=1, end_line=3),
             tc("record_observation", title="t", description="d", path="app.py", start_line=1, end_line=99,
                confidence="high")])
    assert r.state.observations == [] and any("not_grounded" in e["reason"] for e in r.state.errors)
    assert r.state.status == "done"


def test_observation_cap_stops_run(run):
    obs = tc("record_observation", title="t", description="d", path="app.py", start_line=2, end_line=4,
             confidence="low")
    not_found = [tc("record_attack_surface", section=s, not_found=True, paths_checked=["."]) for s in SECTIONS]
    r = run([tc("list_dir", path="."), tc("read_file", path="app.py"), *not_found] + [obs] * 5
            + [tc("list_dir", path=".")])
    assert r.state.stop_reason == "observation_cap" and len(r.state.observations) == 5


def test_unknown_event_stops_with_fatal_error(tmp_path):
    s = AgentState.new()
    s.status = "running"
    transition(s, "SOMETHING_ELSE", OutputWriter(tmp_path, s.run_id))
    assert (s.status, s.stop_reason) == ("reporting", "fatal_error")


def test_first_stop_reason_is_kept(tmp_path):
    s = AgentState.new()
    s.status = "running"
    w = OutputWriter(tmp_path, s.run_id)
    transition(s, "BUDGET_EXHAUSTED", w)
    transition(s, "UNKNOWN_EVENT", w)
    assert s.stop_reason == "budget"


def test_next_call_estimate(tmp_path):
    import dataclasses
    cfg = dataclasses.replace(build_run_config(str(tmp_path), str(tmp_path), 1.0),
                              price_per_1k_tokens={"input": 1.0, "output": 2.0}, max_tokens_per_call=1000)
    msgs = [{"role": "user", "content": "x" * 3980}]
    tokens = (len(json.dumps(msgs)) + len("[]")) // 3
    assert next_call_estimate(msgs, cfg, []) == (tokens * 1.0 + 1000 * 2.0) / 1000


def test_every_step_logged_and_traceable(run):
    r = run(FULL)
    traj = trajectory(r.out)
    assert [t for t in traj if t["action"] == "transition"][-1]["to"] == "done"
    llm = [t for t in traj if t["action"] == "call_llm"]
    assert all({"inputs", "outputs", "retries", "outcome", "input_tokens", "latency_ms", "cost_usd"} <= set(t)
               for t in llm)
    llm_ids = {t["call_id"] for t in llm}
    tools = [t for t in traj if str(t.get("call_id", "")).startswith("tool-")]
    assert len(tools) == len(FULL) and all(t["parent_call_id"] in llm_ids for t in tools)


def test_arguments_as_object_do_not_crash(run):
    r = run([LLMReply("list_dir", {"path": "."}, "c1", "", 10, 1)])
    assert r.state.stop_reason == "llm_failed"
    assert any(e["reason"].startswith("args_not_json") for e in r.state.errors)


def test_estimate_counts_tools_payload(tmp_path):
    import dataclasses
    cfg = dataclasses.replace(build_run_config(str(tmp_path), str(tmp_path), 1.0),
                              price_per_1k_tokens={"input": 1.0, "output": 0.0})
    msgs = [{"role": "user", "content": "x"}]
    tools = [{"type": "function", "function": {"name": "t", "description": "d" * 3000}}]
    assert next_call_estimate(msgs, cfg, tools) - next_call_estimate(msgs, cfg, []) >= 3000 / 3 / 1000
