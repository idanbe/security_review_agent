import io
import json
import urllib.error
import urllib.request

import pytest

from llm_provider import LLMError, LLMReply, OpenRouterProvider, ScriptedProvider


class FakeUrlopen:
    def __init__(self):
        self.body = {"choices": [{"message": {"content": "hi"}}]}
        self.raise_http = None
        self.raise_exc = None
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        if self.raise_exc:
            raise self.raise_exc
        if self.raise_http:
            raise urllib.error.HTTPError(req.full_url, self.raise_http, "err", {}, io.BytesIO(b"{}"))
        return io.BytesIO(json.dumps(self.body).encode())


@pytest.fixture
def fake_urlopen(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    fake = FakeUrlopen()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


def test_tool_call_parsed(fake_urlopen):
    fake_urlopen.body = {"choices": [{"message": {"content": "", "tool_calls": [
        {"id": "c1", "function": {"name": "list_dir", "arguments": "{\"path\": \".\"}"}},
        {"id": "c2", "function": {"name": "read_file", "arguments": "{}"}}]}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 7}}
    reply_received = OpenRouterProvider("m:free", 100, 5).complete([{"role": "user", "content": "x"}], [])
    assert (reply_received.tool_name, reply_received.args_raw, reply_received.tool_call_id, reply_received.input_tokens, reply_received.output_tokens) == \
        ("list_dir", '{"path": "."}', "c1", 100, 7)
    assert reply_received.extra_tool_calls == 1
    sent = json.loads(fake_urlopen.requests[0].data)
    assert sent["model"] == "m:free" and sent["max_tokens"] == 100 and sent["tool_choice"] == "auto"


def test_reply_without_tool_call(fake_urlopen):
    reply_received = OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert reply_received.tool_name is None and reply_received.content == "hi" and reply_received.input_tokens == 0


@pytest.mark.parametrize("code,temporary", [(429, True), (500, True), (503, True),
                                            (400, False), (401, False), (404, False)])
def test_http_errors_classified(fake_urlopen, code, temporary):
    fake_urlopen.raise_http = code
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.status == code and raised.value.temporary is temporary


def test_error_in_200_body(fake_urlopen):
    fake_urlopen.body = {"error": {"code": 429, "message": "rate limited upstream"}}
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.status == 429 and raised.value.temporary


def test_timeout_is_temporary(fake_urlopen):
    fake_urlopen.raise_exc = TimeoutError()
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.status is None and raised.value.temporary


def test_network_error_is_temporary(fake_urlopen):
    fake_urlopen.raise_exc = urllib.error.URLError("no route")
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.temporary


def test_missing_key_is_permanent(monkeypatch, fake_urlopen):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.status == 401 and not raised.value.temporary and fake_urlopen.requests == []


def test_api_key_not_in_error(fake_urlopen, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    fake_urlopen.raise_http = 401
    provider = OpenRouterProvider("m:free", 100, 5)
    with pytest.raises(LLMError) as raised:
        provider.complete([], [])
    assert "sk-secret" not in str(raised.value) and "sk-secret" not in repr(provider)


def test_scripted_provider():
    reply = LLMReply("list_dir", "{}", "c1", "", 1, 1, 0)
    provider = ScriptedProvider([LLMError(429, "x"), reply])
    with pytest.raises(LLMError):
        provider.complete([{"role": "user", "content": "a"}], [])
    assert provider.complete([], []) is reply
    with pytest.raises(LLMError) as raised:
        provider.complete([], [])
    assert raised.value.status == 400
    assert len(provider.calls) == 3


# --- final review fixes ---------------------------------------------------------

import http.client  # noqa: E402


@pytest.mark.parametrize("exc", [http.client.RemoteDisconnected("closed"), ConnectionResetError(),
                                 http.client.IncompleteRead(b"")])
def test_connection_drop_is_temporary(fake_urlopen, exc):
    fake_urlopen.raise_exc = exc
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.status is None and raised.value.temporary


@pytest.mark.parametrize("body", [{"error": "boom"}, {"error": {"message": None}}, {"error": None}])
def test_odd_error_bodies_become_llm_errors(fake_urlopen, body):
    fake_urlopen.body = body
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.temporary


def test_408_is_temporary(fake_urlopen):
    fake_urlopen.raise_http = 408
    with pytest.raises(LLMError) as raised:
        OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert raised.value.temporary


def test_arguments_as_object_are_normalized(fake_urlopen):
    fake_urlopen.body = {"choices": [{"message": {"tool_calls": [
        {"id": "c1", "function": {"name": "list_dir", "arguments": {"path": "."}}}]}}]}
    reply_received = OpenRouterProvider("m:free", 100, 5).complete([], [])
    assert json.loads(reply_received.args_raw) == {"path": "."}
