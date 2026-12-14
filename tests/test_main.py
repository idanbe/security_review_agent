import json

from helpers import tool_reply
from llm_provider import ScriptedProvider
from main import main
from state import SECTIONS


def cli_args(ws, out, budget="1"):
    return ["--workspace", str(ws), "--out", str(out), "--budget", budget]


def test_missing_workspace_writes_fatal_report(tmp_path):
    code = main(cli_args(tmp_path / "nope", tmp_path / "o"), provider=ScriptedProvider([]))
    report = json.loads((tmp_path / "o/report.json").read_text())
    assert code == 2 and report["stop_reason"] == "fatal_error"
    assert report["errors"][0] == {"source": "validator", "code": "workspace_not_a_directory",
                              "reason": "workspace_not_a_directory"}


def test_full_run_through_cli(ws, tmp_path, capsys):
    script = [tool_reply("read_file", path="app.py"),
              *[tool_reply("record_attack_surface", section=section, not_found=True, paths_checked=["app.py"])
                for section in SECTIONS],
              tool_reply("request_report")]
    code = main(cli_args(ws, tmp_path / "o"), provider=ScriptedProvider(script))
    assert code == 0
    printed = capsys.readouterr().out
    assert "stop_reason=agent_finished" in printed
    assert "trace_check: grounded=True within_limits=True no_escape=True" in printed
    assert (tmp_path / "o/report.md").exists() and (tmp_path / "o/trajectory.jsonl").exists()


def test_unexpected_exception_writes_fatal_report(ws, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("feedback_loop.pre_tool_guardrail", lambda *args, **kwargs: 1 / 0)
    main(cli_args(ws, tmp_path / "o"), provider=ScriptedProvider([tool_reply("list_dir", path=".")]))
    report = json.loads((tmp_path / "o/report.json").read_text())
    assert report["stop_reason"] == "fatal_error" and report["errors"][-1]["code"] == "ZeroDivisionError"
    assert "Traceback" not in capsys.readouterr().err


def test_keyboard_interrupt_writes_report(ws, tmp_path, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr("feedback_loop.pre_tool_guardrail", interrupt)
    main(cli_args(ws, tmp_path / "o"), provider=ScriptedProvider([tool_reply("list_dir", path=".")]))
    report = json.loads((tmp_path / "o/report.json").read_text())
    assert report["stop_reason"] == "fatal_error" and report["errors"][-1]["code"] == "KeyboardInterrupt"


def test_report_write_failure_exits_1(ws, tmp_path, monkeypatch):
    def disk_full(*args):
        raise OSError("disk full")
    monkeypatch.setattr("output.OutputWriter.write_atomic", disk_full)
    assert main(cli_args(ws, tmp_path / "o"), provider=ScriptedProvider([])) == 1


def test_trace_check_failure_is_not_a_traceback(ws, tmp_path, monkeypatch, capsys):
    def broken(*args):
        raise ValueError("partial jsonl line")
    monkeypatch.setattr("main.verify_run", broken)
    script = [tool_reply("read_file", path="app.py"),
              *[tool_reply("record_attack_surface", section=section, not_found=True, paths_checked=["app.py"])
                for section in SECTIONS],
              tool_reply("request_report")]
    assert main(cli_args(ws, tmp_path / "o"), provider=ScriptedProvider(script)) == 0
    assert "trace_check: failed" in capsys.readouterr().out


def test_out_inside_workspace_writes_nothing(ws, tmp_path, capsys):
    before = sorted(path.name for path in ws.rglob("*"))
    code = main(cli_args(ws, ws / "out"), provider=ScriptedProvider([]))
    assert code == 1
    assert sorted(path.name for path in ws.rglob("*")) == before
    assert json.loads(capsys.readouterr().out)["errors"][0]["code"] == "out_inside_workspace"


def test_failed_run_has_non_zero_exit_code(ws, tmp_path):
    from llm_provider import LLMError
    assert main(cli_args(tmp_path / "nope", tmp_path / "o"), provider=ScriptedProvider([])) == 2
    assert main(cli_args(ws, tmp_path / "o2"), provider=ScriptedProvider([LLMError(401, "bad key")])) == 2


def test_cli_loads_env_file_next_to_the_code(tmp_path, monkeypatch):
    import os

    import main as main_module
    env_file = tmp_path / ".env"
    env_file.write_text("OPENROUTER_MODEL=vendor/from-env-file\n")
    monkeypatch.setattr("config.ENV_FILE", env_file)
    monkeypatch.setattr(main_module, "main", lambda: 0 if os.environ.get("OPENROUTER_MODEL") == "vendor/from-env-file" else 99)
    assert main_module.run_cli() == 0


def test_every_stop_reason_has_an_exit_code():
    from main import TERMINAL_EXIT_CODES
    from state import STOP_REASONS
    assert set(TERMINAL_EXIT_CODES) == set(STOP_REASONS)
    assert {TERMINAL_EXIT_CODES[reason] for reason in ("agent_finished", "observation_cap")} == {0}
    assert all(TERMINAL_EXIT_CODES[reason] == 2 for reason in STOP_REASONS
               if reason not in ("agent_finished", "observation_cap"))
