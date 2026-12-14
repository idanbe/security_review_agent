from state import SECTIONS, AgentState


def test_new_state_defaults():
    s = AgentState.new()
    assert len(s.run_id) == 12 and s.status == "idle" and s.stop_reason is None
    assert s.attack_surface == {sec: [] for sec in SECTIONS}
    assert AgentState.new().run_id != s.run_id


def test_find_read_inside_range():
    s = AgentState.new()
    s.reads.append({"read_id": "tool-3", "path": "app/main.py", "start_line": 10, "end_line": 50})
    assert s.find_read("app/main.py", 12, 20) == "tool-3"
    assert s.find_read("./app/main.py", 10, 50) == "tool-3"
    assert s.find_read("app/main.py", 45, 60) is None
    assert s.find_read("app/main.py", 20, 12) is None
    assert s.find_read("app/other.py", 12, 20) is None


def test_empty_sections():
    s = AgentState.new()
    assert s.empty_sections() == list(SECTIONS)
    s.attack_surface["project"] = {"not_found": True, "paths_checked": ["."]}
    s.attack_surface["dependencies"] = [
        {"summary": "x", "path": "a", "start_line": 1, "end_line": 1, "read_id": "tool-1"}]
    assert s.empty_sections() == ["entry_points", "trust_boundaries", "secrets_config"]


def test_add_error_and_summary():
    s = AgentState.new()
    s.add_error("validator", "PATH_DENIED", "path_denied: absolute_path")
    assert s.errors == [{"source": "validator", "code": "PATH_DENIED", "reason": "path_denied: absolute_path"}]
    summary = s.summary()
    assert summary["empty_sections"] == list(SECTIONS) and summary["observations"]["count"] == 0
