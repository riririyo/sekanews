# -*- coding: utf-8 -*-
"""v3: reasoning_effortの付け分け、取得の締め切りと休憩、ジャンルの偏り、出来事を数える専用パス、
英語見出しの束ね、予算に合わせた要約、placeJa / tz。"""
from datetime import datetime, timezone

import pytest
import requests

import ai_client
import config
import events as ev_mod
import pipeline

NOW = datetime(2026, 12, 22, 8, 30, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# reasoning_effort
# ---------------------------------------------------------------------------
def test_reasoning_effort_is_sent_only_to_gpt_oss():
    client = ai_client.AIClient.__new__(ai_client.AIClient)
    for provider in config.AI_PROVIDERS:
        for model in provider["models"]:
            opts = client._model_options({"provider": provider, "model": model, "name": provider["name"]})
            if model.startswith("openai/gpt-oss"):
                assert opts == {"reasoning_effort": "low"}, model
            else:
                assert "reasoning_effort" not in opts, model


# ---------------------------------------------------------------------------
# 取得の締め切りと休憩
# ---------------------------------------------------------------------------
class Clock:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.t

    def sleep(self, sec):
        self.sleeps.append(sec)
        self.t += sec


def http_error(status):
    resp = requests.Response()
    resp.status_code = status
    return requests.HTTPError(f"{status} error", response=resp)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(pipeline.time, "monotonic", c.monotonic)
    monkeypatch.setattr(pipeline.time, "sleep", c.sleep)
    return c


def test_five_server_errors_in_a_row_cause_one_cooldown(clock):
    gate = pipeline.FetchGate(deadline_sec=600, fail_limit=5, cooldown_sec=60)
    assert [gate.fail(http_error(503)) for _ in range(5)] == [False] * 4 + [True]
    assert clock.sleeps == [60] and gate.cooldowns == 1
    gate.fail(http_error(503))
    gate.ok()                                                   # 成功したら数え直し
    assert not any(gate.fail(http_error(502)) for _ in range(4))
    assert not any(gate.fail(http_error(404)) for _ in range(10))   # そのフィードだけの問題は数えない


def test_fetching_stops_at_the_deadline_even_when_google_keeps_failing(clock, monkeypatch):
    calls = []

    def get(url, **kw):
        calls.append(url)
        clock.t += 2
        raise http_error(503)
    monkeypatch.setattr(pipeline.requests, "get", get)
    monkeypatch.setattr(pipeline, "FUNNY_RSS_FEEDS", [])
    start = clock.t
    assert pipeline.collect_all_articles() == []
    # 締め切り(12分)を大きく超えない。全フィード(200超)を再試行込みで回らない
    assert clock.t - start <= config.NEWS_FETCH_DEADLINE_SEC + 30
    assert len(calls) < 200
    assert pipeline._FETCH_GATE is None


def test_outside_a_run_a_single_feed_still_retries(clock, monkeypatch):
    calls = []

    def get(url, **kw):
        calls.append(url)
        raise requests.ConnectionError("down")
    monkeypatch.setattr(pipeline.requests, "get", get)
    assert pipeline.fetch_country_articles("日本", "JP", "ja", "JP:ja") == []
    assert len(calls) == config.NEWS_MAX_RETRIES + 1


# ---------------------------------------------------------------------------
# ジャンルの偏り
# ---------------------------------------------------------------------------
def candidate(i, genre, source="local", score=5):
    words = f"Zeta{i}x Kilo{i}y Lima{i}z"
    return {"title": f"{words} {i * 7919}", "url": f"https://e.example/{i}", "ai_event_key": words,
            "ai_country": f"国{i}", "ai_place": f"Town{i}", "ai_genre": genre, "ai_score": score, "_source_type": source}


def pick(arts, n):
    return pipeline.select_local_pins(arts, set(), [], [], {}, new_count=n)


def test_crime_and_sports_are_capped():
    arts = [candidate(i, "事件・事故") for i in range(40)] + [candidate(100 + i, "スポーツ") for i in range(40)] \
        + [candidate(200 + i, "政治", score=2) for i in range(40)]
    picked = pick(arts, 30)
    genres = [a["ai_genre"] for a in picked]
    assert len(picked) == 30
    assert genres.count("事件・事故") == 9 and genres.count("スポーツ") == 3


def test_life_stories_from_city_feeds_get_a_bonus():
    life = candidate(1, "暮らし", source="local", score=4)
    politics = candidate(2, "政治", source="local", score=4)
    assert pick([politics, life], 1)[0]["ai_genre"] == "暮らし"
    from_top = candidate(3, "暮らし", source="top", score=4)
    assert pick([from_top, politics], 1)[0]["ai_genre"] == "政治"


# ---------------------------------------------------------------------------
# 出来事を数える専用パス + 英語見出しの束ね
# ---------------------------------------------------------------------------
def top(i, title, country, hl, rank=0, **extra):
    return {"title": title, "url": f"https://t.example/{i}", "domain": f"m{i}.example", "_country_label": country,
            "_hl": hl, "_rank": rank, "_source_type": "top", **extra}


class KeyClient:
    def __init__(self, key="Volcano erupted in Guatemala Fuego", usage=100):
        self.key, self.usage, self.total, self.prompts = key, usage, 0, []

    def total_tokens(self):
        return self.total

    def chat_json(self, system, user, validator=None, **kw):
        self.total += self.usage
        self.prompts.append(user)
        out = {"keys": {line.split(".")[0]: ("" if "星占い" in line else self.key) for line in user.split("\n")}}
        assert validator(out)
        return out


def test_key_pass_asks_non_english_headlines_first_in_batches_of_60():
    arts = [top(i, f"見出し{i}", f"国{i}", "ja", rank=i % 12) for i in range(150)]
    arts += [top(900, "English headline", "アメリカ", "en-US")]
    client = KeyClient()
    keys = pipeline.key_top_headlines(arts, client)
    assert all(len(p.split("\n")) <= 60 for p in client.prompts)
    assert len(keys) == sum(1 for a in arts if a["_hl"] == "ja" and a["_rank"] < 10) + 1
    assert "English headline" in client.prompts[-1] and "English headline" not in "".join(client.prompts[:-1])


def test_key_pass_stops_at_its_token_budget():
    client = KeyClient(usage=20000)
    keys = pipeline.key_top_headlines([top(i, f"見出し{i}", f"国{i}", "ja") for i in range(300)], client, token_budget=32000)
    assert len(client.prompts) == 2 and len(keys) == 120


def test_events_count_countries_across_keys_and_english_headlines():
    title = "Guatemala Fuego volcano erupts, thousands evacuated"
    tops = [top(i, f"グアテマラでフエゴ火山が噴火{i}", f"国{i}", "ja") for i in range(3)]
    tops += [top(10, title, "アメリカ", "en-US"),
             top(11, "Thousands evacuated as Guatemala's Fuego volcano erupts", "イギリス", "en-GB"),
             top(12, "Fuego volcano erupts in Guatemala forcing thousands to flee", "インド", "en-IN"),
             top(13, "星占い: 今週の運勢", "日本", "ja")]
    keys = pipeline.key_top_headlines(tops, KeyClient())
    inputs = pipeline.event_input_articles([], tops, keys)
    assert not any("星占い" in a["title"] for a in inputs)
    events, urls, *_ = pipeline.detect_events([], [], NOW, inputs)
    assert len(events) == 1 and events[0]["countriesCount"] == 6 and events[0]["tier"] == "notable"
    assert len(urls) == 6


def test_english_only_story_is_clustered_without_ai():
    titles = ["Eisenkot forms new coalition government in Israel",
              "Israel's Eisenkot agrees coalition deal to form government",
              "Eisenkot clinches coalition deal in Israel",
              "Gadi Eisenkot announces coalition to govern Israel"]
    arts = [top(i, t, c, "en-US") for i, (t, c) in enumerate(zip(titles, ["アメリカ", "イギリス", "インド", "カナダ"]))]
    clusters = ev_mod.detect_big_event_clusters(arts)
    assert len(clusters) == 1 and len(clusters[0]["countries"]) == 4
    assert "Eisenkot" in clusters[0]["key"]
    assert clusters[0]["place"] == ""        # 報じた国を「起きた場所」にしない


def test_different_stories_with_common_words_are_not_merged():
    a = ev_mod.headline_signature("Turkey earthquake kills dozens as rescuers search rubble")
    b = ev_mod.headline_signature("Japan earthquake kills dozens as rescuers search rubble")
    c = ev_mod.headline_signature("Stock markets rally as oil prices fall sharply")
    d = ev_mod.headline_signature("Oil prices rise sharply as stock markets fall")
    assert not ev_mod.headlines_match(a, b)
    assert not ev_mod.headlines_match(a, c)
    assert ev_mod.headline_signature("US tariffs: give us a break")["countries"] == frozenset({"アメリカ"})
    assert d["tokens"]


def test_excluded_genre_is_not_counted_as_an_event():
    tops = [top(i, f"Match result {i}", f"国{i}", "ja") for i in range(5)]
    judged = [{**a, "ai_genre": config.EXCLUDED_GENRE, "ai_event_key": "Cup final score reported"} for a in tops]
    assert pipeline.event_input_articles(judged, tops, {}) == []


# ---------------------------------------------------------------------------
# 予算
# ---------------------------------------------------------------------------
def test_summary_plan_keeps_the_count_and_cuts_body_summaries_first():
    assert pipeline.plan_summaries(30, 100000) == (30, 30)
    keep, body = pipeline.plan_summaries(30, 30000)
    assert keep == 30 and 0 < body < 30
    assert keep * config.AI_EST_TOKENS_HEADLINE_SUMMARY + body * (
        config.AI_EST_TOKENS_BODY_SUMMARY - config.AI_EST_TOKENS_HEADLINE_SUMMARY) <= 30000
    assert pipeline.plan_summaries(30, 3000) == (10, 0)
    assert pipeline.plan_summaries(30, -5) == (0, 0)


# ---------------------------------------------------------------------------
# placeJa / tz
# ---------------------------------------------------------------------------
def test_new_items_carry_japanese_place_and_timezone(monkeypatch):
    pytest.importorskip("timezonefinder")
    monkeypatch.setattr(pipeline, "geocode_place", lambda place, cache: {"lat": -2.19, "lng": -79.89})
    art = {"title": "t", "url": "https://e.example/1", "ai_place": "Guayaquil, Ecuador", "ai_genre": "暮らし",
           "ai_place_ja": "グアヤキル"}
    item = pipeline.build_new_items([art], {})[0]
    assert item["placeJa"] == "グアヤキル" and item["tz"] == "America/Guayaquil"
    plain = pipeline.build_new_items([{**art, "ai_place_ja": ""}], {})[0]
    assert "placeJa" not in plain


def test_old_items_get_a_timezone_backfilled():
    pytest.importorskip("timezonefinder")
    old = {"category": "政治", "location": {"lat": 35.68, "lng": 139.69}, "publishedAt": "2026-12-22T08:00:00Z"}
    kept = pipeline.prepare_previous_items([old], "2026-12-22T08:00:00Z", NOW)[0]
    assert kept[0]["tz"] == "Asia/Tokyo"


def test_place_ja_rejects_sentences_and_english():
    assert pipeline._clean_place_ja("グアヤキル") == "グアヤキル"
    assert pipeline._clean_place_ja("Guayaquil") == ""
    assert pipeline._clean_place_ja("場所は見出しからは分からないため、特定できませんでした") == ""


def test_event_summary_supplies_location_and_japanese_name(monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_pages", lambda urls, langs=None: {u: {"body": "本文" * 200} for u in urls})

    class AI:
        def chat_json(self, system, user, validator=None, **kw):
            assert '"place"' in system and "place_ja" in system
            out = {"title_ja": "火山が噴火", "summary_ja": "噴火した。", "place_ja": "グアテマラシティ", "place": "Guatemala City"}
            assert validator(out)
            return out
    ev = {"eventKey": "Fuego erupted", "_needs_summary": True, "_needs_location": True, "_place": "", "articles": [],
          "_candidates": [{"title": "Fuego erupts", "url": "https://e.example/f"}]}
    pipeline.attach_summaries_to_events([ev], AI())
    assert ev["_place"] == "Guatemala City" and ev["placeJa"] == "グアテマラシティ"
    monkeypatch.setattr(pipeline, "geocode_place", lambda place, cache: {"lat": 14.6, "lng": -90.5} if place == "Guatemala City" else None)
    kept = pipeline.geocode_events([ev], {})
    assert kept[0]["location"]["name"] == "Guatemala City"
    assert ev_mod.public_event(kept[0])["placeJa"] == "グアテマラシティ"


def test_mirrored_editions_do_not_inflate_the_country_count():
    us = [top(i, f"Senate vote story number {i}", "アメリカ", "en-US", rank=i) for i in range(10)]
    mirror = [dict(a, url=a["url"] + "?zm", _country_label="ザンビア") for a in us]
    own = [top(100 + i, f"Kenyan local headline {i}", "ケニア", "en-KE", rank=i) for i in range(8)]
    own += [dict(us[0], url="https://t.example/ke-shared", _country_label="ケニア")]   # 1本だけ同じなのは普通の転載
    kept = pipeline.drop_mirrored_editions(mirror + own + us)
    countries = [a["_country_label"] for a in kept]
    assert countries.count("ザンビア") == 0 and countries.count("アメリカ") == 10 and countries.count("ケニア") == 9
