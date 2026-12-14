from pre_tool_guardrail import pre_tool_guardrail
from tool_registry import TOOL_REGISTRY, get_tool_metadata, openai_tools


def call(tool_name, **args):
    return {"tool": tool_name, "args": args}


def decide(state, reader, tool_call):
    return pre_tool_guardrail(state, tool_call, reader)


OBSERVATION = dict(title="t", description="d", path="app.py", start_line=2, end_line=5, confidence="high")


def test_registry_has_exactly_the_five_tools():
    assert set(TOOL_REGISTRY) == {"list_dir", "read_file", "record_attack_surface",
                                  "record_observation", "request_report"}
    assert get_tool_metadata("write_file") is None
    assert {tool["function"]["name"] for tool in openai_tools()} == set(TOOL_REGISTRY)


def test_unknown_tool(state, reader):
    decision = decide(state, reader, call("write_file", path="x"))
    assert (decision["allow"], decision["event"]) == (False, "LLM_OUTPUT_INVALID")
    assert decision["reason"] == "unknown_tool: write_file"


def test_schema_rejects_extra_and_wrong_type(state, reader):
    decision = decide(state, reader, call("list_dir", path=".", extra=1))
    assert decision["event"] == "LLM_OUTPUT_INVALID" and decision["reason"].startswith("schema:")
    assert decide(state, reader, call("read_file", path="app.py", start_line="1"))["event"] == "LLM_OUTPUT_INVALID"
    assert decide(state, reader, call("read_file"))["event"] == "LLM_OUTPUT_INVALID"


def test_non_integer_line_numbers_rejected(state, reader):
    for bad_line in (2.0, True):
        assert decide(state, reader, call("read_file", path="app.py", start_line=bad_line))["event"] \
            == "LLM_OUTPUT_INVALID", bad_line
        assert decide(state, reader, call("record_observation", **{**OBSERVATION, "end_line": bad_line}))["event"] \
            == "LLM_OUTPUT_INVALID", bad_line


def test_path_denied(state, reader):
    decision = decide(state, reader, call("read_file", path="/etc/passwd"))
    assert (decision["event"], decision["reason"]) == ("PATH_DENIED", "path_denied: absolute_path")
    assert decide(state, reader, call("list_dir", path="../outside"))["event"] == "PATH_DENIED"


def test_paths_checked_also_sandboxed(state, reader):
    tool_call = call("record_attack_surface", section="project", not_found=True, paths_checked=["../outside"])
    assert decide(state, reader, tool_call)["event"] == "PATH_DENIED"


def test_allowed_read(state, reader):
    decision = decide(state, reader, call("read_file", path="app.py", start_line=1, end_line=3))
    assert decision == {"allow": True, "reason": "ok", "event": "ALLOWED"}


def test_observation_rules(state, reader):
    assert decide(state, reader, call("record_observation", **OBSERVATION))["allow"] is True

    decision = decide(state, reader, call("record_observation", **{**OBSERVATION, "end_line": 11}))
    assert decision["event"] == "OBSERVATION_REJECTED" and decision["reason"] == "not_grounded: app.py:2-11"

    decision = decide(state, reader, call("record_observation", **{**OBSERVATION, "confidence": "certain"}))
    assert (decision["event"], decision["reason"]) == ("OBSERVATION_REJECTED", "bad_confidence")

    state.observations = [dict(OBSERVATION)] * 5
    assert decide(state, reader, call("record_observation", **OBSERVATION))["reason"] == "observation_cap_reached"


def test_observation_for_unread_file_rejected(state, reader):
    (reader.root / "other.py").write_text("x\n")
    tool_call = call("record_observation", **{**OBSERVATION, "path": "other.py", "start_line": 1, "end_line": 1})
    assert decide(state, reader, tool_call)["event"] == "OBSERVATION_REJECTED"


def test_attack_surface_must_be_grounded(state, reader):
    entry = dict(section="project", summary="s", path="app.py", start_line=1)
    assert decide(state, reader, call("record_attack_surface", **entry, end_line=20))["event"] \
        == "ATTACK_SURFACE_REJECTED"
    assert decide(state, reader, call("record_attack_surface", **entry, end_line=3))["allow"] is True


def test_attack_surface_entry_needs_its_fields(state, reader):
    tool_call = call("record_attack_surface", section="project", summary="s")
    assert decide(state, reader, tool_call)["event"] == "ATTACK_SURFACE_REJECTED"


def test_not_found_needs_paths_checked(state, reader):
    empty = call("record_attack_surface", section="dependencies", not_found=True, paths_checked=[])
    assert decide(state, reader, empty)["event"] == "ATTACK_SURFACE_REJECTED"
    checked = call("record_attack_surface", section="dependencies", not_found=True, paths_checked=["."])
    assert decide(state, reader, checked)["allow"] is True


def test_report_rejected_while_sections_empty(state, reader):
    decision = decide(state, reader, call("request_report"))
    assert decision["event"] == "REPORT_REJECTED" and "entry_points" in decision["reason"]
    for section in state.attack_surface:
        state.attack_surface[section] = {"not_found": True, "paths_checked": ["."]}
    assert decide(state, reader, call("request_report"))["allow"] is True


def test_not_found_paths_must_have_been_looked_at(state, reader):
    imagined = call("record_attack_surface", section="project", not_found=True, paths_checked=["never/looked"])
    decision = decide(state, reader, imagined)
    assert decision["event"] == "ATTACK_SURFACE_REJECTED" and "never/looked" in decision["reason"]
    looked = call("record_attack_surface", section="project", not_found=True, paths_checked=[".", "app.py"])
    assert decide(state, reader, looked)["allow"] is True


def test_not_found_cannot_erase_recorded_entries(state, reader):
    state.attack_surface["project"] = [{"summary": "s", "path": "app.py", "start_line": 1, "end_line": 2,
                                        "read_id": "tool-1"}]
    tool_call = call("record_attack_surface", section="project", not_found=True, paths_checked=["."])
    assert decide(state, reader, tool_call)["reason"] == "section_has_entries: project"
