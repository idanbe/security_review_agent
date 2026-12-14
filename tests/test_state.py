from state import SECTIONS, AgentState


def test_new_state_defaults():
    agent_state = AgentState.new()
    assert len(agent_state.run_id) == 12 and agent_state.status == "idle" and agent_state.stop_reason is None
    assert agent_state.attack_surface == {section: [] for section in SECTIONS}
    assert AgentState.new().run_id != agent_state.run_id


def test_find_read_inside_range():
    agent_state = AgentState.new()
    agent_state.reads.append({"read_id": "tool-3", "path": "app/main.py", "start_line": 10, "end_line": 50})
    assert agent_state.find_read("app/main.py", 12, 20) == "tool-3"
    assert agent_state.find_read("./app/main.py", 10, 50) == "tool-3"
    assert agent_state.find_read("app/main.py", 45, 60) is None
    assert agent_state.find_read("app/main.py", 20, 12) is None
    assert agent_state.find_read("app/other.py", 12, 20) is None


def test_empty_sections():
    agent_state = AgentState.new()
    assert agent_state.empty_sections() == list(SECTIONS)
    agent_state.attack_surface["project"] = {"not_found": True, "paths_checked": ["."]}
    agent_state.attack_surface["dependencies"] = [
        {"summary": "x", "path": "a", "start_line": 1, "end_line": 1, "read_id": "tool-1"}]
    assert agent_state.empty_sections() == ["entry_points", "trust_boundaries", "secrets_config"]


def test_add_error_and_summary():
    agent_state = AgentState.new()
    agent_state.add_error("validator", "PATH_DENIED", "path_denied: absolute_path")
    assert agent_state.errors == [{"source": "validator", "code": "PATH_DENIED", "reason": "path_denied: absolute_path"}]
    summary = agent_state.summary()
    assert summary["empty_sections"] == list(SECTIONS) and summary["observations"]["count"] == 0
