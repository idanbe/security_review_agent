"""Test helpers shared by several test files (fixtures live in conftest.py)."""

import itertools
import json

from llm_provider import LLMReply
from state import SECTIONS

_tool_call_ids = itertools.count(1)


def tool_reply(tool_name, **args):
    """An LLM reply that proposes one tool call."""
    return LLMReply(tool_name, json.dumps(args), f"call_{next(_tool_call_ids)}", "", 100, 10)


OBSERVATION = dict(title="t", description="d", path="app.py", start_line=2, end_line=4, confidence="medium")
LIST_ROOT = tool_reply("list_dir", path=".")
BAD_ARGS = tool_reply("read_file", path="app.py", start_line="one")
MAP_SECTIONS = [tool_reply("record_attack_surface", section=section, summary="s", path="app.py",
                           start_line=1, end_line=3) for section in SECTIONS if section != "dependencies"]
MAP_SECTIONS.append(tool_reply("record_attack_surface", section="dependencies", not_found=True, paths_checked=["app.py"]))
FULL_REVIEW = [LIST_ROOT, tool_reply("read_file", path="app.py"), *MAP_SECTIONS,
               tool_reply("record_observation", **OBSERVATION), tool_reply("request_report")]
