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
    assert [(call.name, call.args_raw, call.id) for call in reply.tool_calls] == [
        ("list_dir", '{"path": "."}', "c1"), ("read_file", "{}", "c2")]  # every call is kept, in order
    assert (reply.input_tokens, reply.output_tokens) == (100, 7)
    assert reply.model == "vendor/picked:free"  # a router may pick another model than we asked for
    assert reply.truncated is False
    sent = json.loads(requests[0].data)
    assert (sent["model"], sent["max_tokens"], sent["parallel_tool_calls"]) == ("m:free", 100, True)


def test_errors_are_temporary_or_permanent_and_never_show_the_key(monkeypatch):
    def http(code):
        return urllib.error.HTTPError("url", code, "err", {}, None)
    for answer, temporary in [(http(429), True), (http(408), True), (http(500), True), (TimeoutError(), True),
                              (ConnectionResetError(), True), ({"error": {"code": 429, "message": "busy"}}, True),
                              ({"error": "boom"}, True), (http(400), False), (http(401), False)]:
        error, _ = complete(monkeypatch, answer)
        assert isinstance(error, LLMError) and error.temporary is temporary, answer
        assert "sk-secret" not in str(error)


def test_a_reply_cut_off_at_max_tokens_is_marked(monkeypatch):
    reply, _ = complete(monkeypatch, {"choices": [{"finish_reason": "length", "message": {"tool_calls": [
        {"id": "c1", "function": {"name": "record_attack_surface", "arguments": "{}"}}]}}]})
    assert reply.truncated is True
    # a provider that says "stop" but used every allowed token was cut off too (the limit here is 100)
    reply, _ = complete(monkeypatch, {"usage": {"completion_tokens": 100, "completion_tokens_details": {
        "reasoning_tokens": 90}}, "choices": [{"finish_reason": "stop", "message": {}}]})
    assert (reply.truncated, reply.finish_reason, reply.reasoning_tokens) == (True, "stop", 90)


def test_batch_tools_ask_for_a_list_of_entries():
    from tool_registry import openai_tools
    schemas = {tool["function"]["name"]: tool["function"]["parameters"] for tool in openai_tools()}
    entries = schemas["record_observation"]["properties"]["entries"]
    assert entries["type"] == "array" and "confidence" in entries["items"]["required"]
    assert "entries" not in schemas["read_file"]["properties"]


def test_missing_key_sends_nothing(monkeypatch):
    error, requests = complete(monkeypatch, {}, key="")
    assert error.status == 401 and requests == []
