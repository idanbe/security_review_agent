"""
LLM Provider adapter - the only code that talks to the model

The loop knows exactly one method:

    complete(messages, tools) -> LLMReply

To plug in another provider (Ollama, Anthropic, a local server), write a class with that
method that returns an LLMReply and raises LLMError(status) on failure. The loop does not change.

The API key lives only here: read from OPENROUTER_API_KEY, never logged, never in State.

Run: uv run llm_provider.py
"""

import http.client
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

from config import DEFAULT_MODEL, LLM_TIMEOUT_S, MAX_TOKENS_PER_CALL

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


@dataclass
class ToolCall:
    name: str | None
    args_raw: str | None
    id: str | None


@dataclass
class LLMReply:
    tool_calls: list[ToolCall]  # in the order the model sent them; the loop runs them in this order
    content: str
    input_tokens: int
    output_tokens: int
    model: str | None = None  # the model that answered; a router may pick another than we asked for
    truncated: bool = False  # the reply hit max_tokens and was cut off: its last tool call is incomplete
    finish_reason: str | None = None
    reasoning_tokens: int = 0  # part of output_tokens the model spent thinking, if the provider says


class LLMError(Exception):
    """status None = timeout or network error."""

    def __init__(self, status: int | None, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message

    @property
    def temporary(self) -> bool:
        """429, 408, 5xx or a network error = temporary (worth a retry); anything else, such as
        400, 401 or 404, = permanent (a retry would fail the same way)."""
        return self.status is None or self.status in (408, 429) or self.status >= 500


class LLMProvider(Protocol):
    def complete(self, messages: list[dict], tools: list[dict]) -> LLMReply: ...


class OpenRouterProvider:
    def __init__(self, model: str = DEFAULT_MODEL, max_tokens: int = MAX_TOKENS_PER_CALL,
                 timeout_s: int = LLM_TIMEOUT_S):
        self.model = model
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self._api_key = os.environ.get("OPENROUTER_API_KEY", "")

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        if not self._api_key:
            raise LLMError(401, "OPENROUTER_API_KEY not set")
        body = {"model": self.model, "messages": messages, "tools": tools,
                "tool_choice": "auto", "parallel_tool_calls": True, "max_tokens": self.max_tokens}
        request = urllib.request.Request(
            OPENROUTER_URL, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {self._api_key}",
                     "Content-Type": "application/json",
                     "X-Title": "security-review-agent"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                data = json.loads(response.read())
        except urllib.error.HTTPError as http_error:
            raise LLMError(http_error.code, f"HTTP {http_error.code}") from None
        except (OSError, http.client.HTTPException) as network_error:  # URLError, timeout, reset, TLS, short read
            raise LLMError(None, f"network or timeout: {type(network_error).__name__}") from None
        except json.JSONDecodeError:
            raise LLMError(502, "response is not JSON") from None
        reply = _parse(data)
        # Some providers end a cut-off reply with a finish_reason other than "length"
        reply.truncated = reply.truncated or reply.output_tokens >= self.max_tokens
        return reply


def _parse(data: dict[str, Any]) -> LLMReply:
    if "error" in data:
        error = data["error"] if isinstance(data["error"], dict) else {"message": data["error"]}
        code = error.get("code") if isinstance(error.get("code"), int) else 502
        raise LLMError(code, str(error.get("message") or "provider error")[:200])
    try:
        choice = data["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError):
        raise LLMError(502, "response has no choices") from None
    usage = data.get("usage") or {}
    return LLMReply(
        tool_calls=[_parse_tool_call(call) for call in message.get("tool_calls") or []],
        content=message.get("content") or "",
        input_tokens=usage.get("prompt_tokens") or 0,
        output_tokens=usage.get("completion_tokens") or 0,
        model=data.get("model"),
        truncated=choice.get("finish_reason") == "length",
        finish_reason=choice.get("finish_reason"),
        reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0,
    )


def _parse_tool_call(call: Any) -> ToolCall:
    call = call if isinstance(call, dict) else {}
    function = call.get("function") or {}
    arguments = function.get("arguments")
    if arguments is not None and not isinstance(arguments, str):
        arguments = json.dumps(arguments)  # some providers send an object, not a string
    return ToolCall(name=function.get("name"), args_raw=arguments, id=call.get("id"))


class ScriptedProvider:
    """Replays a fixed list of replies. For tests, and as the smallest provider example."""

    def __init__(self, replies: list[LLMReply | LLMError]):
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        self.calls.append(json.loads(json.dumps(messages)))
        if not self.replies:
            raise LLMError(400, "script exhausted")
        reply = self.replies.pop(0)
        if isinstance(reply, LLMError):
            raise reply
        return reply


if __name__ == "__main__":
    from config import build_run_config, load_env_file
    from tool_registry import openai_tools

    load_env_file()
    provider = OpenRouterProvider(build_run_config(".", "../out", 0.0).model)
    try:
        print(provider.complete([{"role": "user", "content": "List the root directory."}], openai_tools()))
    except LLMError as error:
        print("LLMError:", error, "temporary:", error.temporary)
