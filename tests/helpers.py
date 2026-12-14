"""Test helpers shared by several test files (fixtures live in conftest.py)."""

import itertools
import json

from llm_provider import LLMReply

_tool_call_ids = itertools.count(1)


def tool_reply(tool_name, **args):
    """An LLM reply that proposes one tool call."""
    return LLMReply(tool_name, json.dumps(args), f"call_{next(_tool_call_ids)}", "", 100, 10)
