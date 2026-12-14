from config import build_run_config, check_start


def test_check_start_ok(tmp_path):
    (tmp_path / "ws").mkdir()
    assert check_start(build_run_config(str(tmp_path / "ws"), str(tmp_path / "out"), 1.0)) == []


def test_out_inside_workspace_refused(tmp_path):
    assert check_start(build_run_config(str(tmp_path), str(tmp_path), 1.0)) == ["out_inside_workspace"]
    assert check_start(build_run_config(str(tmp_path), str(tmp_path / "out"), 1.0)) == ["out_inside_workspace"]


def test_non_finite_budget_refused(tmp_path):
    for bad in (float("nan"), float("inf")):
        assert check_start(build_run_config(str(tmp_path), "out", bad)) == ["budget_not_finite"]


def test_check_start_errors(tmp_path):
    assert check_start(build_run_config(str(tmp_path / "nope"), "out", 1.0)) == ["workspace_not_a_directory"]
    assert check_start(build_run_config(str(tmp_path), "out", -0.01)) == ["budget_negative"]


def test_build_run_config_fills_defaults(tmp_path):
    cfg = build_run_config(str(tmp_path), "out", 2.0)
    assert cfg.workspace == tmp_path.resolve()
    assert cfg.budget_usd == 2.0 and cfg.max_iterations > 0
    assert cfg.model.endswith(":free")
