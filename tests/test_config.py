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


def test_model_and_prices_come_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", "vendor/paid-model")
    monkeypatch.setenv("OPENROUTER_PRICE_INPUT_PER_1K", "0.0003")
    monkeypatch.setenv("OPENROUTER_PRICE_OUTPUT_PER_1K", "0.0025")
    config = build_run_config(str(tmp_path), str(tmp_path / "out"), 1.0)
    assert config.model == "vendor/paid-model"
    assert config.price_per_1k_tokens == {"input": 0.0003, "output": 0.0025}


def test_free_default_model_when_env_unset(tmp_path, monkeypatch):
    for name in ("OPENROUTER_MODEL", "OPENROUTER_PRICE_INPUT_PER_1K", "OPENROUTER_PRICE_OUTPUT_PER_1K"):
        monkeypatch.delenv(name, raising=False)
    config = build_run_config(str(tmp_path), str(tmp_path / "out"), 1.0)
    assert config.model.endswith(":free") and config.price_per_1k_tokens == {"input": 0.0, "output": 0.0}


def test_paid_model_without_price_cannot_start(tmp_path, monkeypatch):
    """A zero price on a paid model would make the budget limit meaningless."""
    (tmp_path / "ws").mkdir()
    monkeypatch.setenv("OPENROUTER_MODEL", "vendor/paid-model")
    monkeypatch.delenv("OPENROUTER_PRICE_INPUT_PER_1K", raising=False)
    monkeypatch.delenv("OPENROUTER_PRICE_OUTPUT_PER_1K", raising=False)
    config = build_run_config(str(tmp_path / "ws"), str(tmp_path / "out"), 1.0)
    assert check_start(config) == ["price_missing_for_paid_model"]


def test_unreadable_price_cannot_start(tmp_path, monkeypatch):
    (tmp_path / "ws").mkdir()
    monkeypatch.setenv("OPENROUTER_PRICE_INPUT_PER_1K", "cheap")
    config = build_run_config(str(tmp_path / "ws"), str(tmp_path / "out"), 1.0)
    assert "price_not_a_number" in check_start(config)


def test_empty_env_values_mean_defaults(tmp_path, monkeypatch):
    """An .env copied from .env.example has `NAME=` lines with empty values."""
    (tmp_path / "ws").mkdir()
    for name in ("OPENROUTER_MODEL", "OPENROUTER_PRICE_INPUT_PER_1K", "OPENROUTER_PRICE_OUTPUT_PER_1K"):
        monkeypatch.setenv(name, "")
    config = build_run_config(str(tmp_path / "ws"), str(tmp_path / "out"), 1.0)
    assert check_start(config) == [] and config.model.endswith(":free")
