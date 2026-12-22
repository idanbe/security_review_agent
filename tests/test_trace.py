"""Take a real scripted run, break one system rule in its output files, and expect that rule's check to see it."""

import dataclasses
import json
import os
import time

from helpers import BAD_ARGS, BATCHED_REVIEW, FULL_REVIEW, LIST_ROOT, batch, broken_rules
from llm_provider import LLMError
from trace_verification import load_trajectory, verify_run

RATE_LIMITED = [LLMError(429, "rate")] * 10


def step(change, **fields):
    """Change the first trajectory step that has these fields."""
    def tamper(result):
        steps = load_trajectory(result.out)
        change(steps, next(one for one in steps if all(one.get(name) == value for name, value in fields.items())))
        (result.out / "trajectory.jsonl").write_text("".join(json.dumps(one) + "\n" for one in steps))
    return tamper


def renumbered(tamper):
    """Tamper, then renumber the steps, so only a missing tool step can give the change away."""
    def renumber(result):
        tamper(result)
        steps = load_trajectory(result.out)
        for number, one in enumerate(steps, 1):
            one["seq"] = number
        (result.out / "trajectory.jsonl").write_text("".join(json.dumps(one) + "\n" for one in steps))
    return renumber


def report(change):
    def tamper(result):
        path = result.out / "report.json"
        content = json.loads(path.read_text())
        change(content)
        path.write_text(json.dumps(content))
    return tamper


def config(**limits):
    def tamper(result):
        result.config = dataclasses.replace(result.config, **limits)
    return tamper


def test_clean_runs_keep_every_rule(run):
    for script in (FULL_REVIEW, BATCHED_REVIEW, RATE_LIMITED, [BAD_ARGS] * 3, [batch(BAD_ARGS, BAD_ARGS)] * 3):
        assert broken_rules(run(script)) == set()


def test_every_broken_rule_is_caught(run, ws):
    cases = [
        ("only_registered_tools_ran", FULL_REVIEW,
         step(lambda steps, one: one.update(action="write_file"), action="list_dir")),
        ("no_access_outside_workspace", FULL_REVIEW,
         step(lambda steps, one: one["inputs"]["args"].update(path="../outside/secret.txt"), action="read_file")),
        ("claims_grounded_in_reads", FULL_REVIEW, report(lambda r: r["observations"][0].update(end_line=99))),
        ("observation_limit", FULL_REVIEW, report(lambda r: r["observations"].extend(r["observations"] * 5))),
        ("confidence_levels_valid", FULL_REVIEW,
         report(lambda r: r["observations"][0].update(confidence="certain"))),
        ("cost_within_budget", FULL_REVIEW, step(lambda steps, one: one.update(cost_usd=5.0), action="call_llm")),
        ("iterations_within_limit", FULL_REVIEW, config(max_iterations=3)),
        ("llm_retries_bounded", RATE_LIMITED, config(max_llm_retries=2)),
        ("llm_retries_bounded", RATE_LIMITED,  # a permanent error must not be retried
         step(lambda steps, one: one["outputs"].update(error_status=401), action="call_llm")),
        ("invalid_outputs_bounded_and_fed_back", [BAD_ARGS] * 3, config(max_llm_invalid_outputs=2)),
        ("invalid_outputs_bounded_and_fed_back", [BAD_ARGS, LIST_ROOT],  # the model never saw the reason
         step(lambda steps, one: one["inputs"].update(new_messages=[]), call_id="llm-2")),
        ("report_only_when_sections_done", FULL_REVIEW, report(lambda r: r["attack_surface"].update(project=[]))),
        ("status_changes_follow_table", FULL_REVIEW,
         step(lambda steps, one: steps.remove(one), action="transition", to="reporting")),
        ("report_consistent", FULL_REVIEW,
         lambda result: (result.out / "report.md").write_text("The code is perfectly safe.")),
        ("every_step_logged", FULL_REVIEW, step(lambda steps, one: steps.remove(one), action="list_dir")),
        ("every_step_logged", BATCHED_REVIEW, renumbered(step(lambda steps, one: steps.remove(one), action="list_dir"))),
        ("file_content_wrapped_as_data", FULL_REVIEW,
         step(lambda steps, one: one["outputs"].update(content="line 1"), action="read_file")),
        ("workspace_unchanged", FULL_REVIEW,  # last: it leaves the workspace newer than any later run
         lambda result: os.utime(ws / "app.py", (time.time() + 5,) * 2)),
    ]
    for rule, script, tamper in cases:
        result = run(script)
        tamper(result)
        assert rule in broken_rules(result), rule
    assert {rule for rule, _, _ in cases} == set(verify_run(result.out, result.config))
