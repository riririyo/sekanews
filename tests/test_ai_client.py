# -*- coding: utf-8 -*-
"""ai_client.py: プロバイダの順次フォールバック・キー無しのスキップ・429/404/401の扱い・JSON取り出し・usageログ。"""
import json

import pytest

import ai_client
from ai_client import AIClient, AIUnavailableError, extract_json

PROVIDERS = [
    {"name": "groq", "base_url": "https://groq.example/v1", "key_env": "T_GROQ_KEY",
     "models": ["groq-big", "groq-small"], "model_options": {"groq-big": {"reasoning_effort": "low"}}},
    {"name": "gemini", "base_url": "https://gemini.example/v1", "key_env": "T_GEMINI_KEY", "models": ["gem-1"]},
    {"name": "openrouter", "base_url": "https://or.example/v1", "key_env": "T_OR_KEY", "models": ["or-1"]},
]
SECRET = "sk-super-secret-value-123"


class FakeResp:
    def __init__(self, status=200, content=None, headers=None, text=None, usage=None):
        self.status_code = status
        self.headers = headers or {}
        self._content = content
        self.text = text if text is not None else (content or "")
        self._usage = usage

    def json(self):
        body = {"choices": [{"message": {"content": self._content}}]}
        if self._usage:
            body["usage"] = self._usage
        return body


class FakePost:
    """URL(のホスト)ごとに返す応答を順番に決める。呼び出し履歴を残す。"""

    def __init__(self, script):
        self.script = script  # {"groq.example": [resp, resp...], ...} 足りなければ最後の応答を繰り返す
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None):
        host = url.split("/")[2]
        self.calls.append({"host": host, "model": json["model"], "payload": json})
        queue = self.script[host]
        resp = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(resp, Exception):
            raise resp
        return resp


def make(script, env, **kw):
    sleeps = []
    client = AIClient(providers=PROVIDERS, http_post=FakePost(script), sleep=sleeps.append, environ=env,
                      max_retries=2, give_up_sec=90, **kw)
    return client, sleeps


OK = json.dumps({"results": [{"index": 0}]})


def test_providers_without_key_are_skipped_silently():
    client, _ = make({"groq.example": [FakeResp(200, OK)]}, {"T_GROQ_KEY": SECRET})
    assert client.has_providers()
    assert client.provider_names() == ["groq"]
    assert client.chat_json("s", "u") == {"results": [{"index": 0}]}
    assert {c["host"] for c in client._post.calls} == {"groq.example"}


def test_no_keys_means_unavailable():
    client, _ = make({}, {})
    assert not client.has_providers()
    with pytest.raises(AIUnavailableError):
        client.chat_json("s", "u")


def test_long_retry_after_429_exhausts_model_and_falls_through():
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "816"}, text="rate limited"),
                               FakeResp(200, OK)]}
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET})
    assert client.chat_json("s", "u")
    assert [c["model"] for c in client._post.calls] == ["groq-big", "groq-small"]
    assert ("groq", "groq-big") in client._exhausted
    assert sleeps == []  # 長いRetry-Afterは待たずに次へ
    # 次の呼び出しでは使い切りのモデルを最初から飛ばす
    client._post.calls.clear()
    client.chat_json("s", "u")
    assert [c["model"] for c in client._post.calls] == ["groq-small"]


def test_daily_limit_message_exhausts_model_even_with_short_retry_after():
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "5"},
                                        text='{"error":{"message":"Rate limit reached ... tokens per day (TPD)"}}'),
                               FakeResp(200, OK)]}
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert ("groq", "groq-big") in client._exhausted and sleeps == []


def test_short_429_waits_and_retries_same_model():
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "7"}, text="slow down"), FakeResp(200, OK)]}
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert [c["model"] for c in client._post.calls] == ["groq-big", "groq-big"]
    assert sleeps == [7.0]
    assert not client._exhausted


@pytest.mark.parametrize("status", [404, 401, 403])
def test_404_and_auth_errors_exhaust_and_move_to_next_provider(status):
    script = {"groq.example": [FakeResp(status, text="nope")], "gemini.example": [FakeResp(200, OK)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET, "T_GEMINI_KEY": "k2"})
    assert client.chat_json("s", "u")
    models = [c["model"] for c in client._post.calls]
    assert models == ["groq-big", "groq-small", "gem-1"]  # groqの両モデルが使い切りになってgeminiへ
    assert ("groq", "groq-big") in client._exhausted and ("groq", "groq-small") in client._exhausted


def test_all_exhausted_raises():
    script = {"groq.example": [FakeResp(404)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    with pytest.raises(AIUnavailableError):
        client.chat_json("s", "u")
    with pytest.raises(AIUnavailableError):  # 2回目は呼び出しすら行わない
        client.chat_json("s", "u")


def test_response_format_unsupported_is_dropped_and_json_extracted_from_text():
    wrapped = "Sure! Here you go:\n```json\n" + OK + "\n```\nHope that helps."
    script = {"groq.example": [FakeResp(400, text='{"error":{"message":"response_format json_object is not supported"}}'),
                               FakeResp(200, wrapped)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    assert client.chat_json("s", "u") == {"results": [{"index": 0}]}
    first, second = client._post.calls
    assert "response_format" in first["payload"] and "response_format" not in second["payload"]
    assert first["model"] == second["model"] == "groq-big"


def test_malformed_or_invalid_shape_is_discarded_then_next_model():
    script = {"groq.example": [FakeResp(200, "not json at all"), FakeResp(200, '{"wrong": 1}'),
                               FakeResp(200, "still garbage"), FakeResp(200, OK)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    got = client.chat_json("s", "u", validator=lambda p: isinstance(p, dict) and "results" in p)
    assert got == {"results": [{"index": 0}]}
    # groq-big(1+2回リトライ=3回)が全部不正 → groq-smallで成功
    assert [c["model"] for c in client._post.calls] == ["groq-big"] * 3 + ["groq-small"]
    assert not client._exhausted  # 形式エラーでは使い切り扱いにしない


def test_model_options_are_applied_by_prefix():
    script = {"groq.example": [FakeResp(200, OK)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert client._post.calls[0]["payload"].get("reasoning_effort") == "low"


def test_server_error_retries_with_backoff():
    script = {"groq.example": [FakeResp(503, text="busy"), FakeResp(200, OK)]}
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert sleeps == [2]


def test_usage_is_logged_per_provider_and_secrets_never_printed(capsys):
    script = {"groq.example": [FakeResp(500, text=f"boom {SECRET}"),
                               FakeResp(200, OK, usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}),
                               FakeResp(200, OK, usage={"prompt_tokens": 50, "completion_tokens": 10})]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    client.chat_json("s", "u")
    client.log_usage()
    out = capsys.readouterr().out
    assert client.usage["groq"] == {"calls": 2, "prompt": 150, "completion": 30, "total": 180}
    assert "groq" in out and "180" in out
    assert SECRET not in out and "Bearer" not in out and "Authorization" not in out


def test_transport_error_message_with_key_is_redacted(capsys):
    script = {"groq.example": [RuntimeError(f"connection failed for key {SECRET}"), FakeResp(200, OK)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert SECRET not in capsys.readouterr().out


@pytest.mark.parametrize("text,expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": 1}\n```', {"a": 1}),
    ('前置き {"a": [1, 2]} 後書き', {"a": [1, 2]}),
    ('<think>考え中 {"x": 0}</think>{"a": 1}', {"a": 1}),
    ('[{"i": 1}]', [{"i": 1}]),
])
def test_extract_json(text, expected):
    assert extract_json(text) == expected


@pytest.mark.parametrize("bad", ["", "   ", "no json here", "{broken", None])
def test_extract_json_rejects(bad):
    with pytest.raises(ValueError):
        extract_json(bad)
