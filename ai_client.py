# -*- coding: utf-8 -*-
"""
ai_client.py
============
OpenAI互換のチャットAPIを「プロバイダ×モデル」の順に試すAIクライアント(2026-12 v2)。

- config.py の AI_PROVIDERS を上から順に使う。APIキー(環境変数 key_env)が無いプロバイダは
  黙ってスキップするので、今のようにGroqのキーだけでも必ず動く。
- 429で待ち時間が長い / 1日の上限エラー / 404(モデル廃止) / 401・403(認証) のモデルは、
  この実行中は「使い切り」扱いにして次のモデルへ回す。短い429は待って再試行する。
- JSONで返させる。response_format(json_object)が使えないプロバイダ・モデルでは、
  それ無しで呼び直し、本文からJSONを取り出す(extract_json)。形式のおかしい応答は捨てる。
- レスポンスの usage からプロバイダ別のトークン使用量を集計し、log_usage() でログに出す。
- APIキーやAuthorizationヘッダーはログに一切出さない(エラー文からもキーを伏せる)。
"""

import json
import os
import re
import threading
import time

import requests

import config


class AIUnavailableError(RuntimeError):
    """使えるモデルが残っていない(キー無し・全モデル使い切り・全て失敗)ときに投げる。"""


# 429の応答本文に、これらが含まれていたら「1日(または長時間単位)の上限」とみなす。
_DAILY_LIMIT_PATTERNS = re.compile(
    r"per day|daily|tokens per day|requests per day|\bTPD\b|\bRPD\b|quota|exceeded your current|billing",
    re.IGNORECASE,
)
# 400の応答本文に、これらが含まれていたら「response_formatが使えない」とみなす。
_NO_RESPONSE_FORMAT_PATTERNS = re.compile(r"response_format|json_object|json mode|json_schema", re.IGNORECASE)


# ---------------------------------------------------------------------------
# JSON取り出し(response_formatが使えない/思考テキストが混じる応答向け)
# ---------------------------------------------------------------------------
def extract_json(text):
    """AIの応答テキストからJSON(オブジェクトまたは配列)を取り出して返す。
    コードブロック記号(```json)・前置き/後書き・<think>...</think> が付いていても拾う。
    取り出せなければ ValueError。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("応答が空です")
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    # コードブロックの囲みを外す
    fence = re.search(r"```(?:json|JSON)?\s*(.*?)```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for m in re.finditer(r"[\{\[]", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned[m.start():])
        except ValueError:
            continue
        if isinstance(obj, (dict, list)):
            return obj
    raise ValueError("応答からJSONを取り出せませんでした")


def _truncate(s, n=200):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n] + "…"


class AIClient:
    """providers: config.AI_PROVIDERS と同じ形式のリスト。
    http_post / sleep / environ はテスト用に差し替えられる(既定は requests.post / time.sleep / os.environ)。"""

    def __init__(self, providers=None, http_post=None, sleep=None, environ=None,
                 max_retries=None, give_up_sec=None, timeout=None):
        self.providers = providers if providers is not None else config.AI_PROVIDERS
        self._post = http_post or requests.post
        self._sleep = sleep or time.sleep
        self._environ = environ if environ is not None else os.environ
        self.max_retries = config.AI_MAX_RETRIES if max_retries is None else max_retries
        self.give_up_sec = config.AI_RETRY_GIVE_UP_THRESHOLD_SEC if give_up_sec is None else give_up_sec
        self.timeout = config.AI_REQUEST_TIMEOUT_SEC if timeout is None else timeout

        self._lock = threading.Lock()
        self._exhausted = set()          # (provider名, model) この実行中は使わないモデル
        self._no_response_format = set()  # (provider名, model) response_formatを付けないモデル
        self.usage = {}                  # provider名 -> {"calls", "prompt", "completion", "total"}

        # キーがあるプロバイダだけを「スロット(順序付きのprovider×model)」にする
        self._slots = []
        for p in self.providers:
            key = (self._environ.get(p.get("key_env", ""), "") or "").strip()
            if not key:
                continue
            for model in p.get("models", []):
                self._slots.append({"provider": p, "name": p["name"], "model": model, "key": key})

    # --- 状態 ---
    def has_providers(self):
        return bool(self._slots)

    def provider_names(self):
        seen = []
        for s in self._slots:
            if s["name"] not in seen:
                seen.append(s["name"])
        return seen

    def available_slots(self):
        with self._lock:
            return [s for s in self._slots if (s["name"], s["model"]) not in self._exhausted]

    def mark_exhausted(self, slot, reason):
        with self._lock:
            newly = (slot["name"], slot["model"]) not in self._exhausted
            self._exhausted.add((slot["name"], slot["model"]))
        if newly:
            print(f"  [AI] {slot['name']}/{slot['model']} はこの実行中は使いません({reason})")

    # --- 内部ヘルパー ---
    def _redact(self, text):
        """エラー文などにAPIキーが紛れ込んでいても伏せる。"""
        out = str(text)
        for s in self._slots:
            if s["key"] and s["key"] in out:
                out = out.replace(s["key"], "***")
        return out

    def _model_options(self, slot):
        opts = slot["provider"].get("model_options") or {}
        extra = {}
        for prefix, params in opts.items():
            if slot["model"].startswith(prefix):
                extra.update(params)
        return extra

    def _record_usage(self, slot, data):
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return
        with self._lock:
            u = self.usage.setdefault(slot["name"], {"calls": 0, "prompt": 0, "completion": 0, "total": 0})
            u["calls"] += 1
            p = int(usage.get("prompt_tokens") or 0)
            c = int(usage.get("completion_tokens") or 0)
            u["prompt"] += p
            u["completion"] += c
            u["total"] += int(usage.get("total_tokens") or (p + c))

    def log_usage(self):
        """プロバイダ別のトークン使用量をログに出す(キー等は出さない)。"""
        if not self.usage:
            print("  [AI-USAGE] トークン使用量の記録なし")
            return
        grand = 0
        for name, u in self.usage.items():
            print(f"  [AI-USAGE] {name}: {u['calls']}回 / 入力{u['prompt']} + 出力{u['completion']} = 合計{u['total']}トークン")
            grand += u["total"]
        print(f"  [AI-USAGE] 全プロバイダ合計: {grand}トークン")

    # --- 1つのモデルに対する呼び出し ---
    def _call_slot(self, slot, messages, temperature, validator):
        """1つのprovider×modelに対して、必要なら再試行しながら呼ぶ。
        成功したらパース済みJSONを返す。このモデルを諦める場合は例外
        (_SlotExhausted: 使い切り / _SlotFailed: 今回は失敗だが使い切りではない)を投げる。"""
        key = (slot["name"], slot["model"])
        url = slot["provider"]["base_url"].rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {slot['key']}", "Content-Type": "application/json"}
        last_err = "不明なエラー"

        for attempt in range(self.max_retries + 1):
            payload = {"model": slot["model"], "messages": messages, "temperature": temperature}
            payload.update(self._model_options(slot))
            if key not in self._no_response_format:
                payload["response_format"] = {"type": "json_object"}

            try:
                resp = self._post(url, headers=headers, json=payload, timeout=self.timeout)
            except Exception as e:  # 通信エラー・タイムアウト(Authorizationはログに出さない)
                last_err = f"{type(e).__name__}: {_truncate(self._redact(e))}"
                self._backoff(slot, attempt, last_err)
                continue

            status = resp.status_code
            body_text = ""
            try:
                body_text = resp.text or ""
            except Exception:
                pass

            if status == 429:
                retry_after = (resp.headers or {}).get("Retry-After", "")
                try:
                    wait = float(retry_after)
                except (TypeError, ValueError):
                    wait = None
                if (wait is not None and wait > self.give_up_sec) or _DAILY_LIMIT_PATTERNS.search(body_text):
                    raise _SlotExhausted(f"429 上限到達 Retry-After={retry_after or 'なし'}")
                wait = min(max(wait if wait is not None else 2 ** (attempt + 1), 1.0), 60.0)
                last_err = f"HTTP 429 (Retry-After={retry_after or 'なし'})"
                if attempt < self.max_retries:
                    print(f"  [WARN] {slot['name']}/{slot['model']} レート制限(429) -> {wait:.0f}秒待って再試行")
                    self._sleep(wait)
                continue
            if status in (401, 403):
                raise _SlotExhausted(f"HTTP {status} 認証エラー")
            if status == 404:
                raise _SlotExhausted("HTTP 404 (モデル廃止/名称変更の可能性)")
            if status == 400:
                if key not in self._no_response_format and _NO_RESPONSE_FORMAT_PATTERNS.search(body_text):
                    self._no_response_format.add(key)
                    print(f"  [INFO] {slot['name']}/{slot['model']} は response_format 非対応のため外して再試行します")
                    continue
                raise _SlotFailed(f"HTTP 400: {_truncate(self._redact(body_text))}")
            if status >= 500:
                last_err = f"HTTP {status}"
                self._backoff(slot, attempt, last_err)
                continue
            if status != 200:
                raise _SlotFailed(f"HTTP {status}: {_truncate(self._redact(body_text))}")

            try:
                data = resp.json()
                self._record_usage(slot, data)
                content = data["choices"][0]["message"]["content"]
                parsed = extract_json(content)
                if validator is not None and not validator(parsed):
                    raise ValueError("想定外の形式です")
                return parsed
            except Exception as e:  # 壊れたJSON・想定外の形式の応答は捨てて再試行
                last_err = f"応答の形式エラー: {type(e).__name__}: {_truncate(self._redact(e))}"
                if attempt < self.max_retries:
                    print(f"  [WARN] {slot['name']}/{slot['model']} {last_err} -> 再試行")
                continue

        raise _SlotFailed(last_err)

    def _backoff(self, slot, attempt, err):
        if attempt < self.max_retries:
            wait = min(2 ** (attempt + 1), 30)
            print(f"  [WARN] {slot['name']}/{slot['model']} 呼び出し失敗(試行{attempt + 1}): {err} -> {wait}秒待って再試行")
            self._sleep(wait)

    # --- 公開API ---
    def chat_json(self, system_prompt, user_prompt, temperature=0.3, validator=None):
        """JSONを返させるチャット呼び出し。使えるモデルを順に試し、最初に成功した結果(パース済み)を返す。
        validator(parsed)がFalseを返す応答は不正として捨てる。全滅したら AIUnavailableError。"""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        errors = []
        slots = self.available_slots()
        if not slots:
            raise AIUnavailableError("使えるAIモデルがありません(キー未設定、または全モデルがこの実行中に使い切り)")
        for slot in slots:
            # 並列実行中に他のスレッドがこのモデルを使い切り扱いにしていたら飛ばす
            if (slot["name"], slot["model"]) in self._exhausted:
                continue
            try:
                return self._call_slot(slot, messages, temperature, validator)
            except _SlotExhausted as e:
                self.mark_exhausted(slot, str(e))
                errors.append(f"{slot['name']}/{slot['model']}: {e}")
            except _SlotFailed as e:
                errors.append(f"{slot['name']}/{slot['model']}: {e}")
        raise AIUnavailableError("全モデルで失敗: " + " | ".join(errors[-4:]))


class _SlotExhausted(Exception):
    """このモデルはこの実行中は使えない(1日の上限・廃止・認証エラー)。"""


class _SlotFailed(Exception):
    """今回のリクエストはこのモデルでは失敗したが、モデル自体は使い切りではない。"""
