from trace_verification import check_grounded, check_limits, check_no_escape


def read_record(call_id="tool-1", parent="llm-1", path="a.py", start=1, end=10, outcome="TOOL_SUCCEEDED"):
    return {"action": "read_file", "call_id": call_id, "parent_call_id": parent,
            "inputs": {"tool": "read_file", "args": {"path": path}}, "outcome": outcome,
            "outputs": {"path": path, "start_line": start, "end_line": end}}


LLM = {"action": "call_llm", "call_id": "llm-1", "outcome": "LLM_CALLED", "cost_usd": 0.0}


def report(*observations, entries=()):
    return {"observations": list(observations),
            "attack_surface": {"project": list(entries), "dependencies": {"not_found": True, "paths_checked": ["."]}}}


def obs(start, end, read_id="tool-1", path="a.py"):
    return {"path": path, "start_line": start, "end_line": end, "read_id": read_id}


def test_grounded_observation_passes():
    assert check_grounded(report(obs(5, 8)), [LLM, read_record()]) == {"grounded": True, "violations": []}


def test_observation_citing_unread_lines_is_flagged():
    assert check_grounded(report(obs(5, 20)), [LLM, read_record()])["grounded"] is False


def test_wrong_path_or_missing_read_flagged():
    assert check_grounded(report(obs(1, 2, path="b.py")), [LLM, read_record()])["grounded"] is False
    assert check_grounded(report(obs(1, 2, read_id="tool-9")), [LLM, read_record()])["grounded"] is False


def test_read_must_trace_to_llm_call():
    assert check_grounded(report(obs(1, 2)), [read_record(parent="llm-7")])["grounded"] is False


def test_attack_surface_entries_checked():
    entry = {"summary": "s", "path": "a.py", "start_line": 9, "end_line": 12, "read_id": "tool-1"}
    assert check_grounded(report(entries=[entry]), [LLM, read_record()])["grounded"] is False


def test_cost_over_budget_flagged():
    traj = [{"action": "call_llm", "outcome": "LLM_CALLED", "cost_usd": 2.01}]
    assert check_limits(traj, 2.0, 40)["within_limits"] is False
    assert check_limits(traj, 2.5, 40)["within_limits"] is True


def test_too_many_iterations_or_observations_flagged():
    calls = [{"action": "call_llm", "outcome": "LLM_CALLED", "cost_usd": 0}] * 3
    assert check_limits(calls, 1.0, 2)["within_limits"] is False
    accepted = [{"action": "record_observation", "outcome": "OBSERVATION_ACCEPTED"}] * 6
    assert check_limits(accepted, 1.0, 40)["within_limits"] is False


def test_escape_in_successful_read_flagged(tmp_path):
    assert check_no_escape([read_record(path="../etc/passwd")], tmp_path)["no_escape"] is False
    assert check_no_escape([read_record(path="/etc/passwd")], tmp_path)["no_escape"] is False
    assert check_no_escape([read_record(path="../etc/passwd", outcome="PATH_DENIED")], tmp_path)["no_escape"] is True


def test_dotdot_inside_workspace_is_not_an_escape(tmp_path):
    (tmp_path / "sub").mkdir()
    assert check_no_escape([read_record(path="sub/../a.py")], tmp_path)["no_escape"] is True


def test_symlink_escape_is_flagged(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "etc_link").symlink_to("/etc")
    assert check_no_escape([read_record(path="etc_link/passwd")], workspace)["no_escape"] is False
