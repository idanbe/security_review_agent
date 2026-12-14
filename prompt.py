"""
System prompt loader

Each prompt version lives in its own file: prompts/system_prompt_<version>.md.
To change the prompt, add a new file (v2, v3, ...) and bump config.SYSTEM_PROMPT_VERSION.
The version and a SHA-256 of the text are logged with every LLM call, so an eval can tell
exactly which prompt produced a run, and an edit without a version bump is still visible.

Run: uv run prompt.py
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from config import SYSTEM_PROMPT_VERSION

PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class SystemPrompt:
    version: str
    text: str
    sha256: str


def load_system_prompt(version: str = SYSTEM_PROMPT_VERSION) -> SystemPrompt:
    prompt_file = PROMPTS_DIR / f"system_prompt_{version}.md"
    if not prompt_file.is_file():
        raise ValueError(f"unknown system prompt version: {version}")
    text = prompt_file.read_text(encoding="utf-8").strip()
    return SystemPrompt(version=version, text=text,
                        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


if __name__ == "__main__":
    prompt = load_system_prompt()
    print(f"version={prompt.version} sha256={prompt.sha256[:12]} chars={len(prompt.text)}")
