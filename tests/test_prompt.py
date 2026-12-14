import hashlib

import pytest

from config import SYSTEM_PROMPT_VERSION
from prompt import load_system_prompt


def test_load_current_prompt_version():
    prompt = load_system_prompt()
    assert prompt.version == SYSTEM_PROMPT_VERSION == "v1"
    assert "static security reviewer" in prompt.text
    assert prompt.sha256 == hashlib.sha256(prompt.text.encode("utf-8")).hexdigest()


def test_unknown_prompt_version_is_refused():
    with pytest.raises(ValueError, match="unknown system prompt version"):
        load_system_prompt("v999")
