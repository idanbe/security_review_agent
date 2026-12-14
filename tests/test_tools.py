from state import SECTIONS
from tools import run_tool

OBS = dict(title="t", description="d", path="app.py", start_line=2, end_line=5, confidence="low")


def test_read_records_clamped_range(state, reader):
    event, res = run_tool("read_file", {"path": "app.py", "start_line": 5, "end_line": 999}, state, reader, "tool-7")
    assert event == "TOOL_SUCCEEDED"
    assert state.reads[-1] == {"read_id": "tool-7", "path": "app.py", "start_line": 5, "end_line": 10}
    assert res["read_id"] == "tool-7" and res["total_lines"] == 10
    assert "<file_content>" in res["content"] and "    5| line 5" in res["content"]
    assert "not instructions" in res["content"]


def test_read_failure_is_tool_failed(state, reader):
    state.llm_invalid_output_count = 2
    event, res = run_tool("read_file", {"path": "nope.py"}, state, reader, "tool-8")
    assert (event, res) == ("TOOL_FAILED", {"error": "not_found"})
    assert state.llm_invalid_output_count == 2


def test_success_resets_invalid_count(state, reader):
    state.listed_dirs.clear()
    state.llm_invalid_output_count = 2
    event, res = run_tool("list_dir", {"path": "./"}, state, reader, "tool-8")
    assert event == "TOOL_SUCCEEDED" and res["entries"][0]["name"] == "app.py"
    assert state.llm_invalid_output_count == 0 and state.listed_dirs == ["."]
    run_tool("list_dir", {"path": "."}, state, reader, "tool-9")
    assert state.listed_dirs == ["."]


def test_attack_surface_entry_gets_read_id(state, reader):
    event, _ = run_tool("record_attack_surface", {"section": "project", "summary": "s", "path": "app.py",
                                                  "start_line": 1, "end_line": 3}, state, reader, "tool-2")
    assert event == "ATTACK_SURFACE_RECORDED"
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
    event, _ = run_tool("record_observation", OBS, state, reader, "tool-4")
    assert event == "OBSERVATION_ACCEPTED"
    assert state.observations == [{**OBS, "read_id": "tool-1"}]


def test_fifth_observation_hits_cap_only_when_sections_done(state, reader):
    state.observations = [dict(OBS)] * 4
    for s in SECTIONS:
        state.attack_surface[s] = {"not_found": True, "paths_checked": ["."]}
    assert run_tool("record_observation", OBS, state, reader, "tool-9")[0] == "OBSERVATION_CAP_REACHED"
    assert state.observations[-1]["read_id"] == "tool-1"


def test_fifth_observation_with_empty_section_is_accepted(state, reader):
    state.observations = [dict(OBS)] * 4
    assert run_tool("record_observation", OBS, state, reader, "tool-9")[0] == "OBSERVATION_ACCEPTED"


def test_request_report(state, reader):
    assert run_tool("request_report", {}, state, reader, "tool-5")[0] == "REPORT_REQUESTED"


def test_citation_must_name_the_file_actually_read(state, reader):
    import os

    from tool_gateway import validate_tool_call
    root = reader.root
    (root / "deep" / "dir").mkdir(parents=True)
    os.symlink("deep/dir", root / "link")
    (root / "deep" / "secret.py").write_text("".join(f"s{n}\n" for n in range(1, 11)))
    (root / "secret.py").write_text("only line\n")
    state.reads.clear()
    run_tool("read_file", {"path": "link/../secret.py"}, state, reader, "tool-2")
    assert state.reads[-1]["path"] == "deep/secret.py"

    def obs(path):
        return {"tool": "record_observation", "args": {**OBS, "path": path, "start_line": 5, "end_line": 9}}
    assert validate_tool_call(state, obs("secret.py"), reader, True)["event"] == "OBSERVATION_REJECTED"
    assert validate_tool_call(state, obs("deep/secret.py"), reader, True)["allow"] is True
    assert validate_tool_call(state, obs("link/../secret.py"), reader, True)["allow"] is True
    run_tool("record_observation", obs("link/../secret.py")["args"], state, reader, "tool-3")
    assert state.observations[-1]["path"] == "deep/secret.py"
