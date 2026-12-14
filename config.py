"""
Run configuration: the model, the limits and the paths for one run.

RunConfig is read-only and built once at start from the CLI and these constants.

Run: uv run config.py
"""

import math
import os
from dataclasses import dataclass
from pathlib import Path

MODEL = "z-ai/glm-5.3:free"
PRICE_PER_1K_TOKENS = {"input": 0.0, "output": 0.0}  # free model; the budget gate still runs

MAX_ITERATIONS = 40
MAX_LLM_RETRIES = 4
MAX_LLM_INVALID_OUTPUTS = 3
MAX_TOKENS_PER_CALL = 2048
LLM_TIMEOUT_S = 90
MAX_OBSERVATIONS = 5     # precision over recall: the report holds at most 5 findings
CONFIDENCE_LEVELS = ("high", "medium", "low")  # every finding must carry one of these
MAX_LINES_PER_READ = 400  # keeps one big file (lockfile, minified JS) from filling the model's context
SYSTEM_PROMPT_VERSION = "v1"  # prompts/system_prompt_v1.md


@dataclass(frozen=True)
class RunConfig:
    workspace: Path
    out_path: Path
    budget_usd: float
    max_iterations: int
    max_llm_retries: int
    max_llm_invalid_outputs: int
    max_tokens_per_call: int
    model: str
    price_per_1k_tokens: dict[str, float]


def build_run_config(workspace: str, out_path: str, budget_usd: float) -> RunConfig:
    return RunConfig(
        workspace=Path(workspace).resolve(),
        out_path=Path(out_path).resolve(),
        budget_usd=budget_usd,
        max_iterations=MAX_ITERATIONS,
        max_llm_retries=MAX_LLM_RETRIES,
        max_llm_invalid_outputs=MAX_LLM_INVALID_OUTPUTS,
        max_tokens_per_call=MAX_TOKENS_PER_CALL,
        model=MODEL,
        price_per_1k_tokens=dict(PRICE_PER_1K_TOKENS),
    )


def check_start(config: RunConfig) -> list[str]:
    """Can the run start? Returns the reasons it can't; an empty list means yes."""
    errors = []
    if not config.workspace.is_dir():
        errors.append("workspace_not_a_directory")
    elif not os.access(config.workspace, os.R_OK | os.X_OK):
        errors.append("workspace_not_readable")
    if not math.isfinite(config.budget_usd):
        errors.append("budget_not_finite")
    elif config.budget_usd < 0:
        errors.append("budget_negative")
    if config.out_path.is_relative_to(config.workspace):
        errors.append("out_inside_workspace")  # the workspace is never written to
    limits = (config.max_iterations, config.max_llm_retries,
              config.max_llm_invalid_outputs, config.max_tokens_per_call)
    if any(limit <= 0 for limit in limits):
        errors.append("limits_not_positive")
    if any(price < 0 for price in config.price_per_1k_tokens.values()):
        errors.append("price_negative")
    return errors


if __name__ == "__main__":
    demo_config = build_run_config(".", "../out", 1.0)
    print(demo_config)
    print("check_start:", check_start(demo_config))
