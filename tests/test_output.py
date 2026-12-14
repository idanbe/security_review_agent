import json

from output import OutputWriter


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_log_step_appends_jsonl(tmp_path):
    writer = OutputWriter(tmp_path / "o", "run1")
    writer.log_step("a", detail=1)
    writer.log_step("b")
    lines = read_lines(tmp_path / "o" / "trajectory.jsonl")
    assert [line["seq"] for line in lines] == [1, 2]
    assert lines[0]["detail"] == 1 and lines[0]["run_id"] == "run1" and lines[0]["action"] == "a"
    assert lines[0]["ts"].endswith("+00:00")


def test_new_writer_truncates_trajectory(tmp_path):
    OutputWriter(tmp_path, "old").log_step("a")
    OutputWriter(tmp_path, "new").log_step("b")
    assert [line["run_id"] for line in read_lines(tmp_path / "trajectory.jsonl")] == ["new"]


def test_write_atomic_leaves_no_tmp(tmp_path):
    writer = OutputWriter(tmp_path, "r")
    writer.write_atomic("report.json", "{}")
    assert (tmp_path / "report.json").read_text() == "{}"
    assert not list(tmp_path.glob("*.tmp"))
