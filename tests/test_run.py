"""Whole runs with a scripted LLM: how a run ends and what it leaves on disk."""

import dataclasses
import json

from config import MAX_TOKENS_PER_CALL, build_run_config, check_start
from helpers import (BAD_ARGS, BATCHED_REVIEW, FULL_REVIEW, LIST_ROOT, MAP_SECTIONS, OBSERVATION, batch,
                     broken_rules, tool_reply)
from llm_provider import LLMError, LLMReply, ScriptedProvider, ToolCall
from main import main
from output import OutputWriter
from report import write_report
from state import AgentState


def run_cli(workspace, out, script):
    provider = ScriptedProvider(script)
    return main(["--workspace", str(workspace), "--out", str(out), "--budget", "1"], provider=provider), provider


def test_full_review_through_the_cli(ws, tmp_path, capsys):
    out = tmp_path / "my out"  # a space, so the command in the report must quote the path
    code, provider = run_cli(ws, out, FULL_REVIEW)
    assert code == 0 and "trace_check: 15/15 rules held" in capsys.readouterr().out
    report = json.loads((out / "report.json").read_text())
    assert report["stop_reason"] == "agent_finished" and report["observations"][0]["read_id"] == "tool-2"
    markdown = (out / "report.md").read_text()
    assert "`app.py:2-4`" in markdown and "Not found. Checked: app.py" in markdown
    steps = [json.loads(line) for line in (out / "trajectory.jsonl").read_text().splitlines()]
    assert steps[-1]["to"] == "done"
    # The report tells a reader what to search for, and that search finds one step: the read of the cited file
    search = '"call_id": "tool-2"'
    assert "Evidence: step `tool-2`" in markdown and f"`{search}`" in markdown
    [found] = [line for line in (out / "trajectory.jsonl").read_text().splitlines() if search in line]
    assert json.loads(found)["action"] == "read_file" and json.loads(found)["outputs"]["path"] == "app.py"
    # The command holds the full path, so it works from any folder
    assert f"""jq -r 'select(.call_id == "tool-2").outputs.content' '{out / "trajectory.jsonl"}'""" in markdown
    first_call, second_call = [step for step in steps if step["action"] == "call_llm"][:2]
    assert "system_prompt" in first_call["inputs"] and "system_prompt" not in second_call["inputs"]
    assert json.loads(provider.calls[2][-1]["content"])["content"].startswith("<file_content>")


def test_budget_is_never_passed(run):
    assert run([LIST_ROOT], price=1.0, budget=0.5).provider.calls == []  # not even one call fits
    # $1 per 1k tokens: one full reply + $3 pays for a few calls, then the estimate stops the run
    budget = MAX_TOKENS_PER_CALL / 1000 + 3
    state = run([LIST_ROOT] * 50, price=1.0, budget=budget).state
    assert state.stop_reason == "budget" and state.iteration >= 1 and state.cost_spent_usd <= budget


def test_iteration_limit_stops_the_run(run):
    state = run([LIST_ROOT] * 50, max_iterations=3).state
    assert (state.stop_reason, state.iteration) == ("iteration_limit", 3)


def test_temporary_llm_errors_are_retried_and_permanent_ones_are_not(run):
    recovered = run([LLMError(429, "rate"), LIST_ROOT, LLMError(401, "bad key")])
    assert recovered.sleeps == [1] and recovered.state.iteration == 1
    assert recovered.state.stop_reason == "llm_failed"
    assert [error["code"] for error in recovered.state.errors] == [429, 401]
    assert run([LLMError(429, "rate")] * 10).sleeps == [1, 2, 4, 8]


def test_invalid_replies_are_explained_to_the_model_then_stop_the_run(run):
    result = run([LLMReply([], "looks fine", 50, 5), BAD_ARGS,
                  LLMReply([ToolCall("read_file", "{not json", "c1")], "", 50, 5)])
    assert result.state.stop_reason == "llm_invalid_output_limit"
    assert "no_tool_call" in result.provider.calls[1][-1]["content"]
    assert "schema:" in result.provider.calls[2][-1]["content"]
    # the limit counts replies in a row: a good one starts the count again
    assert run([BAD_ARGS, BAD_ARGS, LIST_ROOT, BAD_ARGS, BAD_ARGS]).state.stop_reason == "llm_failed"


def test_one_reply_runs_many_tool_calls(run):
    result = run(BATCHED_REVIEW)
    assert result.state.stop_reason == "agent_finished" and len(result.provider.calls) == 2
    assert len(result.state.observations) == 1 and not result.state.empty_sections()
    second_call = result.provider.calls[1]
    assert len(second_call[-3]["tool_calls"]) == 2  # one assistant message, then a tool message per call
    assert [message["role"] for message in second_call[-2:]] == ["tool", "tool"]


def test_calls_after_one_that_stops_the_run_do_not_run(run):
    result = run([LIST_ROOT, tool_reply("read_file", path="app.py"),
                  batch(*MAP_SECTIONS, tool_reply("request_report"), tool_reply("read_file", path="app.py"))])
    assert result.state.stop_reason == "agent_finished" and len(result.state.reads) == 1


def test_bad_calls_count_once_per_reply_and_too_many_calls_are_rejected(run):
    three_bad = [batch(BAD_ARGS, BAD_ARGS, BAD_ARGS)] * 2  # 2 replies: under the limit of 3
    assert run(three_bad).state.stop_reason == "llm_failed"  # the script ran out, the limit never hit
    too_many = run([batch(*[tool_reply("list_dir", path=".") for _ in range(13)])])
    assert "too_many_tool_calls" in too_many.provider.calls[-1][-1]["content"]
    assert too_many.state.llm_invalid_output_count == 1


def test_a_batch_tool_records_every_entry_and_checks_each_on_its_own(run):
    sections = [json.loads(reply.tool_calls[0].args_raw) for reply in MAP_SECTIONS]
    ungrounded = {**OBSERVATION, "end_line": 99}  # app.py has 10 lines: this entry alone is rejected
    result = run([LIST_ROOT, tool_reply("read_file", path="app.py"),
                  batch(tool_reply("record_attack_surface", entries=sections),
                        tool_reply("record_observation", entries=[OBSERVATION, ungrounded]),
                        tool_reply("request_report"))])
    assert result.state.stop_reason == "agent_finished" and len(result.provider.calls) == 3
    assert len(result.state.observations) == 1 and not result.state.empty_sections()
    assert broken_rules(result) == set()
    flat = run([LIST_ROOT, tool_reply("read_file", path="app.py"),
                tool_reply("record_observation", entries=[OBSERVATION, ungrounded]),
                tool_reply("record_observation", entries=[])])
    feedback = [json.loads(message["content"]) for message in flat.provider.calls[3][-1:]]
    assert len(feedback[0]["results"]) == 2 and "error" in feedback[0]["results"][1]  # one message per call
    assert "entries must be" in flat.provider.calls[4][-1]["content"]
    as_text = run([tool_reply("record_observation", entries=json.dumps([OBSERVATION]))])
    assert "entries is a string" in as_text.provider.calls[1][-1]["content"]


def test_a_cut_off_reply_runs_its_whole_calls_and_explains_the_cut_one(run):
    cut = batch(tool_reply("read_file", path="app.py"), tool_reply("record_attack_surface"))
    cut.truncated = True
    result = run([LIST_ROOT, cut, dataclasses.replace(LLMReply([], "", 50, 5), truncated=True)])
    assert len(result.state.reads) == 1  # the read before the cut ran
    assert "reply_truncated" in result.provider.calls[2][-1]["content"]  # not "section: Field required"
    assert "reply_truncated" in result.provider.calls[3][-1]["content"]  # a cut reply with no call at all
    assert broken_rules(result) == set()


def test_fifth_observation_ends_the_run(run):
    observation = tool_reply("record_observation", **OBSERVATION)
    state = run([tool_reply("read_file", path="app.py"), *MAP_SECTIONS] + [observation] * 6).state
    assert state.stop_reason == "observation_cap" and len(state.observations) == 5


def test_bad_settings_do_not_start(ws, tmp_path, monkeypatch):
    def errors(workspace=ws, budget=1.0):
        return check_start(build_run_config(str(workspace), str(tmp_path / "o"), budget))
    assert errors() == []
    assert errors(workspace=tmp_path / "nope") == ["workspace_not_a_directory"]
    assert errors(budget=-1) == ["budget_negative"] and errors(budget=float("nan")) == ["budget_not_finite"]
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    assert errors() == []
    monkeypatch.setenv("OPENROUTER_MODEL", "vendor/paid")  # a zero price would make the budget meaningless
    assert errors() == ["price_missing_for_paid_model"]


def test_nothing_is_written_inside_the_workspace(ws, capsys):
    code, _ = run_cli(ws, ws / "out", [])
    assert code == 1 and [path.name for path in ws.iterdir()] == ["app.py"]
    assert "out_inside_workspace" in capsys.readouterr().out


def test_crash_still_writes_a_report(ws, tmp_path, monkeypatch):
    monkeypatch.setattr("feedback_loop.pre_tool_guardrail", lambda *args: 1 / 0)
    code, _ = run_cli(ws, tmp_path / "o", [LIST_ROOT])
    report = json.loads((tmp_path / "o/report.json").read_text())
    assert code == 2 and report["stop_reason"] == "fatal_error"
    assert report["errors"][-1]["code"] == "ZeroDivisionError"


def test_invalid_report_is_marked_and_leaves_no_markdown(tmp_path):
    state = AgentState.new()
    state.status, state.stop_reason = "reporting", "budget"
    state.observations = [{**OBSERVATION, "read_id": "tool-1"}] * 6  # one over the limit
    (tmp_path / "report.md").write_text("# from an earlier run")
    assert write_report(state, OutputWriter(tmp_path, state.run_id)) == "REPORT_WRITE_FAILED"
    assert "report_failure" in json.loads((tmp_path / "report.json").read_text())
    assert not (tmp_path / "report.md").exists()
