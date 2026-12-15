"""The only code that talks to the model: parsing, error classes and the API key."""

import io
import json
import urllib.error
import urllib.request

from llm_provider import LLMError, OpenRouterProvider


def complete(monkeypatch, answer, key="sk-secret"):
    """One call against a fake network: `answer` is a response body, or an exception to raise."""
    requests = []

    def fake_urlopen(request, timeout=None):
        requests.append(request)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    try:
        return OpenRouterProvider("m:free", 100, 5).complete([{"role": "user", "content": "x"}], []), requests
    except LLMError as error:
        return error, requests


def test_reply_is_parsed(monkeypatch):
    reply, requests = complete(monkeypatch, {
        "model": "vendor/picked:free", "usage": {"prompt_tokens": 100, "completion_tokens": 7},
        "choices": [{"message": {"content": None, "tool_calls": [
            {"id": "c1", "function": {"name": "list_dir", "arguments": '{"path": "."}'}},
            {"id": "c2", "function": {"name": "read_file", "arguments": "{}"}}]}}]})
    assert (reply.tool_name, reply.args_raw, reply.tool_call_id) == ("list_dir", '{"path": "."}', "c1")
    assert (reply.input_tokens, reply.output_tokens, reply.extra_tool_calls) == (100, 7, 1)
    assert reply.model == "vendor/picked:free"  # a router may pick another model than we asked for
    sent = json.loads(requests[0].data)
    assert (sent["model"], sent["max_tokens"]) == ("m:free", 100)


def test_errors_are_temporary_or_permanent_and_never_show_the_key(monkeypatch):
    def http(code):
        return urllib.error.HTTPError("url", code, "err", {}, None)
    for answer, temporary in [(http(429), True), (http(408), True), (http(500), True), (TimeoutError(), True),
                              (ConnectionResetError(), True), ({"error": {"code": 429, "message": "busy"}}, True),
                              ({"error": "boom"}, True), (http(400), False), (http(401), False)]:
        error, _ = complete(monkeypatch, answer)
        assert isinstance(error, LLMError) and error.temporary is temporary, answer
        assert "sk-secret" not in str(error)


def test_missing_key_sends_nothing(monkeypatch):
    error, requests = complete(monkeypatch, {}, key="")
    assert error.status == 401 and requests == []
