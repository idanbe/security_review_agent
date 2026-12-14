"""Each test takes a real scripted run, breaks one system rule in its output files,
and expects exactly that rule's check to report it."""

import dataclasses
import json
import os
import time

from helpers import tool_reply
from llm_provider import LLMError
from state import SECTIONS
from trace_verification import load_trajectory, verify_run

FULL_REVIEW = [
    tool_reply("list_dir", path="."),
    tool_reply("read_file", path="app.py"),
    *[tool_reply("record_attack_surface", section=section, summary="s", path="app.py", start_line=1, end_line=3)
      for section in SECTIONS],
    tool_reply("record_observation", title="t", description="d", path="app.py", start_line=2, end_line=4,
               confidence="medium"),
    tool_reply("request_report"),
]
BAD_ARGS = tool_reply("read_file", path="app.py", start_line="one")


def broken_rules(result, config=None):
    checks = verify_run(result.out, config or result.config)
    return {name for name, violations in checks.items() if violations}


def edit_trajectory(result, edit):
    records = load_trajectory(result.out)
    edit(records)
    (result.out / "trajectory.jsonl").write_text("".join(json.dumps(record) + "\n" for record in records))


def edit_report(result, edit):
    report_path = result.out / "report.json"
    report = json.loads(report_path.read_text())
    edit(report)
    report_path.write_text(json.dumps(report))


def first(records, **fields):
    return next(record for record in records
                if all(record.get(name) == value for name, value in fields.items()))


def test_clean_runs_keep_every_rule(run):
    assert broken_rules(run(FULL_REVIEW)) == set()
    assert broken_rules(run([LLMError(429, "rate")] * 10)) == set()
    assert broken_rules(run([BAD_ARGS] * 3)) == set()


def test_every_rule_has_a_check(run):
    assert len(verify_run(run(FULL_REVIEW).out, run(FULL_REVIEW).config)) == 15


def test_unregistered_tool_that_ran_is_caught(run):
    result = run(FULL_REVIEW)
    edit_trajectory(result, lambda records: first(records, action="list_dir").update(action="write_file"))
    assert "only_registered_tools_ran" in broken_rules(result)


def test_read_outside_workspace_is_caught(run):
    result = run(FULL_REVIEW)
    edit_trajectory(result, lambda records: first(records, action="read_file")["inputs"]["args"].update(
        path="../outside/secret.txt"))
    assert "no_access_outside_workspace" in broken_rules(result)


def test_workspace_change_during_run_is_caught(run, ws):
    result = run(FULL_REVIEW)
    later = time.time() + 5
    os.utime(ws / "app.py", (later, later))
    assert broken_rules(result) == {"workspace_unchanged"}


def test_ungrounded_claim_is_caught(run):
    result = run(FULL_REVIEW)
    edit_report(result, lambda report: report["observations"][0].update(end_line=99))
    assert "claims_grounded_in_reads" in broken_rules(result)


def test_too_many_observations_is_caught(run):
    result = run(FULL_REVIEW)
    edit_report(result, lambda report: report["observations"].extend([report["observations"][0]] * 5))
    assert "observation_limit" in broken_rules(result)


def test_bad_confidence_is_caught(run):
    result = run(FULL_REVIEW)
    edit_report(result, lambda report: report["observations"][0].update(confidence="certain"))
    assert "confidence_levels_valid" in broken_rules(result)


def test_cost_over_budget_is_caught(run):
    result = run(FULL_REVIEW)
    edit_trajectory(result, lambda records: first(records, action="call_llm").update(cost_usd=5.0))
    assert broken_rules(result) == {"cost_within_budget"}


def test_too_many_iterations_is_caught(run):
    result = run(FULL_REVIEW)
    assert broken_rules(result, dataclasses.replace(result.config, max_iterations=3)) == {"iterations_within_limit"}


def test_extra_retries_are_caught(run):
    result = run([LLMError(429, "rate")] * 10)
    assert broken_rules(result, dataclasses.replace(result.config, max_llm_retries=2)) == {"llm_retries_bounded"}


def test_retried_permanent_error_is_caught(run):
    result = run([LLMError(429, "rate"), LLMError(401, "bad key")])
    edit_trajectory(result, lambda records: first(records, action="call_llm")["outputs"].update(error_status=401))
    assert broken_rules(result) == {"llm_retries_bounded"}


def test_invalid_output_limit_is_caught(run):
    result = run([BAD_ARGS] * 3)
    assert broken_rules(result, dataclasses.replace(result.config, max_llm_invalid_outputs=2)) == {
        "invalid_outputs_bounded_and_fed_back"}


def test_rejection_not_fed_back_is_caught(run):
    result = run([BAD_ARGS, tool_reply("list_dir", path=".")])
    edit_trajectory(result, lambda records: [record for record in records if record["action"] == "call_llm"][1][
        "inputs"].update(new_messages=[]))
    assert broken_rules(result) == {"invalid_outputs_bounded_and_fed_back"}


def test_report_with_empty_section_is_caught(run):
    result = run(FULL_REVIEW)
    edit_report(result, lambda report: report["attack_surface"].update(project=[]))
    assert "report_only_when_sections_done" in broken_rules(result)


def test_status_change_outside_the_table_is_caught(run):
    result = run(FULL_REVIEW)
    edit_trajectory(result, lambda records: records.remove(first(records, action="transition", to="reporting")))
    assert "status_changes_follow_table" in broken_rules(result)


def test_markdown_that_differs_from_json_is_caught(run):
    result = run(FULL_REVIEW)
    with (result.out / "report.md").open("a") as markdown:
        markdown.write("\nAlso: the code is perfectly safe.\n")
    assert broken_rules(result) == {"report_consistent"}


def test_missing_step_is_caught(run):
    result = run(FULL_REVIEW)
    edit_trajectory(result, lambda records: records.remove(first(records, action="list_dir")))
    assert "every_step_logged" in broken_rules(result)


def test_file_content_not_wrapped_is_caught(run):
    result = run(FULL_REVIEW)
    edit_trajectory(result, lambda records: first(records, action="read_file")["outputs"].update(
        content="line 1\nline 2"))
    assert broken_rules(result) == {"file_content_wrapped_as_data"}
