import json

import pytest

from output import OutputWriter
from report import build_report, render_markdown, validate_report, write_report
from state import AgentState

OBS = dict(title="Hardcoded key", description="d", path="app.py", start_line=2, end_line=5,
           confidence="high", read_id="tool-1")


def reporting_state(stop_reason="budget"):
    s = AgentState.new()
    s.status = "reporting"
    s.stop_reason = stop_reason
    return s


def test_partial_report_is_schema_valid():
    r = build_report(reporting_state())
    assert validate_report(r) == []
    assert r["attack_surface"]["dependencies"] == [] and r["stop_reason"] == "budget"


def test_full_report_is_schema_valid():
    s = reporting_state("agent_finished")
    s.observations = [dict(OBS)]
    s.attack_surface["project"] = [{"summary": "Flask", "path": "app.py", "start_line": 1,
                                    "end_line": 3, "read_id": "tool-1"}]
    s.attack_surface["dependencies"] = {"not_found": True, "paths_checked": [".", "requirements.txt"]}
    s.add_error("llm", 429, "rate limited")
    assert validate_report(build_report(s)) == []


def test_schema_rejects_six_observations_and_bad_confidence():
    s = reporting_state()
    s.observations = [dict(OBS)] * 6
    assert validate_report(build_report(s))
    s.observations = [{**OBS, "confidence": "certain"}]
    assert validate_report(build_report(s))


def test_markdown_shows_grounding():
    s = reporting_state("agent_finished")
    s.observations = [dict(OBS)]
    s.attack_surface["dependencies"] = {"not_found": True, "paths_checked": ["requirements.txt"]}
    md = render_markdown(build_report(s))
    assert "`app.py:2-5`" in md and "read tool-1" in md and "[high]" in md
    assert "Not found. Checked: requirements.txt" in md
    assert "Not covered before the run stopped." in md


def test_markdown_without_observations():
    md = render_markdown(build_report(reporting_state("agent_finished")))
    assert "No observations recorded." in md


def test_valid_report_writes_both_files(tmp_path):
    s = reporting_state()
    assert write_report(s, OutputWriter(tmp_path, s.run_id)) == "REPORT_WRITTEN"
    assert s.report_status == "written"
    assert json.loads((tmp_path / "report.json").read_text())["run_id"] == s.run_id
    assert (tmp_path / "report.md").exists()


def test_invalid_report_writes_no_markdown(tmp_path):
    s = reporting_state()
    s.observations = [{"title": "x"}]
    assert write_report(s, OutputWriter(tmp_path, s.run_id)) == "REPORT_WRITE_FAILED"
    assert s.report_status == "failed"
    assert "report_failure" in json.loads((tmp_path / "report.json").read_text())
    assert not (tmp_path / "report.md").exists()


def test_unwritable_out_dir_prints_json(tmp_path, capsys, monkeypatch):
    s = reporting_state()
    w = OutputWriter(tmp_path, s.run_id)

    def fail(*a):
        raise OSError("read-only fs")
    monkeypatch.setattr(w, "write_atomic", fail)
    assert write_report(s, w) == "REPORT_WRITE_FAILED"
    assert json.loads(capsys.readouterr().out)["run_id"] == s.run_id


def test_write_report_requires_reporting_status(tmp_path):
    s = AgentState.new()
    s.status = "running"
    with pytest.raises(RuntimeError):
        write_report(s, OutputWriter(tmp_path, s.run_id))
