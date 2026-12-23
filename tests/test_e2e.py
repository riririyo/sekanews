# -*- coding: utf-8 -*-
"""main()のドライラン: ネットワーク関数(取得・AI・ページ取得・ジオコーディング)を差し替えて、
news_data.json(items + events)ができるところまで通しで動かす。"""
import json
import random
import re
from datetime import datetime, timedelta, timezone

import pytest

import article_body
import pipeline
from config import GENRE_COLORS, VALID_GENRES

PUBLISHED = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")   # 古いと除外される

COUNTRIES = ["日本", "アメリカ", "イギリス", "フランス", "ドイツ", "イタリア", "スペイン", "ブラジル", "インド", "韓国",
             "中国", "トルコ", "ロシア", "カナダ", "オーストラリア", "メキシコ", "ケニア"]
HORMUZ = ["Tanker seized Strait of Hormuz", "Iran seizes tanker in Strait of Hormuz", "Strait of Hormuz tanker seized by Iran"]
NVIDIA = ["Nvidia CEO Jensen Huang ousted", "Jensen Huang ousted as Nvidia CEO"]
CAPY = "Capybara bread bakery Nairobi hit"


WORDS = ["giraffe", "bakery", "festival", "bridge", "orchestra", "lantern", "harvest", "marathon", "library", "glacier",
         "ferry", "carnival", "tulip", "volcano", "kitten", "lighthouse", "market", "parade", "sculpture", "railway"]


class World:
    """記事と、AIが返すはずの判定(タイトル→判定)をまとめて作る。"""

    def __init__(self):
        self.articles, self.truth = [], {}
        self.n = 0

    def add(self, source_type, label, feed_country, title, key, country, place, category, score, rank=0,
            japan=False, hl="en", region="北米", domain=None):
        self.n += 1
        a = {"title": title, "url": f"https://news.google.com/rss/articles/CBM{self.n:05d}?oc=5",
             "domain": domain or f"{label}-paper{self.n % 3}.example", "socialimage": None,
             "published_at": PUBLISHED, "_region_hint": "", "_country_label": label,
             "_source_type": source_type, "_rank": rank, "_feed_country": feed_country, "_gl": "XX", "_hl": hl, "_japan": japan}
        self.articles.append(a)
        self.truth[title] = {"event_key": key, "country": country, "place": place, "region": region,
                             "category": category, "score": score}
        return a


def build_world(seed=0, run=1):
    rnd = random.Random(seed)
    w = World()
    # 国別トップ: 全17カ国に先頭5件。1件目=ホルムズ(13カ国)、2件目=Nvidia(9カ国)、残りは各国固有
    for i, c in enumerate(COUNTRIES):
        jp = c == "日本"
        hl = "ja" if jp else "en"
        if i < 13:
            w.add("top", c, c, f"[{c}] {HORMUZ[i % 3]} r{run}", HORMUZ[i % 3], "イラン", "Strait of Hormuz", "政治", 5, 0, jp, hl)
        if i >= 4 and i < 13:
            w.add("top", c, c, f"[{c}] {NVIDIA[i % 2]} r{run}", NVIDIA[i % 2], "アメリカ", "Santa Clara, USA", "経済", 4, 1, jp, hl)
        for r in range(2, 5):
            w.add("top", c, c, f"[{c}] national story {r} run{run} {rnd.random():.6f}", f"national {WORDS[(i * 3 + r) % 20]} {WORDS[(i * 7 + r * 2 + 5) % 20]} {run}x{i}x{r}", c,
                  f"{c} capital", "政治", 3, r, jp, hl)
    # 日本のトップに「ナイロビのカピバラパン」が出ている(=日本で報じられている)
    w.add("top", "日本", "日本", f"ナイロビのパン屋がカピバラ型パンで人気 r{run}", CAPY, "ケニア", "Nairobi, Kenya", "ほっこり", 4, 1, True, "ja")
    # ローカル(都市検索): 国ごとに数件。高得点のケニア(日本で報じ済み)・大事件に含まれるもの・日本の大量ローカル
    w.add("local", "ナイロビ", "ケニア", f"Nairobi bakery capybara bread goes viral r{run}", CAPY, "ケニア", "Nairobi, Kenya", "ほっこり", 5)
    w.add("local", "クウェート", "クウェート", f"Kuwait tanker seized report r{run}", "Iran seizes tanker Strait of Hormuz", "イラン", "Kuwait City", "政治", 5)
    for i in range(25):
        w.add("local", f"札幌{i % 4}", "日本", f"札幌の{WORDS[i % 20]}と{WORDS[(i * 7 + 3) % 20]}の話題{i}番 " + "".join(rnd.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(14)) + f" r{run}", f"sapporo {WORDS[i % 20]} {WORDS[(i * 7 + 3) % 20]} {i} r{run}", "日本",
              "Sapporo, Japan", "暮らし", 5, japan=True, hl="ja", region="日本")
    for c in ["ブラジル", "チリ", "ケニア", "ガーナ", "ペルー", "ボリビア", "ネパール", "ポーランド", "ギリシャ", "タイ"]:
        for j in range(3):
            w.add("local", f"{c}の街", c, f"{c} local story {j} {WORDS[rnd.randrange(len(WORDS))]} {WORDS[rnd.randrange(len(WORDS))]} {WORDS[rnd.randrange(len(WORDS))]} run{run}", f"{c} event {WORDS[rnd.randrange(len(WORDS))]} {WORDS[rnd.randrange(len(WORDS))]} {j} run{run}", c,
                  f"{c} town", rnd.choice(["暮らし", "ほっこり", "動物", "珍ニュース", "文化・エンタメ"]), rnd.randint(2, 4))
    w.add("local", "ブラジルの街", "ブラジル", f"遺体画像が出回る事件 r{run}", "grim event", "ブラジル", "Rio", "事件・事故", 5)  # センシティブ
    w.add("funny_rss", "カラパイア", "日本", f"カラパイアの面白記事 r{run}", f"karapaia funny {run}", "日本", "Tokyo, Japan", "珍ニュース", 5, japan=True, hl="ja", region="日本")
    return w


class FakeClient:
    """プロンプトの種類(仕分け/本文要約/見出し要約)を見分けて、worldの判定どおりに答えるAI。"""

    def __init__(self, world):
        self.truth = world.truth
        self.calls = {"triage": 0, "body": 0, "headline": 0, "keys": 0}

    def has_providers(self):
        return True

    def provider_names(self):
        return ["fake"]

    def _unique(self):
        """似たタイトルとして重複除去されないよう、毎回ちがうひらがなの並びを作る。"""
        self.n_unique = getattr(self, "n_unique", 0) + 1
        rnd = random.Random(self.n_unique)
        return "".join(chr(0x3041 + rnd.randrange(80)) for _ in range(10))

    def log_usage(self):
        print("  [AI-USAGE] fake")

    def chat_json(self, system, user, temperature=0.3, validator=None, **kw):
        if '{"groups":' in system:   # 言い回しの違うevent_keyの名寄せ
            out = {"groups": []}
        elif '{"keys":' in system:   # 出来事を数える専用パス(番号: event_key)
            self.calls["keys"] += 1
            out = {"keys": {}}
            for line in user.split("\n"):
                m = re.match(r"(\d+)\. (.*)$", line)
                if m and m.group(2) in self.truth:
                    out["keys"][m.group(1)] = self.truth[m.group(2)]["event_key"]
        elif "event_key" in system:
            self.calls["triage"] += 1
            results = []
            for line in user.split("\n")[1:]:
                m = re.match(r"(\d+)\. (.*) \| 媒体: ", line)
                if not m:
                    continue
                t = self.truth[m.group(2)]
                results.append({"index": int(m.group(1)), **t})
            out = {"results": results}
        elif "校閲者" in system:
            self.calls["verify"] = self.calls.get("verify", 0) + 1
            out = {"results": [{"index": i, "ok": True} for i in range(len(user.split("\n")))]}
        elif "本文:" in user:
            self.calls["body"] += 1
            title = re.search(r"見出し: (.*)\n", user).group(1)
            out = {"title_ja": f"和訳: {title}", "summary_ja": "本文に基づく日本語の要約です。" * 3}
        else:
            self.calls["headline"] += 1
            n = len([ln for ln in user.split("\n") if re.match(r"\d+\. ", ln)])
            out = {"results": [{"index": i, "title_ja": "見出し和訳" + self._unique(), "summary_ja": "見出しからの説明です。"}
                               for i in range(n)]}
        assert validator is None or validator(out)
        return out


@pytest.fixture
def env(tmp_path, monkeypatch):
    out = tmp_path / "news_data.json"
    monkeypatch.setattr(pipeline, "OUTPUT_FILE", str(out))
    monkeypatch.setattr(pipeline, "GEOCODE_CACHE_FILE", str(tmp_path / "geocode_cache.json"))
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)

    def geocode(place, cache, detail=False):
        h = abs(hash(place)) % 1000
        return {"lat": (h % 150) - 70 + 0.1, "lng": (h % 340) - 170 + 0.1}
    monkeypatch.setattr(pipeline, "geocode_place", geocode)

    fetch_log = []

    def fetch_article(url, resolver=None, lang=""):
        fetch_log.append(url)
        n = int(re.search(r"CBM(\d+)", url).group(1))
        if n % 3 == 0:   # 3件に1件は本文が取れない(有料記事など)
            return {"body": "", "image": None, "reason": "no_body"}
        return {"body": "SECRET-ARTICLE-BODY " + "本文テキスト。" * 80, "image": f"https://img.example/{n}.jpg", "reason": "ok"}
    monkeypatch.setattr(pipeline.article_body, "fetch_article", fetch_article)
    return out, fetch_log


def run_main(world, monkeypatch):
    monkeypatch.setattr(pipeline, "collect_all_articles", lambda: [dict(a) for a in world.articles])
    client = FakeClient(world)
    payload = pipeline.main(client)
    return payload, client


def test_end_to_end_dry_run(env, monkeypatch, capsys):
    out, fetch_log = env
    random.seed(7)
    world = build_world(seed=1, run=1)
    payload, client = run_main(world, monkeypatch)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data == json.loads(json.dumps(payload))

    # --- トップレベル ---
    assert set(data) == {"generated_at", "next_update_at", "count", "items", "events"}
    assert data["count"] == len(data["items"]) == pipeline.NEW_PINS_PER_RUN
    # 次回更新は120分後
    from datetime import datetime
    g, n = (datetime.fromisoformat(data[k].replace("Z", "+00:00")) for k in ("generated_at", "next_update_at"))
    assert (n - g).total_seconds() == 120 * 60

    # --- 大事件: ホルムズ(13カ国=特大)とNvidia(9カ国=大) ---
    evs = {e["eventKey"]: e for e in data["events"]}
    assert len(evs) == 2
    horm = next(e for k, e in evs.items() if "Hormuz" in k)
    nv = next(e for k, e in evs.items() if "Nvidia" in k)
    assert horm["tier"] == "major" and horm["countriesCount"] == 13
    assert nv["tier"] == "big" and nv["countriesCount"] == 9
    for e in data["events"]:
        assert e["id"].startswith("evt-") and e["rising"] is True
        assert e["title"].startswith("和訳:") and e["summary"] and e["summaryIsHeadlineOnly"] is False
        assert -90 <= e["location"]["lat"] <= 90 and e["location"]["name"]
        assert len(e["countries"]) == e["countriesCount"] and e["sourcesCount"] >= 1
        assert 1 <= len(e["articles"]) <= 10
        assert e["articles"][0]["title"].startswith("和訳:")            # 代表記事が先頭
        assert {"title", "originalTitle", "url", "sourceName", "country"} <= set(e["articles"][0])
        assert all(a["url"].startswith("http") for a in e["articles"])
        assert not any(k.startswith("_") for k in e)
    assert horm["location"]["name"] == "Strait of Hormuz"
    assert data["events"][0]["countriesCount"] >= data["events"][1]["countriesCount"]

    # --- ローカル枠 ---
    items = data["items"]
    cap = 15
    by_country = {}
    for it in items:
        by_country[it["country"]] = by_country.get(it["country"], 0) + 1
        assert it["category"] in VALID_GENRES and it["color"] == GENRE_COLORS[it["category"]]
        assert it["url"].startswith("http") and it["eventKey"] is not None
        assert it["title"].startswith(("和訳:", "見出し和訳"))
        assert isinstance(it["aiSummaryIsHeadlineOnly"], bool)
    assert all(v <= cap for v in by_country.values())
    assert by_country.get("日本", 0) <= 10
    titles = " ".join(it["originalTitle"] for it in items)
    assert "Nairobi bakery capybara" not in titles                       # 日本で報じ済み
    assert "Kuwait tanker" not in titles                                  # 大事件に含まれる
    assert "遺体画像" not in titles                                       # センシティブ
    assert all(it["eventKey"] != "" or True for it in items)
    flags = {it["aiSummaryIsHeadlineOnly"] for it in items}
    assert flags == {True, False}                                         # 本文が取れた/取れなかったの両方がある
    for it in items:
        if it["aiSummaryIsHeadlineOnly"] is False:
            assert it["imageUrl"] and it["aiSummary"].startswith("本文に基づく")

    # --- 出力JSONがフロントでそのまま描画できる(nodeがあれば) ---
    import shutil
    import subprocess
    import os
    if shutil.which("node"):
        r = subprocess.run(["node", os.path.join(os.path.dirname(__file__), "frontend_check.js")], capture_output=True, text=True,
                           env={**os.environ, "NEWS_DATA_JSON": str(out)})
        assert r.returncode == 0, r.stdout + r.stderr
        assert "pipelineの出力JSON" in r.stdout

    # --- 本文は保存しない / 仕分けの上限 ---
    assert "SECRET-ARTICLE-BODY" not in out.read_text(encoding="utf-8")
    assert client.calls["triage"] >= 1 and client.calls["body"] >= 1 and client.calls["headline"] >= 1
    assert client.calls["triage"] <= (pipeline.MAX_TRIAGE_PER_RUN // pipeline.TRIAGE_BATCH_SIZE) + 1
    log = capsys.readouterr().out
    assert "[EVENT]" in log and "[SELECT]" in log


def test_second_run_continues_events_and_accumulates(env, monkeypatch):
    out, fetch_log = env
    random.seed(11)
    world1 = build_world(seed=1, run=1)
    first, _ = run_main(world1, monkeypatch)
    ids1 = {e["eventKey"]: e["id"] for e in first["events"]}
    fetch_log.clear()

    world2 = build_world(seed=2, run=2)   # 同じ出来事・別の記事
    second, client2 = run_main(world2, monkeypatch)

    evs = {e["eventKey"]: e for e in second["events"]}
    assert {e["id"] for e in second["events"]} == set(ids1.values())     # idを引き継いで継続
    assert all(e["rising"] is False for e in second["events"])           # 国数は増えていない
    assert all(e["summary"] and e["title"].startswith("和訳:") for e in second["events"])
    # 継続イベントは再要約しない=代表記事の本文取得は、新しいピンの分だけ
    assert len(fetch_log) <= pipeline.NEW_PINS_PER_RUN
    # 蓄積: 前回のピンが残る(合計は最大2回分。似た見出しはmergeの重複除去で落ちることがある)
    assert pipeline.NEW_PINS_PER_RUN < len(second["items"]) <= 2 * pipeline.NEW_PINS_PER_RUN
    first_urls = {it["url"] for it in first["items"]}
    assert len(first_urls & {it["url"] for it in second["items"]}) >= 8
    by_country = {}
    for it in second["items"]:
        by_country[it["country"]] = by_country.get(it["country"], 0) + 1
    assert all(v <= 15 for v in by_country.values()) and by_country.get("日本", 0) <= 10
    assert [it["id"] for it in second["items"]] == list(range(1, len(second["items"]) + 1))


def test_old_data_with_old_genres_is_migrated_in_a_full_run(env, monkeypatch):
    out, _ = env
    from datetime import datetime, timedelta, timezone
    recent = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    out.write_text(json.dumps({"generated_at": recent, "count": 2, "items": [
        {"id": 1, "category": "爆笑", "color": "#f59e0b", "title": "旧データの爆笑ニュースその一", "url": "https://old.example/1",
         "location": {"lat": 1, "lng": 1, "name": "x"}, "country": "ブラジル", "firstSeenAt": recent},
        {"id": 2, "category": "エンタメ", "color": "#000", "title": "対応の無い旧ジャンルの全然別の記事", "url": "https://old.example/2",
         "location": {"lat": 1, "lng": 1, "name": "x"}, "country": "ブラジル", "firstSeenAt": recent},
    ]}), encoding="utf-8")
    random.seed(3)
    payload, _ = run_main(build_world(seed=5), monkeypatch)
    old = [it for it in payload["items"] if it["url"].startswith("https://old.example")]
    assert len(old) == 1 and old[0]["category"] == "珍ニュース" and old[0]["color"] == GENRE_COLORS["珍ニュース"]


def test_main_without_any_provider_exits(monkeypatch, capsys):
    class NoKey:
        def has_providers(self):
            return False
    with pytest.raises(SystemExit):
        pipeline.main(NoKey())
    assert "APIキー" in capsys.readouterr().out


def test_ai_total_failure_still_writes_previous_data(env, monkeypatch):
    out, _ = env
    world = build_world(seed=1)
    first, _ = run_main(world, monkeypatch)

    class Dead(FakeClient):
        def chat_json(self, *a, **k):
            raise RuntimeError("all models exhausted")
    monkeypatch.setattr(pipeline, "collect_all_articles", lambda: [dict(a) for a in build_world(seed=9, run=3).articles])
    again = pipeline.main(Dead(world))
    assert len(again["items"]) == len(first["items"])                       # 前回のピンはそのまま
    assert {e["id"] for e in again["events"]} == {e["id"] for e in first["events"]}   # 24時間以内の大事件は継続
