# -*- coding: utf-8 -*-
"""ai_client.py: プロバイダの順次フォールバック・キー無しのスキップ・429/404/401の扱い・JSON取り出し・usageログ。"""
import json

import pytest

import ai_client
import pipeline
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
    kw.setdefault("jitter", lambda: 0.0)
    client = AIClient(providers=PROVIDERS, http_post=FakePost(script), sleep=sleeps.append, environ=env,
                      max_retries=2, give_up_sec=90, **kw)
    return client, sleeps


class Clock:
    """sleepすると進む疑似時計(ペーシングのテスト用)。"""

    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def make_paced(script, env, tpm=1000, models=("groq-big",), **kw):
    clock = Clock()
    providers = [dict(PROVIDERS[0], models=list(models), tpm={m: tpm for m in models})] + PROVIDERS[1:]
    client = AIClient(providers=providers, http_post=FakePost(script), sleep=clock.sleep, clock=clock, environ=env,
                      max_retries=2, give_up_sec=90, jitter=lambda: 0.0, **kw)
    return client, clock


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


# ---------------------------------------------------------------------------
# 429の扱い(2026-12-07の本番で、Retry-After=13秒の毎分の上限を「使い切り」と誤判定した件)
# ---------------------------------------------------------------------------
GROQ_TPM_BODY = (
    '{"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b` in organization `org_x` service tier '
    '`on_demand` on tokens per minute (TPM): Limit 8000, Used 6500, Requested 3000. Please try again in 13s. '
    'Need more tokens? Upgrade to Dev Tier today at https://console.groq.com/settings/billing","type":"tokens",'
    '"code":"rate_limit_exceeded"}}'
)


def test_groq_per_minute_429_with_billing_link_waits_and_retries_same_model():
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "13"}, text=GROQ_TPM_BODY), FakeResp(200, OK)]}
    client, clock = make_paced(script, {"T_GROQ_KEY": SECRET}, tpm=None)
    sleeps = clock.sleeps
    assert client.chat_json("s", "u")
    assert [c["model"] for c in client._post.calls] == ["groq-big", "groq-big"]
    assert sleeps == [13.0] and not client._exhausted


def test_429_without_retry_after_header_reads_try_again_in_from_body():
    body = GROQ_TPM_BODY.replace("13s", "7m12.5s").replace("Please try again in 7m12.5s", "Please try again in 2.5s")
    script = {"groq.example": [FakeResp(429, text=body), FakeResp(200, OK)]}
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert sleeps == [2.5] and not client._exhausted


def test_429_wait_gets_jitter():
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "7"}, text="slow"), FakeResp(200, OK)]}
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET}, )
    client._jitter = lambda: 0.4
    client.chat_json("s", "u")
    assert sleeps == [7.4]


def test_429_retries_are_bounded_then_next_model_without_exhausting():
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "2"}, text="slow")]}  # ずっと429
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET, "T_GEMINI_KEY": "k2"})
    script["gemini.example"] = [FakeResp(200, OK)]
    assert client.chat_json("s", "u")
    models = [c["model"] for c in client._post.calls]
    assert models.count("groq-big") == client.max_rate_waits + 1          # 待った回数に上限がある
    assert models[-1] == "gem-1"                                         # 諦めて次へ
    assert len(sleeps) >= client.max_rate_waits
    assert not client._exhausted                                          # 短い429では使い切り扱いにしない


def test_daily_limit_body_exhausts_even_with_billing_link_present():
    body = GROQ_TPM_BODY.replace("tokens per minute (TPM)", "tokens per day (TPD)")
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "13"}, text=body), FakeResp(200, OK)]}
    client, sleeps = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert ("groq", "groq-big") in client._exhausted and sleeps == []
    assert [c["model"] for c in client._post.calls] == ["groq-big", "groq-small"]


def test_retry_after_just_over_threshold_exhausts_and_just_under_waits():
    for ra, exhausted in (("91", True), ("90", False)):
        script = {"groq.example": [FakeResp(429, headers={"Retry-After": ra}, text="slow"), FakeResp(200, OK)]}
        client, _ = make(script, {"T_GROQ_KEY": SECRET})
        client.chat_json("s", "u")
        assert (("groq", "groq-big") in client._exhausted) is exhausted


def test_model_decommissioned_400_exhausts_model():
    script = {"groq.example": [FakeResp(400, text='{"error":{"code":"model_decommissioned","message":"model has been decommissioned"}}'),
                               FakeResp(200, OK)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    assert ("groq", "groq-big") in client._exhausted


@pytest.mark.parametrize("text,expected", [("13", 13.0), ("7.66s", 7.66), ("2m59.56s", 179.56), ("250ms", 0.25),
                                           ("1h2m", 3720.0), ("", None), ("abc", None), (None, None)])
def test_parse_duration(text, expected):
    got = ai_client.parse_duration(text)
    assert got == pytest.approx(expected) if expected is not None else got is None


# ---------------------------------------------------------------------------
# 送る前のペーシング(毎分トークン数)・直列実行
# ---------------------------------------------------------------------------
USAGE600 = {"prompt_tokens": 400, "completion_tokens": 200, "total_tokens": 600}


def test_pacing_waits_before_a_request_that_would_exceed_tpm():
    script = {"groq.example": [FakeResp(200, OK, usage=USAGE600)]}
    client, clock = make_paced(script, {"T_GROQ_KEY": SECRET}, tpm=1000)   # 上限1000 * 0.85 = 850
    client.chat_json("s", "u", est_output_tokens=500)                      # 1回目: すぐ送る(600トークン使用)
    assert clock.sleeps == []
    client.chat_json("s", "u", est_output_tokens=500)                      # 2回目: 600+500>850 なので1分の窓が空くまで待つ
    assert len(clock.sleeps) == 1 and 55 <= clock.sleeps[0] <= 65
    client.chat_json("s", "u", est_output_tokens=100)                      # 3回目: 窓に600だけなので待たずに送れる
    assert len(clock.sleeps) == 1
    assert len(client._post.calls) == 3 and not client._exhausted


def test_pacing_uses_ratelimit_headers():
    hdr = {"x-ratelimit-remaining-tokens": "100", "x-ratelimit-reset-tokens": "20s"}
    script = {"groq.example": [FakeResp(200, OK, headers=hdr)]}
    client, clock = make_paced(script, {"T_GROQ_KEY": SECRET}, tpm=None)   # tpm不明でもヘッダーだけで調整する
    client.chat_json("s", "u", est_output_tokens=500)
    assert clock.sleeps == []
    client.chat_json("s", "u", est_output_tokens=500)                      # 残り100 < 必要500 → リセットの20秒を待つ
    assert len(clock.sleeps) == 1 and 20 <= clock.sleeps[0] <= 21


def test_requests_to_one_model_are_serial_even_with_threads():
    import threading
    import time as real_time
    state = {"now": 0, "max": 0}
    lock = threading.Lock()

    def post(url, headers=None, json=None, timeout=None):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        real_time.sleep(0.01)
        with lock:
            state["now"] -= 1
        return FakeResp(200, OK)

    client = AIClient(providers=PROVIDERS, http_post=post, sleep=lambda s: None, environ={"T_GROQ_KEY": SECRET},
                      max_retries=1, jitter=lambda: 0.0)
    threads = [threading.Thread(target=client.chat_json, args=("s", "u")) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert state["max"] == 1


def test_total_tokens_counts_usage():
    script = {"groq.example": [FakeResp(200, OK, usage=USAGE600)]}
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    client.chat_json("s", "u")
    client.chat_json("s", "u")
    assert client.total_tokens() == 1200


# ---------------------------------------------------------------------------
# 起動時のモデル確認(GET /models)
# ---------------------------------------------------------------------------
class ListResp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


def make_listed(responses, env):
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append(url)
        r = responses[url.split("/")[2]]
        if isinstance(r, Exception):
            raise r
        return r
    client = AIClient(providers=PROVIDERS, http_post=FakePost({"groq.example": [FakeResp(200, OK)]}), http_get=get,
                      sleep=lambda s: None, environ=env, jitter=lambda: 0.0)
    return client, calls


def test_discover_models_drops_models_not_listed(capsys):
    client, calls = make_listed({"groq.example": ListResp(200, {"data": [{"id": "groq-big"}, {"id": "other"}]}),
                                 "gemini.example": ListResp(200, {"models": [{"name": "models/gem-1"}]})},
                                {"T_GROQ_KEY": SECRET, "T_GEMINI_KEY": "k2"})
    client.discover_models()
    assert [(s["name"], s["model"]) for s in client.available_slots()] == [("groq", "groq-big"), ("gemini", "gem-1")]
    assert calls == ["https://groq.example/v1/models", "https://gemini.example/v1/models"]
    out = capsys.readouterr().out
    assert "groq-small" in out and "載っていない" in out and SECRET not in out


def test_discover_models_keeps_config_when_listing_fails():
    client, _ = make_listed({"groq.example": RuntimeError("boom"), "gemini.example": ListResp(500)},
                            {"T_GROQ_KEY": SECRET, "T_GEMINI_KEY": "k2"})
    client.discover_models()
    assert len(client.available_slots()) == 3
    client2, _ = make_listed({"groq.example": ListResp(200, {"weird": 1})}, {"T_GROQ_KEY": SECRET})
    client2.discover_models()
    assert len(client2.available_slots()) == 2


def test_discover_models_auth_error_exhausts_provider_and_all_missing_leaves_none():
    client, _ = make_listed({"groq.example": ListResp(401)}, {"T_GROQ_KEY": SECRET})
    client.discover_models()
    assert client.available_slots() == []
    client2, _ = make_listed({"groq.example": ListResp(200, {"data": [{"id": "something-else"}]})}, {"T_GROQ_KEY": SECRET})
    client2.discover_models()
    assert not client2.has_providers()


def test_default_groq_models_do_not_include_retired_llama_and_all_have_tpm():
    import config
    groq = next(p for p in config.AI_PROVIDERS if p["name"] == "groq")
    assert "llama-3.1-8b-instant" not in groq["models"]
    assert groq["models"][:2] == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    # 予備の候補(qwen・minimax)は上限が分からないので tpm なし(応答ヘッダーで調整する)
    assert set(groq["models"][:4]) <= set(groq["tpm"])
    assert {"qwen/qwen3.8-27b", "minimaxai/minimax-m2.7"} <= set(groq["models"])


# ---------------------------------------------------------------------------
# モデルの分散(毎分の上限で詰まったら、空いている別のモデルへ)
# ---------------------------------------------------------------------------
def test_saturated_model_spreads_to_the_next_one_and_sleeps_only_when_all_are_full(capsys):
    script = {"groq.example": [FakeResp(200, OK, usage=USAGE600)]}
    client, clock = make_paced(script, {"T_GROQ_KEY": SECRET}, tpm=1000, models=("groq-big", "groq-small"))
    for _ in range(2):
        client.chat_json("s", "u", est_output_tokens=500)
    assert [c["model"] for c in client._post.calls] == ["groq-big", "groq-small"] and clock.sleeps == []
    client.chat_json("s", "u", est_output_tokens=500)            # 両方いっぱい → 先に空くbigを待つ
    assert client._post.calls[-1]["model"] == "groq-big"
    assert len(clock.sleeps) == 1 and 55 <= clock.sleeps[0] <= 65
    client.log_usage()
    out = capsys.readouterr().out
    assert "groq/groq-big: リクエスト2回" in out and "groq/groq-small: リクエスト1回" in out


def test_long_429_goes_to_another_model_and_comes_back_later():
    script = {"groq.example": [FakeResp(429, headers={"Retry-After": "40"}, text="slow"), FakeResp(200, OK)]}
    client, clock = make_paced(script, {"T_GROQ_KEY": SECRET}, tpm=None, models=("groq-big", "groq-small"))
    client.chat_json("s", "u")
    assert [c["model"] for c in client._post.calls] == ["groq-big", "groq-small"]
    assert clock.sleeps == [] and not client._exhausted
    client.chat_json("s", "u")                                   # まだ40秒たっていないのでsmall
    clock.t += 41
    client.chat_json("s", "u")
    assert [c["model"] for c in client._post.calls][2:] == ["groq-small", "groq-big"]


def test_max_tokens_is_sent_and_kept_within_the_minute_budget():
    script = {"groq.example": [FakeResp(200, OK)]}
    client, _ = make_paced(script, {"T_GROQ_KEY": SECRET}, tpm=3000)
    client.chat_json("s", "u", max_tokens=1000)
    client.chat_json("s", "u", max_tokens=9000)
    assert [c["payload"]["max_tokens"] for c in client._post.calls] == [1000, 2800]


def test_cut_off_json_is_salvaged_from_content_and_from_failed_generation():
    cut = '{"results":[{"index":0},{"index":1},{"index":2,"ca'
    failed = json.dumps({"error": {"code": "json_validate_failed", "failed_generation": cut}})
    script = {"groq.example": [FakeResp(200, cut), FakeResp(400, text=failed)]}

    class Failed(FakeResp):
        def json(self):
            return json.loads(self.text)
    script["groq.example"][1] = Failed(400, text=failed)
    client, _ = make(script, {"T_GROQ_KEY": SECRET})
    for _ in range(2):
        got = client.chat_json("s", "u", validator=lambda p: isinstance(p, dict) and "results" in p,
                               salvage=pipeline._salvage_results)
        assert [r["index"] for r in got["results"]] == [0, 1]
    assert len(client._post.calls) == 2
