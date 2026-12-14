import json

import pytest

from output import OutputWriter
from report import build_report, render_markdown, validate_report, write_report
from state import SECTIONS, AgentState

OBS = dict(title="Hardcoded key", description="d", path="app.py", start_line=2, end_line=5,
           confidence="high", read_id="tool-1")


def reporting_state(stop_reason="budget"):
    agent_state = AgentState.new()
    agent_state.status = "reporting"
    agent_state.stop_reason = stop_reason
    return agent_state


def test_partial_report_is_schema_valid():
    report = build_report(reporting_state())
    assert validate_report(report) == []
    assert report["attack_surface"]["dependencies"] == [] and report["stop_reason"] == "budget"


def test_full_report_is_schema_valid():
    agent_state = reporting_state("agent_finished")
    agent_state.observations = [dict(OBS)]
    agent_state.attack_surface["project"] = [{"summary": "Flask", "path": "app.py", "start_line": 1,
                                    "end_line": 3, "read_id": "tool-1"}]
    agent_state.attack_surface["dependencies"] = {"not_found": True, "paths_checked": [".", "requirements.txt"]}
    agent_state.add_error("llm", 429, "rate limited")
    assert validate_report(build_report(agent_state)) == []


def test_schema_rejects_six_observations_and_bad_confidence():
    agent_state = reporting_state()
    agent_state.observations = [dict(OBS)] * 6
    assert validate_report(build_report(agent_state))
    agent_state.observations = [{**OBS, "confidence": "certain"}]
    assert validate_report(build_report(agent_state))


def test_markdown_shows_grounding():
    agent_state = reporting_state("agent_finished")
    agent_state.observations = [dict(OBS)]
    agent_state.attack_surface["dependencies"] = {"not_found": True, "paths_checked": ["requirements.txt"]}
    md = render_markdown(build_report(agent_state))
    assert "`app.py:2-5`" in md and "read tool-1" in md and "[high]" in md
    assert "Not found. Checked: requirements.txt" in md
    assert "Not covered before the run stopped." in md


def test_markdown_without_observations():
    md = render_markdown(build_report(reporting_state("agent_finished")))
    assert "No observations recorded." in md


def test_valid_report_writes_both_files(tmp_path):
    agent_state = reporting_state()
    assert write_report(agent_state, OutputWriter(tmp_path, agent_state.run_id)) == "REPORT_WRITTEN"
    assert agent_state.report_status == "written"
    assert json.loads((tmp_path / "report.json").read_text())["run_id"] == agent_state.run_id
    assert (tmp_path / "report.md").exists()


def test_invalid_report_writes_no_markdown(tmp_path):
    agent_state = reporting_state()
    agent_state.observations = [{"title": "x"}]
    assert write_report(agent_state, OutputWriter(tmp_path, agent_state.run_id)) == "REPORT_WRITE_FAILED"
    assert agent_state.report_status == "failed"
    assert "report_failure" in json.loads((tmp_path / "report.json").read_text())
    assert not (tmp_path / "report.md").exists()


def test_unwritable_out_dir_prints_json(tmp_path, capsys, monkeypatch):
    agent_state = reporting_state()
    writer = OutputWriter(tmp_path, agent_state.run_id)

    def fail(*args):
        raise OSError("read-only fs")
    monkeypatch.setattr(writer, "write_atomic", fail)
    assert write_report(agent_state, writer) == "REPORT_WRITE_FAILED"
    assert json.loads(capsys.readouterr().out)["run_id"] == agent_state.run_id


def test_write_report_requires_reporting_status(tmp_path):
    agent_state = AgentState.new()
    agent_state.status = "running"
    with pytest.raises(RuntimeError):
        write_report(agent_state, OutputWriter(tmp_path, agent_state.run_id))


def test_schema_enums_match_code_constants():
    from config import CONFIDENCE_LEVELS, MAX_OBSERVATIONS
    from state import STOP_REASONS
    schema = json.loads(open("report.schema.json").read())["properties"]
    assert schema["stop_reason"]["enum"] == list(STOP_REASONS)
    assert schema["observations"]["maxItems"] == MAX_OBSERVATIONS
    assert schema["observations"]["items"]["properties"]["confidence"]["enum"] == list(CONFIDENCE_LEVELS)
    assert sorted(schema["attack_surface"]["required"]) == sorted(SECTIONS)


def test_failed_rerun_removes_stale_markdown(tmp_path):
    agent_state = reporting_state()
    writer = OutputWriter(tmp_path, agent_state.run_id)
    (tmp_path / "report.md").write_text("# an old, valid-looking report")
    agent_state.observations = [dict(OBS)] * 6  # schema-invalid
    assert write_report(agent_state, writer) == "REPORT_WRITE_FAILED"
    assert not (tmp_path / "report.md").exists()


def test_model_text_cannot_add_markdown_headings():
    agent_state = reporting_state("agent_finished")
    agent_state.observations = [{**OBS, "title": "Debug on\n# Fake heading"}]
    markdown = render_markdown(build_report(agent_state))
    assert "\n# Fake heading" not in markdown and "Debug on # Fake heading" in markdown
