from tool_gateway import validate_tool_call
from tool_registry import TOOL_REGISTRY, get_tool_metadata, openai_tools


def call(tool, **args):
    return {"tool": tool, "args": args}


OBS = dict(title="t", description="d", path="app.py", start_line=2, end_line=5, confidence="high")


def test_registry_has_exactly_the_five_tools():
    assert set(TOOL_REGISTRY) == {"list_dir", "read_file", "record_attack_surface",
                                  "record_observation", "request_report"}
    assert get_tool_metadata("write_file") is None
    assert {t["function"]["name"] for t in openai_tools()} == set(TOOL_REGISTRY)


def test_unknown_tool(state, reader):
    d = validate_tool_call(state, call("write_file", path="x"), reader, True)
    assert (d["allow"], d["event"]) == (False, "LLM_OUTPUT_INVALID")
    assert d["reason"] == "unknown_tool: write_file"


def test_schema_rejects_extra_and_wrong_type(state, reader):
    d = validate_tool_call(state, call("list_dir", path=".", x=1), reader, True)
    assert d["event"] == "LLM_OUTPUT_INVALID" and d["reason"].startswith("schema:")
    d = validate_tool_call(state, call("read_file", path="app.py", start_line="1"), reader, True)
    assert d["event"] == "LLM_OUTPUT_INVALID"
    d = validate_tool_call(state, call("read_file"), reader, True)
    assert d["event"] == "LLM_OUTPUT_INVALID"


def test_path_denied(state, reader):
    d = validate_tool_call(state, call("read_file", path="/etc/passwd"), reader, True)
    assert (d["event"], d["reason"]) == ("PATH_DENIED", "path_denied: absolute_path")
    d = validate_tool_call(state, call("list_dir", path="../outside"), reader, True)
    assert d["event"] == "PATH_DENIED"


def test_paths_checked_also_sandboxed(state, reader):
    d = validate_tool_call(state, call("record_attack_surface", section="project", not_found=True,
                                       paths_checked=["../outside"]), reader, True)
    assert d["event"] == "PATH_DENIED"


def test_allowed_read(state, reader):
    d = validate_tool_call(state, call("read_file", path="app.py", start_line=1, end_line=3), reader, True)
    assert d == {"allow": True, "reason": "ok", "event": "ALLOWED"}


def test_observation_rules(state, reader):
    assert validate_tool_call(state, call("record_observation", **OBS), reader, True)["allow"] is True
    d = validate_tool_call(state, call("record_observation", **{**OBS, "end_line": 11}), reader, True)
    assert d["event"] == "OBSERVATION_REJECTED" and d["reason"] == "not_grounded: app.py:2-11"
    d = validate_tool_call(state, call("record_observation", **{**OBS, "confidence": "certain"}), reader, True)
    assert (d["event"], d["reason"]) == ("OBSERVATION_REJECTED", "bad_confidence")
    state.observations = [dict(OBS)] * 5
    d = validate_tool_call(state, call("record_observation", **OBS), reader, True)
    assert d["reason"] == "observation_cap_reached"


def test_observation_for_unread_file_rejected(state, reader):
    (reader.root / "other.py").write_text("x\n")
    d = validate_tool_call(state, call("record_observation", **{**OBS, "path": "other.py",
                                                               "start_line": 1, "end_line": 1}), reader, True)
    assert d["event"] == "OBSERVATION_REJECTED"


def test_attack_surface_must_be_grounded(state, reader):
    d = validate_tool_call(state, call("record_attack_surface", section="project", summary="s",
                                       path="app.py", start_line=1, end_line=20), reader, True)
    assert d["event"] == "ATTACK_SURFACE_REJECTED"
    d = validate_tool_call(state, call("record_attack_surface", section="project", summary="s",
                                       path="app.py", start_line=1, end_line=3), reader, True)
    assert d["allow"] is True


def test_attack_surface_entry_needs_its_fields(state, reader):
    d = validate_tool_call(state, call("record_attack_surface", section="project", summary="s"), reader, True)
    assert d["event"] == "ATTACK_SURFACE_REJECTED"


def test_not_found_needs_paths_checked(state, reader):
    d = validate_tool_call(state, call("record_attack_surface", section="dependencies",
                                       not_found=True, paths_checked=[]), reader, True)
    assert d["event"] == "ATTACK_SURFACE_REJECTED"
    d = validate_tool_call(state, call("record_attack_surface", section="dependencies",
                                       not_found=True, paths_checked=["."]), reader, True)
    assert d["allow"] is True


def test_report_rejected_while_sections_empty_and_budget_left(state, reader):
    d = validate_tool_call(state, call("request_report"), reader, True)
    assert d["event"] == "REPORT_REJECTED" and "entry_points" in d["reason"]
    assert validate_tool_call(state, call("request_report"), reader, False)["allow"] is True


def test_non_integer_line_numbers_rejected(state, reader):
    for bad in (2.0, True):
        d = validate_tool_call(state, call("read_file", path="app.py", start_line=bad), reader, True)
        assert d["event"] == "LLM_OUTPUT_INVALID", bad
        d = validate_tool_call(state, call("record_observation", **{**OBS, "end_line": bad}), reader, True)
        assert d["event"] == "LLM_OUTPUT_INVALID", bad
