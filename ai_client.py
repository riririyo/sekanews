# -*- coding: utf-8 -*-
"""
ai_client.py
============
OpenAI互換のチャットAPIを「プロバイダ×モデル」の順に試すAIクライアント(2026-12 v2)。

- config.py の AI_PROVIDERS を上から順に使う。APIキー(環境変数 key_env)が無いプロバイダは
  黙ってスキップするので、今のようにGroqのキーだけでも必ず動く。
- 429のRetry-Afterが無い/短い(しきい値以下)ときは「1分あたりの上限」なので、その秒数(+ゆらぎ)
  待って同じモデルで再試行する(回数に上限あり)。Retry-Afterがしきい値を超える・応答に「1日の上限」
  (tokens per day / TPD / RPD)の文言がある・404(モデル廃止)・401/403(認証)のモデルだけ、
  この実行中は「使い切り」扱いにして次のモデルへ回す。
- 送る前のペーシング: モデルごとの毎分トークン数(config の tpm)と、レスポンスヘッダー
  x-ratelimit-remaining-tokens / x-ratelimit-reset-tokens をもとに、上限を超えそうなら先に待つ。
  呼び出しは1モデルにつき1件ずつ(直列。ロックで保証)。
- 分散: 使いたい順(config の並び)のモデルが毎分の上限のために AI_SPREAD_WAIT_SEC 秒より長く待つ必要があるときは、
  今すぐ送れる別のモデルへ回す。全モデルが詰まっているときだけ、いちばん早く空くモデルを待つ。
- 実行の最初に discover_models() で GET {base_url}/models を取り、一覧に無いモデルを外す。
- JSONで返させる。response_format(json_object)が使えないプロバイダ・モデルでは、
  それ無しで呼び直し、本文からJSONを取り出す(extract_json)。形式のおかしい応答は捨てる。
- レスポンスの usage からプロバイダ別のトークン使用量を集計し、log_usage() でログに出す。
- APIキーやAuthorizationヘッダーはログに一切出さない(エラー文からもキーを伏せる)。
"""

import json
import os
import random
import re
import threading
import time

import requests

import config


class AIUnavailableError(RuntimeError):
    """使えるモデルが残っていない(キー無し・全モデル使い切り・全て失敗)ときに投げる。"""


# 429の応答本文に、これらが含まれていたら「1日(または長時間単位)の上限」とみなす。
# 注意: Groqの毎分の上限(TPM/RPM)の本文にも "Upgrade to Dev Tier ... console.groq.com/settings/billing" という
# 案内が付くので、"billing" や "quota" 単体では判定しない(2026-12-07の本番で、Retry-After=13秒の毎分の上限を
# これで「1日の上限」と誤判定して全モデルを使い切り扱いにした)。URLも判定の前に除く。
_DAILY_LIMIT_PATTERNS = re.compile(
    r"per day|tokens per day|requests per day|\bTPD\b|\bRPD\b|daily (?:limit|quota|token|request)|"
    r"exceeded your current quota|insufficient_quota",
    re.IGNORECASE,
)
_URL_PATTERN = re.compile(r"https?://\S+")
# 400の応答本文に、これらが含まれていたら「response_formatが使えない」とみなす。
_NO_RESPONSE_FORMAT_PATTERNS = re.compile(r"response_format|json_object|json mode|json_schema", re.IGNORECASE)
# 400/404の応答本文に、これらが含まれていたら「モデルが廃止/存在しない」とみなす。
_MODEL_GONE_PATTERNS = re.compile(r"decommission|no longer supported|model_not_found|does not exist", re.IGNORECASE)
_TRY_AGAIN_PATTERN = re.compile(r"try again in\s+([0-9hms.]+)", re.IGNORECASE)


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


def parse_duration(text):
    """"13" / "7.66s" / "2m59.56s" / "250ms" / "1h2m" のような待ち時間の表記を秒(float)にする。読めなければNone。"""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        pass
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", s)
    if not parts:
        return None
    mult = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
    return sum(float(v) * mult[u] for v, u in parts)


def _header(resp, name):
    """ヘッダーを大文字小文字を区別せずに取る。"""
    headers = getattr(resp, "headers", None) or {}
    want = name.lower()
    for k, v in headers.items():
        if str(k).lower() == want:
            return v
    return None


def _model_ids(data):
    """GET /models の応答から、モデル名の集合を取り出す。OpenAI互換({"data":[{"id":..}]})と、
    Gemini形式({"models":[{"name":"models/.."}]})の両方を読む。"models/" の接頭辞は外した名前も含める。"""
    ids = set()
    if not isinstance(data, dict):
        return ids
    for key, field in (("data", "id"), ("models", "name")):
        for m in data.get(key) or []:
            if isinstance(m, dict) and isinstance(m.get(field), str):
                name = m[field].strip()
                ids.add(name)
                if name.startswith("models/"):
                    ids.add(name[len("models/"):])
    return ids


class AIClient:
    """providers: config.AI_PROVIDERS と同じ形式のリスト。
    http_post / http_get / sleep / clock / jitter / environ はテスト用に差し替えられる
    (既定は requests.post / requests.get / time.sleep / time.monotonic / ランダムなゆらぎ / os.environ)。"""

    def __init__(self, providers=None, http_post=None, sleep=None, environ=None,
                 max_retries=None, give_up_sec=None, timeout=None,
                 http_get=None, clock=None, jitter=None):
        self.providers = providers if providers is not None else config.AI_PROVIDERS
        self._post = http_post or requests.post
        self._get = http_get or requests.get
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._jitter = jitter or (lambda: random.uniform(0.2, config.AI_RETRY_JITTER_MAX_SEC))
        self._environ = environ if environ is not None else os.environ
        self.max_retries = config.AI_MAX_RETRIES if max_retries is None else max_retries
        self.give_up_sec = config.AI_RETRY_GIVE_UP_THRESHOLD_SEC if give_up_sec is None else give_up_sec
        self.timeout = config.AI_REQUEST_TIMEOUT_SEC if timeout is None else timeout
        self.max_rate_waits = config.AI_RATE_LIMIT_MAX_WAITS

        self._lock = threading.Lock()
        self._exhausted = set()          # (provider名, model) この実行中は使わないモデル
        self._no_response_format = set()  # (provider名, model) response_formatを付けないモデル
        self._slot_locks = {}            # (provider名, model) -> Lock(1モデルにつき1件ずつ呼ぶため)
        self._pace_state = {}            # (provider名, model) -> ペーシング用の状態
        self.usage = {}                  # provider名 -> {"calls", "prompt", "completion", "total"}
        self.model_usage = {}            # "provider/model" -> {"requests", "r429", "prompt", "completion", "total"}
        self.spread_wait = config.AI_SPREAD_WAIT_SEC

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

    def total_tokens(self):
        """この実行でこれまでに使ったトークンの合計(全プロバイダ。レスポンスの usage から)。"""
        with self._lock:
            return sum(u["total"] for u in self.usage.values())

    def mark_exhausted(self, slot, reason):
        with self._lock:
            newly = (slot["name"], slot["model"]) not in self._exhausted
            self._exhausted.add((slot["name"], slot["model"]))
        if newly:
            print(f"  [AI] {slot['name']}/{slot['model']} はこの実行中は使いません({reason})")

    # --- モデルの存在確認 ---
    def discover_models(self):
        """キーがあるプロバイダごとに GET {base_url}/models を呼び、設定のモデルのうち一覧に無いものを
        外す(廃止・名称変更で404になるのを、最初の1リクエストで避ける)。外したモデルはログに出す。
        一覧が取れない・読めないときは、そのプロバイダの設定をそのまま使う(認証エラーだけは使えないと判断)。"""
        for p in self.providers:
            slots = [s for s in self._slots if s["name"] == p["name"]]
            if not slots:
                continue
            url = p["base_url"].rstrip("/") + "/models"
            headers = {"Authorization": f"Bearer {slots[0]['key']}"}
            try:
                resp = self._get(url, headers=headers, timeout=config.AI_MODELS_LIST_TIMEOUT_SEC)
            except Exception as e:
                print(f"  [AI] {p['name']}: モデル一覧を取得できません({type(e).__name__}: "
                      f"{_truncate(self._redact(e))})。設定のモデルをそのまま使います")
                continue
            if resp.status_code in (401, 403):
                for s in slots:
                    self.mark_exhausted(s, f"HTTP {resp.status_code} 認証エラー(モデル一覧の取得時)")
                continue
            if resp.status_code != 200:
                print(f"  [AI] {p['name']}: モデル一覧の取得に失敗(HTTP {resp.status_code})。設定のモデルをそのまま使います")
                continue
            try:
                listed = _model_ids(resp.json())
            except Exception:
                listed = set()
            if not listed:
                print(f"  [AI] {p['name']}: モデル一覧を読み取れません。設定のモデルをそのまま使います")
                continue
            missing = [s["model"] for s in slots if s["model"] not in listed]
            if missing:
                with self._lock:
                    self._slots = [s for s in self._slots
                                   if not (s["name"] == p["name"] and s["model"] in missing)]
                print(f"  [AI] {p['name']}: /models に載っていないため使いません: {', '.join(missing)}")
            kept = [s["model"] for s in slots if s["model"] in listed]
            print(f"  [AI] {p['name']}: 使うモデル: {', '.join(kept) if kept else '(なし)'}")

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
        """usageを集計し、このリクエストの実際のトークン数(分からなければNone)を返す。"""
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return None
        with self._lock:
            u = self.usage.setdefault(slot["name"], {"calls": 0, "prompt": 0, "completion": 0, "total": 0})
            u["calls"] += 1
            p = int(usage.get("prompt_tokens") or 0)
            c = int(usage.get("completion_tokens") or 0)
            total = int(usage.get("total_tokens") or (p + c))
            m = self._model_tally(slot)
            m["prompt"] += p
            m["completion"] += c
            m["total"] += total
            u["prompt"] += p
            u["completion"] += c
            u["total"] += total
        return total

    def _model_tally(self, slot):
        return self.model_usage.setdefault(f"{slot['name']}/{slot['model']}",
                                           {"requests": 0, "r429": 0, "prompt": 0, "completion": 0, "total": 0})

    def log_usage(self):
        """モデル別のリクエスト数・トークン数と、プロバイダ別の合計をログに出す(キー等は出さない)。"""
        for name, m in self.model_usage.items():
            print(f"  [AI-USAGE] モデル {name}: リクエスト{m['requests']}回(うち429が{m['r429']}回) / "
                  f"入力{m['prompt']} + 出力{m['completion']} = {m['total']}トークン")
        if not self.usage:
            print("  [AI-USAGE] トークン使用量の記録なし")
            return
        grand = 0
        for name, u in self.usage.items():
            print(f"  [AI-USAGE] {name}: {u['calls']}回 / 入力{u['prompt']} + 出力{u['completion']} = 合計{u['total']}トークン")
            grand += u["total"]
        print(f"  [AI-USAGE] 全プロバイダ合計: {grand}トークン")

    # --- ペーシング(送る前の待ち) ---
    def _slot_lock(self, key):
        with self._lock:
            return self._slot_locks.setdefault(key, threading.Lock())

    def _state(self, key):
        return self._pace_state.setdefault(
            key, {"window": [], "hdr_remaining": None, "hdr_reset_at": 0.0, "busy_until": 0.0})

    def _tpm(self, slot):
        return (slot["provider"].get("tpm") or {}).get(slot["model"])

    def _after_wait(self, st, waited):
        """waited秒待った分だけ、ペーシングの記録を進める(時計が進まないテスト用の疑似時計でも壊れないよう、
        待った時間を明示的に反映する)。"""
        horizon = self._clock() + waited - 60.0
        st["window"] = [e for e in st["window"] if e[0] > horizon]
        if st["hdr_reset_at"] <= self._clock() + waited:
            st["hdr_remaining"] = None
        if st["busy_until"] <= self._clock() + waited:
            st["busy_until"] = 0.0

    def _wait_needed(self, slot, need):
        """このモデルに need トークンのリクエストを送れるようになるまでの秒数(今すぐ送れるなら0)。"""
        st = self._state((slot["name"], slot["model"]))
        now = self._clock()
        wait = max(0.0, st["busy_until"] - now)   # 429で言われた待ち時間

        tpm = self._tpm(slot)
        if tpm:
            budget = tpm * config.AI_TPM_SAFETY
            entries = sorted((e for e in st["window"] if now - e[0] < 60.0), key=lambda e: e[0])
            used = sum(e[1] for e in entries)
            if entries and used + need > budget:
                excess = used + need - budget
                acc = 0
                target = entries[-1][0]
                for t, k in entries:
                    acc += k
                    if acc >= excess:
                        target = t
                        break
                wait = max(wait, target + 60.0 - now)
        remaining = st["hdr_remaining"]
        if remaining is not None and st["hdr_reset_at"] > now and remaining < need:
            wait = max(wait, st["hdr_reset_at"] - now)
        return wait

    def _pick(self, candidates, need, role=None):
        """使いたい順で、ほとんど待たずに送れる最初のモデル。どれも詰まっていれば、いちばん早く空くもの。
        role="write": AI_WRITER_MODEL を、AI_WRITER_MAX_WAIT_SEC 秒まで待ってでも使う。
        role="bulk": AI_WRITER_MODEL を後回しにする(書く仕事の枠を残す)。"""
        writer = config.AI_WRITER_MODEL
        if role == "write":
            for slot in candidates:
                if slot["model"] == writer and self._wait_needed(slot, need) <= config.AI_WRITER_MAX_WAIT_SEC:
                    return slot
        elif role == "bulk":
            candidates = sorted(candidates, key=lambda s: s["model"] == writer)
        waits = []
        for slot in candidates:
            wait = self._wait_needed(slot, need)
            if wait <= self.spread_wait:
                return slot
            waits.append(wait)
        return candidates[waits.index(min(waits))]

    def _pace(self, slot, need):
        """このモデルの毎分トークン数の上限を超えそうなら、超えない時点まで待つ(1回の待ちに上限あり)。"""
        st = self._state((slot["name"], slot["model"]))
        wait = self._wait_needed(slot, need)
        if wait > 0.05:
            wait = min(wait + 0.5, config.AI_MAX_PACING_WAIT_SEC)
            print(f"  [AI] {slot['name']}/{slot['model']} 毎分のトークン上限を超えないよう {wait:.0f}秒待ってから送ります")
            self._sleep(wait)
            self._after_wait(st, wait)

    def _read_rate_headers(self, slot, resp):
        st = self._state((slot["name"], slot["model"]))
        remaining = _header(resp, "x-ratelimit-remaining-tokens")
        reset = parse_duration(_header(resp, "x-ratelimit-reset-tokens"))
        try:
            remaining = float(remaining) if remaining is not None else None
        except (TypeError, ValueError):
            remaining = None
        if remaining is not None and reset is not None:
            st["hdr_remaining"] = remaining
            st["hdr_reset_at"] = self._clock() + reset

    # --- 1つのモデルに対する呼び出し ---
    def _call_slot(self, slot, messages, opts):
        """1つのprovider×modelに対して、必要なら再試行しながら呼ぶ(1モデルにつき同時に1件だけ)。
        成功したらパース済みJSONを返す。このモデルを諦める場合は例外
        (_SlotExhausted: 使い切り / _SlotFailed: 今回は失敗だが使い切りではない)を投げる。"""
        key = (slot["name"], slot["model"])
        with self._slot_lock(key):
            if key in self._exhausted:
                raise _SlotExhausted("他の呼び出しで使い切り扱いになりました")
            return self._call_slot_locked(slot, key, messages, opts)

    def _call_slot_locked(self, slot, key, messages, opts):
        temperature, validator, salvage = opts["temperature"], opts["validator"], opts["salvage"]
        est_tokens, others = opts["est_tokens"], opts["others"]
        max_tokens = opts["max_tokens"]
        if max_tokens and self._tpm(slot):   # 入力+出力の上限が毎分の枠を超えると、Groqは受け付けない
            max_tokens = max(512, min(max_tokens, self._tpm(slot) - opts["est_input"] - 200))
        url = slot["provider"]["base_url"].rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {slot['key']}", "Content-Type": "application/json"}
        last_err = "不明なエラー"
        attempt = 0       # 通信エラー・5xx・形式エラーなどの失敗回数
        rate_waits = 0    # 429で待った回数
        st = self._state(key)

        while True:
            payload = {"model": slot["model"], "messages": messages, "temperature": temperature}
            payload.update(self._model_options(slot))
            if max_tokens:
                payload["max_tokens"] = int(max_tokens)
            if key not in self._no_response_format:
                payload["response_format"] = {"type": "json_object"}

            self._pace(slot, est_tokens)
            entry = [self._clock(), est_tokens]   # 毎分の枠に数える記録(成功したら実際のトークン数に直す)
            st["window"].append(entry)
            self._model_tally(slot)["requests"] += 1
            try:
                resp = self._post(url, headers=headers, json=payload, timeout=self.timeout)
            except Exception as e:  # 通信エラー・タイムアウト(Authorizationはログに出さない)
                last_err = f"{type(e).__name__}: {_truncate(self._redact(e))}"
                if attempt >= self.max_retries:
                    break
                self._backoff(slot, attempt, last_err)
                attempt += 1
                continue

            self._read_rate_headers(slot, resp)
            status = resp.status_code
            body_text = ""
            try:
                body_text = resp.text or ""
            except Exception:
                pass

            if status == 429:
                st["window"].remove(entry)  # 受け付けられなかったので、枠には数えない
                self._model_tally(slot)["r429"] += 1
                retry_after = _header(resp, "Retry-After")
                wait = parse_duration(retry_after)
                if wait is None:  # ヘッダーが無ければ本文の "Please try again in 1.5s" を読む
                    m = _TRY_AGAIN_PATTERN.search(body_text)
                    wait = parse_duration(m.group(1)) if m else None
                shown = retry_after if retry_after else (f"{wait:g}秒(本文)" if wait is not None else "なし")
                if _DAILY_LIMIT_PATTERNS.search(_URL_PATTERN.sub("", body_text)):
                    raise _SlotExhausted(f"429 1日の上限に到達 Retry-After={shown}")
                if wait is not None and wait > self.give_up_sec:
                    raise _SlotExhausted(f"429 上限到達 Retry-After={shown}")
                last_err = f"HTTP 429 (Retry-After={shown})"
                if rate_waits >= self.max_rate_waits:
                    break
                base = wait if wait is not None else min(2 ** (rate_waits + 1), 30)
                wait = max(base, 1.0) + self._jitter()
                st["busy_until"] = self._clock() + wait
                if wait > self.spread_wait and any(self._wait_needed(o, est_tokens) <= self.spread_wait for o in others):
                    print(f"  [AI] {slot['name']}/{slot['model']} レート制限(429) -> 待たずに別のモデルへ回します")
                    raise _SlotBusy(last_err)
                rate_waits += 1
                print(f"  [WARN] {slot['name']}/{slot['model']} レート制限(429) -> {wait:.0f}秒待って同じモデルで再試行"
                      f"({rate_waits}/{self.max_rate_waits})")
                self._sleep(wait)
                self._after_wait(st, wait)
                continue
            if status in (401, 403):
                raise _SlotExhausted(f"HTTP {status} 認証エラー")
            if status == 404:
                raise _SlotExhausted("HTTP 404 (モデル廃止/名称変更の可能性)")
            if status == 400:
                if _MODEL_GONE_PATTERNS.search(body_text):
                    raise _SlotExhausted("HTTP 400 (モデル廃止の可能性)")
                partial = self._salvage_failed_generation(resp, salvage)
                if partial is not None:
                    return partial
                if key not in self._no_response_format and _NO_RESPONSE_FORMAT_PATTERNS.search(body_text):
                    self._no_response_format.add(key)
                    print(f"  [INFO] {slot['name']}/{slot['model']} は response_format 非対応のため外して再試行します")
                    continue
                raise _SlotFailed(f"HTTP 400: {_truncate(self._redact(body_text))}")
            if status >= 500:
                last_err = f"HTTP {status}"
                if attempt >= self.max_retries:
                    break
                self._backoff(slot, attempt, last_err)
                attempt += 1
                continue
            if status != 200:
                raise _SlotFailed(f"HTTP {status}: {_truncate(self._redact(body_text))}")

            try:
                data = resp.json()
                actual = self._record_usage(slot, data)
                if actual:
                    entry[1] = actual
                choice = data["choices"][0]
                content = choice["message"]["content"]
                if choice.get("finish_reason") == "length":
                    print(f"  [WARN] {slot['name']}/{slot['model']} 応答が出力の上限で打ち切られました"
                          f"(max_tokens={payload.get('max_tokens', '既定')})")
                try:
                    parsed = extract_json(content)
                    if validator is not None and not validator(parsed):
                        raise ValueError("想定外の形式です")
                except ValueError:
                    parsed = salvage(content or "") if salvage else None
                    if parsed is None:
                        raise
                return parsed
            except Exception as e:  # 壊れたJSON・想定外の形式の応答は捨てて再試行
                last_err = f"応答の形式エラー: {type(e).__name__}: {_truncate(self._redact(e))}"
                if attempt >= self.max_retries:
                    break
                print(f"  [WARN] {slot['name']}/{slot['model']} {last_err} -> 再試行")
                attempt += 1
                continue

        raise _SlotFailed(last_err)

    @staticmethod
    def _salvage_failed_generation(resp, salvage):
        """GroqのJSONモードは、出力が途中で切れると400を返し、書きかけを error.failed_generation に入れる。"""
        if salvage is None:
            return None
        try:
            return salvage(resp.json()["error"]["failed_generation"])
        except Exception:
            return None

    def _backoff(self, slot, attempt, err):
        wait = min(2 ** (attempt + 1), 30)
        print(f"  [WARN] {slot['name']}/{slot['model']} 呼び出し失敗(試行{attempt + 1}): {err} -> {wait}秒待って再試行")
        self._sleep(wait)

    # --- 公開API ---
    def chat_json(self, system_prompt, user_prompt, temperature=0.3, validator=None, est_output_tokens=None,
                  max_tokens=None, salvage=None, role=None):
        """JSONを返させるチャット呼び出し。使いたい順のモデルから、毎分の上限に余裕があるものを選んで呼び、
        最初に成功した結果(パース済み)を返す。validator(parsed)がFalseを返す応答は不正として捨てる。
        全滅したら AIUnavailableError。
        est_output_tokens: 返答のトークン数の見積もり(毎分の上限に対するペーシングに使う)。
        max_tokens: 出力の上限(gpt-ossは考える分もここに数えられる)。
        salvage(text): 壊れた・途中で切れた応答から使える部分を取り出す関数(無ければNoneを返す)。"""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        out_tokens = config.AI_DEFAULT_OUTPUT_TOKENS if est_output_tokens is None else est_output_tokens
        est_input = int((len(system_prompt) + len(user_prompt)) / config.AI_CHARS_PER_TOKEN)
        opts = {"temperature": temperature, "validator": validator, "salvage": salvage, "max_tokens": max_tokens,
                "est_input": est_input, "est_tokens": est_input + int(out_tokens)}
        errors = []
        slots = self.available_slots()
        if not slots:
            raise AIUnavailableError("使えるAIモデルがありません(キー未設定、または全モデルがこの実行中に使い切り)")
        tried, busy = set(), {}
        while True:
            candidates = [s for s in slots if (s["name"], s["model"]) not in self._exhausted
                          and (s["name"], s["model"]) not in tried]
            if not candidates:
                break
            slot = self._pick(candidates, opts["est_tokens"], role)
            key = (slot["name"], slot["model"])
            opts["others"] = [s for s in candidates if s is not slot]
            try:
                return self._call_slot(slot, messages, opts)
            except _SlotBusy as e:   # 429。空いている別のモデルを先に使う(空いたら戻ってこられる)
                busy[key] = busy.get(key, 0) + 1
                if busy[key] > self.max_rate_waits:
                    tried.add(key)
                    errors.append(f"{slot['name']}/{slot['model']}: {e}")
            except _SlotExhausted as e:
                self.mark_exhausted(slot, str(e))
                errors.append(f"{slot['name']}/{slot['model']}: {e}")
            except _SlotFailed as e:
                tried.add(key)
                errors.append(f"{slot['name']}/{slot['model']}: {e}")
        raise AIUnavailableError("全モデルで失敗: " + " | ".join(errors[-4:]))


class _SlotBusy(Exception):
    """このモデルは毎分の上限で今は詰まっている(別のモデルが空いている)。"""


class _SlotExhausted(Exception):
    """このモデルはこの実行中は使えない(1日の上限・廃止・認証エラー)。"""


class _SlotFailed(Exception):
    """今回のリクエストはこのモデルでは失敗したが、モデル自体は使い切りではない。"""
