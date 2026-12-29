"""
Run configuration: the model, the limits and the paths for one run.

RunConfig is read-only and built once at start from the CLI, the environment and these constants.
Entry points call load_env_file() first, so the .env file next to the code fills the environment.

Environment:
  OPENROUTER_MODEL                 model id, default DEFAULT_MODEL (a free model)
  OPENROUTER_PRICE_INPUT_PER_1K    USD per 1,000 input tokens, default 0
  OPENROUTER_PRICE_OUTPUT_PER_1K   USD per 1,000 output tokens, default 0

Run: uv run config.py
"""

import math
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).parent / ".env"  # found from any working directory

DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
# "openrouter/free" is a router that picks a free model for each call
FREE_MODEL_SUFFIXES = (":free", "openrouter/free")

MAX_ITERATIONS = 80  # LLM calls; each may carry up to MAX_TOOL_CALLS_PER_REPLY tool calls
MAX_TOOL_CALLS_PER_REPLY = 12  # calls past this get an error back, so a reply stays bounded
MAX_LLM_RETRIES = 4
MAX_LLM_INVALID_OUTPUTS = 3
MAX_TOKENS_PER_CALL = 8192
LLM_TIMEOUT_S = 90
MAX_OBSERVATIONS = 5     # precision over recall: the report holds at most 5 findings
# every finding must carry one of these
CONFIDENCE_LEVELS = ("high", "medium", "low")
MAX_LINES_PER_READ = 400
SYSTEM_PROMPT_VERSION = "v3"  # prompts/system_prompt_v3.md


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


def load_env_file() -> None:
    """Load .env into the environment; its values win over the shell's.

    Only entry points call this, so importing a module (as the tests do) never reads secrets.
    """
    load_dotenv(ENV_FILE, override=True)


def price_from_env(name: str) -> float:
    """A price from the environment; NaN when it isn't a number, so check_start refuses the run."""
    try:
        return float(os.environ.get(name) or "0")  # unset or empty = 0
    except ValueError:
        return math.nan


def build_run_config(workspace: str, out_path: str, budget_usd: float) -> RunConfig:
    return RunConfig(
        workspace=Path(workspace).resolve(),
        out_path=Path(out_path).resolve(),
        budget_usd=budget_usd,
        max_iterations=MAX_ITERATIONS,
        max_llm_retries=MAX_LLM_RETRIES,
        max_llm_invalid_outputs=MAX_LLM_INVALID_OUTPUTS,
        max_tokens_per_call=MAX_TOKENS_PER_CALL,
        model=os.environ.get("OPENROUTER_MODEL") or DEFAULT_MODEL,
        price_per_1k_tokens={"input": price_from_env("OPENROUTER_PRICE_INPUT_PER_1K"),
                             "output": price_from_env("OPENROUTER_PRICE_OUTPUT_PER_1K")},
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
        # the workspace is never written to
        errors.append("out_inside_workspace")
    limits = (config.max_iterations, config.max_llm_retries,
              config.max_llm_invalid_outputs, config.max_tokens_per_call)
    if any(limit <= 0 for limit in limits):
        errors.append("limits_not_positive")
    prices = config.price_per_1k_tokens.values()
    if not all(math.isfinite(price) for price in prices):
        errors.append("price_not_a_number")
    elif any(price < 0 for price in prices):
        errors.append("price_negative")
    elif not config.model.endswith(FREE_MODEL_SUFFIXES) and not any(prices):
        # a zero price would make the budget meaningless
        errors.append("price_missing_for_paid_model")
    return errors


if __name__ == "__main__":
    demo_config = build_run_config(".", "../out", 1.0)
    print(demo_config)
    print("check_start:", check_start(demo_config))
