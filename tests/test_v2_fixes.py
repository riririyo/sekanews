# -*- coding: utf-8 -*-
"""2026-12-07の本番初回実行の不具合の修正: Reddit削除・仕分けの予算・ローカル枠の質・固有名詞での大事件除外・
未翻訳/要約なしの修復・タイトルだけの和訳。AI呼び出し側(429・ペーシング・/models)は test_ai_client.py。"""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

import config
import events as ev_mod
import pipeline
from jatext import needs_japanese_title
from test_e2e import FakeClient, build_world, env, run_main  # noqa: F401  (env はfixture)
from test_selection import cand, run


# ---------------------------------------------------------------------------
# Reddit・壊れたRSSの削除
# ---------------------------------------------------------------------------
def test_reddit_is_gone_and_broken_feeds_removed():
    assert not hasattr(pipeline, "fetch_reddit_articles") and not hasattr(pipeline, "REDDIT_SUBREDDITS")
    assert not hasattr(pipeline, "_parse_reddit_atom")
    labels = [label for label, _ in config.FUNNY_RSS_FEEDS]
    assert "Oddity Central" not in labels and "Positive News" not in labels
    assert all("odditycentral" not in u and "positive.news" not in u for _, u in config.FUNNY_RSS_FEEDS)


def test_collect_all_articles_never_requests_reddit(monkeypatch):
    urls = []

    class R:
        status_code = 200
        content = b"<rss><channel><item><title>t</title><link>http://a.example/1</link></item></channel></rss>"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(pipeline.requests, "get", lambda url, **kw: (urls.append(url), R())[1])
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)
    monkeypatch.setattr(pipeline, "NEWS_COUNTRIES", config.NEWS_COUNTRIES[:2])
    monkeypatch.setattr(pipeline, "LOCAL_CITIES", config.LOCAL_CITIES[:2])
    monkeypatch.setattr(pipeline, "FUNNY_SEARCH_FEEDS", config.FUNNY_SEARCH_FEEDS[:1])
    pipeline.collect_all_articles()
    assert urls and not any("reddit" in u for u in urls)


# ---------------------------------------------------------------------------
# 日本語タイトルの判定
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("title,orig,country,expected", [
    ("イスラエルでアイゼンコット政権が発足", "Eisenkot formed", "イスラエル", False),
    ("What Eisenkot's Government Must Do", "What Eisenkot's Government Must Do", "イスラエル", True),
    ("Eisenkot hükümeti kuruldu", "", "トルコ", True),
    ("Правительство сформировано", "", "ロシア", True),
    ("정부 구성", "", "韓国", True),
    ("", "x", "日本", True),
    ("中美贸易谈判", "中美贸易谈判", "中国", True),          # 漢字だけで原題のまま=中国語の原題
    ("米中貿易協議", "米中貿易協議", "日本", False),         # 日本の記事の漢字だけの見出しは直し続けない
    ("米中貿易協議が再開", "中美贸易谈判恢复", "中国", False),
])
def test_needs_japanese_title(title, orig, country, expected):
    assert needs_japanese_title(title, orig, country) is expected


# ---------------------------------------------------------------------------
# 予算: 仕分けで要約・和訳の分を使い切らない
# ---------------------------------------------------------------------------
class TokenClient(FakeClient):
    def __init__(self, world, per_call=20000):
        super().__init__(world)
        self.per_call, self.total = per_call, 0

    def total_tokens(self):
        return self.total

    def chat_json(self, *a, **k):
        self.total += self.per_call
        return super().chat_json(*a, **k)


def test_triage_stops_when_token_budget_is_reached():
    world = build_world(seed=1)
    client = TokenClient(world, per_call=20000)
    arts = [dict(a) for a in world.articles][:200]
    triaged = pipeline.triage_articles(arts, client, token_budget=45000)
    assert client.calls["triage"] == 3                    # 20000, 40000, 60000 → 3回目の後で打ち切り
    assert len(triaged) == 3 * pipeline.TRIAGE_BATCH_SIZE


def test_triage_stops_when_no_model_is_left():
    class Dying(FakeClient):
        def __init__(self, w):
            super().__init__(w)
            self.alive = True

        def available_slots(self):
            return [1] if self.alive else []

        def chat_json(self, *a, **k):
            r = super().chat_json(*a, **k)
            self.alive = False
            return r
    world = build_world(seed=1)
    client = Dying(world)
    pipeline.triage_articles([dict(a) for a in world.articles][:200], client)
    assert client.calls["triage"] == 1


def test_summaries_still_run_when_triage_hits_its_budget(env, monkeypatch, capsys):
    out, _ = env
    random.seed(7)
    monkeypatch.setattr(pipeline, "AI_TRIAGE_TOKEN_BUDGET", 45000)
    world = build_world(seed=1)
    monkeypatch.setattr(pipeline, "collect_all_articles", lambda: [dict(a) for a in world.articles])
    client = TokenClient(world, per_call=20000)
    payload = pipeline.main(client)
    assert client.calls["triage"] == 3                               # 仕分けは予算で打ち切り
    assert client.calls["keys"] >= 1                                 # 出来事の専用パスは別の予算
    assert client.calls["body"] + client.calls["headline"] >= 1      # それでも要約は回る
    assert payload["events"] and all(e["summary"] for e in payload["events"])
    assert all(not needs_japanese_title(it["title"], it["originalTitle"], it["country"]) for it in payload["items"])


# ---------------------------------------------------------------------------
# ローカル枠の質: ローカル取得元を優先・トップ由来は件数上限・固有名詞でのゆるい除外
# ---------------------------------------------------------------------------
def test_local_sources_are_preferred_over_top_feed_politics():
    tops = [dict(cand(i, country=f"国{i}", score=5), _source_type="top", ai_genre="政治") for i in range(30)]
    locals_ = [dict(cand(100 + i, country=f"街{i}", score=4), _source_type="local") for i in range(30)]
    picked = run(tops + locals_, new_count=14)
    n_top = sum(1 for a in picked if a["_source_type"] == "top")
    assert n_top <= config.LOCAL_TOP_FEED_MAX_PER_RUN
    assert len(picked) == 14                                   # トップ由来が上限でも、残りはローカルで埋まる


def test_local_bonus_beats_equal_score_top_but_not_much_higher_score():
    top = dict(cand(1, country="A国", score=4), _source_type="top")
    loc = dict(cand(2, country="B国", score=4), _source_type="local")
    assert run([top, loc], new_count=1)[0]["_source_type"] == "local"
    top5 = dict(cand(3, country="A国", score=5), _source_type="top")
    loc3 = dict(cand(4, country="B国", score=3), _source_type="local")
    assert run([top5, loc3], new_count=1)[0]["_source_type"] == "top"


def test_top_feed_cap_leaves_slots_empty_rather_than_exceeding_cap():
    tops = [dict(cand(i, country=f"国{i}", score=5), _source_type="top") for i in range(20)]
    assert len(run(tops, new_count=14)) == config.LOCAL_TOP_FEED_MAX_PER_RUN


def test_loose_exclusion_by_shared_proper_noun_across_languages():
    keys = ["Eisenkot formed Israeli government", "Israel government formed Eisenkot", "Eisenkot sworn in coalition"]
    entities = ev_mod.extract_entities(keys)
    assert "eisenkot" in entities and not any(w in entities for w in ("israel", "israeli", "government"))
    event_tokens = [ev_mod.key_tokens(k) for k in keys]

    turkish = cand(1, key="Coalition cabinet Netanyahu Eisenkot", title="Eisenkot hükümeti kuruldu", country="トルコ", place="Ankara, Turkey")
    unrelated_israel = cand(2, key="Haifa port crane opens", title="Haifa port opens new crane", country="イスラエル", place="Haifa, Israel")
    other = cand(3)
    picked = pipeline.select_local_pins([turkish, unrelated_israel, other], set(), event_tokens, [], {},
                                        new_count=14, event_entities=entities)
    urls = {a["url"] for a in picked}
    assert turkish["url"] not in urls                          # 同じ固有名詞(Eisenkot)=同じ出来事なので外す
    assert unrelated_israel["url"] in urls and other["url"] in urls   # 国名が同じだけでは外さない
    # 厳密な判定だけ(entitiesなし)だと漏れる=この仕組みが必要な理由
    leaked = pipeline.select_local_pins([turkish], set(), event_tokens, [], {}, new_count=14)
    assert leaked == [turkish]


def test_entities_ignore_generic_sentence_start_words():
    ents = ev_mod.extract_entities(["Tanker seized Strait of Hormuz", "Iran seizes tanker in Strait of Hormuz"])
    assert "hormuz" in ents and "tanker" not in ents and "iran" not in ents


def test_detect_events_returns_entities_and_stores_them_on_event():
    world = build_world(seed=1)
    client = FakeClient(world)
    tri = pipeline.triage_articles(pipeline.select_triage_candidates([dict(a) for a in world.articles]), client)
    events, urls, tokens, entities = pipeline.detect_events(tri, [], datetime.now(timezone.utc))
    assert "hormuz" in entities and "nvidia" in entities
    assert any("hormuz" in e["keyEntities"] for e in events)


# ---------------------------------------------------------------------------
# 修復ステップ
# ---------------------------------------------------------------------------
def _bad_item(i, title="Alcalde inaugura puente nuevo", summary="", country="ボリビア", age_h=1):
    ts = (datetime.now(timezone.utc) - timedelta(hours=age_h)).isoformat().replace("+00:00", "Z")
    return {"id": i, "category": "暮らし", "color": "#0891b2", "title": title, "originalTitle": title,
            "url": f"https://news.google.com/rss/articles/CBM{i:05d}?oc=5", "sourceName": "x.example",
            "location": {"lat": 1, "lng": 1, "name": "x"}, "country": country, "aiSummary": summary,
            "aiSummaryIsHeadlineOnly": True, "firstSeenAt": ts, "isSponsored": False}


def test_find_item_repairs_picks_untranslated_or_summaryless_newest_first_up_to_limit():
    good = _bad_item(1, title="橋が開通しました", summary="説明あり")
    no_summary = _bad_item(2, title="新しい橋が開通", summary="", age_h=5)
    foreign = _bad_item(3, summary="has summary", age_h=2)
    sponsored = dict(_bad_item(4), isSponsored=True)
    many = [_bad_item(10 + i, age_h=10 + i) for i in range(30)]
    got = pipeline.find_item_repairs([good, no_summary, foreign, sponsored] + many, 20)
    assert len(got) == 20 and good not in got and sponsored not in got
    assert got[0] is foreign and got[1] is no_summary           # 新しい順
    assert len(pipeline.find_item_repairs([good], 20)) == 0
    assert pipeline.find_item_repairs([foreign], 0) == []


def test_repair_items_translates_and_summarizes_from_body(monkeypatch):
    monkeypatch.setattr(pipeline.article_body, "fetch_article", lambda url, resolver=None, lang="": {
        "body": "本文" * 200, "image": "https://img.example/x.jpg", "reason": "ok"})
    item = _bad_item(1)

    class AI:
        def chat_json(self, system, user, temperature=0.3, validator=None, **kw):
            assert "Alcalde inaugura" in user
            out = {"title_ja": "市長が新しい橋を開通", "summary_ja": "本文に基づく要約です。"}
            assert validator(out)
            return out
    assert pipeline.repair_items([item], AI()) == 1
    assert item["title"] == "市長が新しい橋を開通" and item["originalTitle"] == "Alcalde inaugura puente nuevo"
    assert item["aiSummary"] == "本文に基づく要約です。" and item["aiSummaryIsHeadlineOnly"] is False
    assert item["imageUrl"] == "https://img.example/x.jpg"


def test_repair_items_leaves_item_untouched_when_ai_is_down(monkeypatch):
    monkeypatch.setattr(pipeline.article_body, "fetch_article", lambda url, resolver=None, lang="": {"body": "", "image": None, "reason": "no_body"})

    class Down:
        def chat_json(self, *a, **k):
            raise RuntimeError("down")
    item = _bad_item(1)
    before = json.dumps(item, sort_keys=True)
    assert pipeline.repair_items([item], Down()) == 0
    assert json.dumps(item, sort_keys=True) == before          # 次回また対象になる


def test_event_with_untranslated_title_is_regenerated_not_frozen():
    key = "Tanker seized Strait of Hormuz"
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    prev_bad = {"id": "evt-x", "eventKey": key, "title": "What Eisenkot's Government Must Do", "summary": "",
                "location": {"lat": 1, "lng": 1, "name": "x"}, "countriesCount": 9,
                "lastSeenAt": "2026-12-07T10:00:00Z", "firstSeenAt": "2026-12-07T08:00:00Z"}
    prev_good = dict(prev_bad, title="タンカーが拿捕された", summary="要約あり")
    prev_en_summary = dict(prev_good, summary="")
    world = build_world(seed=1)
    client = FakeClient(world)
    tri = pipeline.triage_articles(pipeline.select_triage_candidates([dict(a) for a in world.articles]), client)
    top = [a for a in tri if a.get("_source_type") == "top" and a.get("ai_event_key")]
    clusters = ev_mod.detect_big_event_clusters(top)
    for prev, needs in ((prev_bad, True), (prev_good, False), (prev_en_summary, True)):
        events = ev_mod.build_events(clusters, [prev], now, pipeline._parse_iso)
        e = next(x for x in events if x["id"] == "evt-x")
        assert e["_needs_summary"] is needs
    assert ev_mod.event_needs_repair(prev_bad) and not ev_mod.event_needs_repair(prev_good)


def test_prepare_event_repairs_builds_candidates_from_stored_articles_and_respects_limit():
    def kept(i, title="Raw English Title", summary=""):
        return {"id": f"evt-{i}", "title": title, "summary": summary, "countriesCount": 9,
                "articles": [{"title": "Raw", "originalTitle": "Raw English Headline", "url": f"https://a.example/{i}",
                              "sourceName": "BBC", "country": "イギリス"}]}
    evs = [kept(1), kept(2, "日本語の見出し", "要約"), kept(3), kept(4)]
    assert pipeline.prepare_event_repairs(evs, 2) == 2
    assert evs[0]["_needs_summary"] and evs[0]["_candidates"][0]["title"] == "Raw English Headline"
    assert not evs[1].get("_needs_summary")                    # 直さなくてよいもの
    assert evs[2]["_needs_summary"] and not evs[3].get("_needs_summary")   # 上限2件


def test_failed_resummary_does_not_overwrite_existing_japanese_event_title(monkeypatch):
    monkeypatch.setattr(pipeline.article_body, "fetch_article", lambda url, resolver=None, lang="": {"body": "", "image": None, "reason": "no_body"})

    class Down:
        def chat_json(self, *a, **k):
            raise RuntimeError("down")
    ev = {"id": "evt-1", "title": "タンカー拿捕", "summary": "", "articles": [], "_needs_summary": True,
          "_candidates": [{"title": "Tanker seized", "url": "https://a.example/1", "domain": "bbc", "_country_label": "イギリス"}]}
    pipeline.attach_summaries_to_events([ev], Down())
    assert ev["title"] == "タンカー拿捕"


def test_title_only_translation_is_the_last_resort():
    class TitleOnly:
        def __init__(self):
            self.kinds = []

        def chat_json(self, system, user, temperature=0.3, validator=None, **kw):
            if "翻訳者" in system:
                self.kinds.append("titles")
                n = len([ln for ln in user.split("\n") if ln[:1].isdigit()])
                out = {"results": [{"index": i, "title_ja": f"和訳した見出し{i}"} for i in range(n)]}
                assert validator(out)
                return out
            self.kinds.append("summary")
            raise RuntimeError("summary prompts fail")
    ai = TitleOnly()
    es = [{"title": "Hola mundo", "domain": "a", "body": "x" * 300}, {"title": "Привет мир", "domain": "b", "body": ""}]
    pipeline.summarize_entries(es, ai)
    assert ai.kinds.count("titles") == 1                              # まとめて1回
    assert [e["title_ja"] for e in es] == ["和訳した見出し0", "和訳した見出し1"]
    assert all(e["summary_ja"] == "" and e["headline_only"] for e in es)


def test_full_run_repairs_previous_bad_pins_and_events(env, monkeypatch):
    out, _ = env
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    bad_items = []
    for i, t in enumerate(["Alcalde inaugura puente nuevo", "Cosecha récord de maíz en Cochabamba",
                           "Festival de linternas llena la plaza"], start=1):
        it = _bad_item(900 + i, title=t)
        it["url"] = f"https://news.google.com/rss/articles/CBM{900 + i:05d}?oc=5"
        bad_items.append(it)
    bad_event = {"id": "evt-old", "eventKey": "Eisenkot formed Israeli government", "title": "What Eisenkot's Government Must Do",
                 "summary": "", "summaryIsHeadlineOnly": True, "location": {"lat": 31, "lng": 35, "name": "Jerusalem"},
                 "countriesCount": 11, "sourcesCount": 11, "countries": ["アメリカ"], "tier": "major", "rising": False,
                 "firstSeenAt": recent, "lastSeenAt": recent, "keyEntities": ["eisenkot"],
                 "articles": [{"title": "What Eisenkot's Government Must Do", "originalTitle": "What Eisenkot's Government Must Do",
                               "url": "https://news.google.com/rss/articles/CBM00999?oc=5", "sourceName": "x", "country": "アメリカ"}]}
    out.write_text(json.dumps({"generated_at": recent, "count": 3, "items": bad_items, "events": [bad_event]}), encoding="utf-8")
    random.seed(5)
    world = build_world(seed=3)
    payload, client = run_main(world, monkeypatch)
    by_url = {it["url"]: it for it in payload["items"]}
    for it in bad_items:
        fixed = by_url[it["url"]]
        assert not needs_japanese_title(fixed["title"], fixed["originalTitle"], fixed["country"])
        assert fixed["aiSummary"] and fixed["originalTitle"] == it["originalTitle"]
    old = next(e for e in payload["events"] if e["id"] == "evt-old")
    assert not needs_japanese_title(old["title"]) and old["summary"]
    assert "keyEntities" in old


def test_full_run_main_verifies_models_first(env, monkeypatch):
    calls = []

    class Checked(FakeClient):
        def discover_models(self):
            calls.append("discover")

        def chat_json(self, *a, **k):
            assert calls == ["discover"]                        # 最初のAI呼び出しより前
            return super().chat_json(*a, **k)
    world = build_world(seed=1)
    monkeypatch.setattr(pipeline, "collect_all_articles", lambda: [dict(a) for a in world.articles])
    pipeline.main(Checked(world))
    assert calls == ["discover"]


def test_main_exits_when_no_configured_model_is_listed(monkeypatch, capsys):
    class NoneListed(FakeClient):
        def discover_models(self):
            self.listed = False

        def has_providers(self):
            return getattr(self, "listed", True)
    with pytest.raises(SystemExit):
        pipeline.main(NoneListed(build_world()))
    assert "一覧" in capsys.readouterr().out
