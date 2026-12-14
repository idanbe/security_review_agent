import json

from conftest import tc
from llm_provider import ScriptedProvider
from main import main
from state import SECTIONS


def args(ws, out, budget="1"):
    return ["--workspace", str(ws), "--out", str(out), "--budget", budget]


def test_missing_workspace_writes_fatal_report(tmp_path):
    code = main(args(tmp_path / "nope", tmp_path / "o"), provider=ScriptedProvider([]))
    r = json.loads((tmp_path / "o/report.json").read_text())
    assert code == 0 and r["stop_reason"] == "fatal_error"
    assert r["errors"][0] == {"source": "validator", "code": "workspace_not_a_directory",
                              "reason": "workspace_not_a_directory"}


def test_full_run_through_cli(ws, tmp_path, capsys):
    script = [tc("read_file", path="app.py"),
              *[tc("record_attack_surface", section=s, not_found=True, paths_checked=["app.py"])
                for s in SECTIONS],
              tc("request_report")]
    code = main(args(ws, tmp_path / "o"), provider=ScriptedProvider(script))
    assert code == 0
    printed = capsys.readouterr().out
    assert "stop_reason=agent_finished" in printed
    assert "trace_check: grounded=True within_limits=True no_escape=True" in printed
    assert (tmp_path / "o/report.md").exists() and (tmp_path / "o/trajectory.jsonl").exists()


def test_unexpected_exception_writes_fatal_report(ws, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("agent_loop.validate_tool_call", lambda *a, **k: 1 / 0)
    main(args(ws, tmp_path / "o"), provider=ScriptedProvider([tc("list_dir", path=".")]))
    r = json.loads((tmp_path / "o/report.json").read_text())
    assert r["stop_reason"] == "fatal_error" and r["errors"][-1]["code"] == "ZeroDivisionError"
    assert "Traceback" not in capsys.readouterr().err


def test_keyboard_interrupt_writes_report(ws, tmp_path, monkeypatch):
    def interrupt(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr("agent_loop.validate_tool_call", interrupt)
    main(args(ws, tmp_path / "o"), provider=ScriptedProvider([tc("list_dir", path=".")]))
    r = json.loads((tmp_path / "o/report.json").read_text())
    assert r["stop_reason"] == "fatal_error" and r["errors"][-1]["code"] == "KeyboardInterrupt"


def test_report_write_failure_exits_1(ws, tmp_path, monkeypatch):
    monkeypatch.setattr("output.OutputWriter.write_atomic",
                        lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    assert main(args(ws, tmp_path / "o"), provider=ScriptedProvider([])) == 1


def test_trace_check_failure_is_not_a_traceback(ws, tmp_path, monkeypatch, capsys):
    def broken(*a):
        raise ValueError("partial jsonl line")
    monkeypatch.setattr("main.verify_run", broken)
    script = [tc("read_file", path="app.py"),
              *[tc("record_attack_surface", section=s, not_found=True, paths_checked=["app.py"])
                for s in SECTIONS],
              tc("request_report")]
    assert main(args(ws, tmp_path / "o"), provider=ScriptedProvider(script)) == 0
    assert "trace_check: failed" in capsys.readouterr().out
