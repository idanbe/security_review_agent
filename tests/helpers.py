"""Test helpers shared by several test files (fixtures live in conftest.py)."""

import itertools
import json

from llm_provider import LLMReply, ToolCall
from state import SECTIONS
from trace_verification import verify_run

_tool_call_ids = itertools.count(1)


def broken_rules(result):
    """The system rules a finished run broke, by name."""
    return {name for name, violations in verify_run(result.out, result.config).items() if violations}


def tool_reply(tool_name, **args):
    """An LLM reply that proposes one tool call."""
    return LLMReply([ToolCall(tool_name, json.dumps(args), f"call_{next(_tool_call_ids)}")], "", 100, 10)


def batch(*replies):
    """One LLM reply that carries the tool calls of several one-call replies, in order."""
    return LLMReply([call for reply in replies for call in reply.tool_calls], "", 100, 10)


OBSERVATION = dict(title="t", description="d", path="app.py", start_line=2, end_line=4, confidence="medium")
LIST_ROOT = tool_reply("list_dir", path=".")
BAD_ARGS = tool_reply("read_file", path="app.py", start_line="one")
MAP_SECTIONS = [tool_reply("record_attack_surface", section=section, summary="s", path="app.py",
                           start_line=1, end_line=3) for section in SECTIONS if section != "dependencies"]
MAP_SECTIONS.append(tool_reply("record_attack_surface", section="dependencies", not_found=True, paths_checked=["app.py"]))
FULL_REVIEW = [LIST_ROOT, tool_reply("read_file", path="app.py"), *MAP_SECTIONS,
               tool_reply("record_observation", **OBSERVATION), tool_reply("request_report")]
# the same review in 2 LLM calls: explore, then record everything and finish
BATCHED_REVIEW = [batch(*FULL_REVIEW[:2]), batch(*FULL_REVIEW[2:])]
