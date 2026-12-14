import os

from pre_tool_guardrail import pre_tool_guardrail
from state import SECTIONS
from tools import run_tool

OBSERVATION = dict(title="t", description="d", path="app.py", start_line=2, end_line=5, confidence="low")


def test_read_records_clamped_range(state, reader):
    event, output = run_tool("read_file", {"path": "app.py", "start_line": 5, "end_line": 999},
                             state, reader, "tool-7")
    assert event == "TOOL_SUCCEEDED"
    assert state.reads[-1] == {"read_id": "tool-7", "path": "app.py", "start_line": 5, "end_line": 10}
    assert output["read_id"] == "tool-7" and output["total_lines"] == 10
    assert output["lines"][0] == "line 5"  # raw lines; post_tool_guardrail wraps them


def test_read_failure_is_tool_failed(state, reader):
    state.llm_invalid_output_count = 2
    assert run_tool("read_file", {"path": "nope.py"}, state, reader, "tool-8") == \
        ("TOOL_FAILED", {"error": "not_found"})
    assert state.llm_invalid_output_count == 2


def test_success_resets_invalid_count(state, reader):
    state.listed_dirs.clear()
    state.llm_invalid_output_count = 2
    event, listing = run_tool("list_dir", {"path": "./"}, state, reader, "tool-8")
    assert event == "TOOL_SUCCEEDED" and listing["entries"][0]["name"] == "app.py"
    assert state.llm_invalid_output_count == 0 and state.listed_dirs == ["."]
    run_tool("list_dir", {"path": "."}, state, reader, "tool-9")
    assert state.listed_dirs == ["."]


def test_attack_surface_entry_gets_read_id(state, reader):
    entry = {"section": "project", "summary": "s", "path": "app.py", "start_line": 1, "end_line": 3}
    assert run_tool("record_attack_surface", entry, state, reader, "tool-2")[0] == "ATTACK_SURFACE_RECORDED"
    assert state.attack_surface["project"] == [
        {"summary": "s", "path": "app.py", "start_line": 1, "end_line": 3, "read_id": "tool-1"}]


def test_not_found_then_entry_replaces_it(state, reader):
    run_tool("record_attack_surface", {"section": "project", "not_found": True, "paths_checked": ["."]},
             state, reader, "tool-2")
    assert state.attack_surface["project"] == {"not_found": True, "paths_checked": ["."]}
    run_tool("record_attack_surface", {"section": "project", "summary": "s", "path": "app.py",
                                       "start_line": 1, "end_line": 3}, state, reader, "tool-3")
    assert len(state.attack_surface["project"]) == 1


def test_observation_accepted_with_read_id(state, reader):
    assert run_tool("record_observation", OBSERVATION, state, reader, "tool-4")[0] == "OBSERVATION_ACCEPTED"
    assert state.observations == [{**OBSERVATION, "read_id": "tool-1"}]


def test_fifth_observation_hits_cap_only_when_sections_done(state, reader):
    state.observations = [dict(OBSERVATION)] * 4
    for section in SECTIONS:
        state.attack_surface[section] = {"not_found": True, "paths_checked": ["."]}
    assert run_tool("record_observation", OBSERVATION, state, reader, "tool-9")[0] == "OBSERVATION_CAP_REACHED"
    assert state.observations[-1]["read_id"] == "tool-1"


def test_fifth_observation_with_empty_section_is_accepted(state, reader):
    state.observations = [dict(OBSERVATION)] * 4
    assert run_tool("record_observation", OBSERVATION, state, reader, "tool-9")[0] == "OBSERVATION_ACCEPTED"


def test_request_report(state, reader):
    assert run_tool("request_report", {}, state, reader, "tool-5")[0] == "REPORT_REQUESTED"


def test_citation_must_name_the_file_actually_read(state, reader):
    root = reader.root
    (root / "deep" / "dir").mkdir(parents=True)
    os.symlink("deep/dir", root / "link")
    (root / "deep" / "secret.py").write_text("".join(f"s{number}\n" for number in range(1, 11)))
    (root / "secret.py").write_text("only line\n")
    state.reads.clear()
    run_tool("read_file", {"path": "link/../secret.py"}, state, reader, "tool-2")
    assert state.reads[-1]["path"] == "deep/secret.py"

    def observation_on(path):
        return {"tool": "record_observation",
                "args": {**OBSERVATION, "path": path, "start_line": 5, "end_line": 9}}
    assert pre_tool_guardrail(state, observation_on("secret.py"), reader)["event"] == "OBSERVATION_REJECTED"
    assert pre_tool_guardrail(state, observation_on("deep/secret.py"), reader)["allow"] is True
    assert pre_tool_guardrail(state, observation_on("link/../secret.py"), reader)["allow"] is True
    run_tool("record_observation", observation_on("link/../secret.py")["args"], state, reader, "tool-3")
    assert state.observations[-1]["path"] == "deep/secret.py"


def test_recorded_finding_resets_invalid_count(state, reader):
    """§6: the limit counts invalid outputs *in a row*, so any accepted tool call breaks the row."""
    state.llm_invalid_output_count = 2
    assert run_tool("record_observation", OBSERVATION, state, reader, "tool-4")[0] == "OBSERVATION_ACCEPTED"
    assert state.llm_invalid_output_count == 0
    state.llm_invalid_output_count = 2
    entry = {"section": "project", "summary": "s", "path": "app.py", "start_line": 1, "end_line": 3}
    run_tool("record_attack_surface", entry, state, reader, "tool-5")
    assert state.llm_invalid_output_count == 0
