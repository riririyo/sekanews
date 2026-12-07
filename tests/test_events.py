# -*- coding: utf-8 -*-
"""events.py: event_keyの正規化・まとめ・大事件のしきい値・前回との照合(急上昇/継続/期限切れ)。"""
from datetime import datetime, timedelta, timezone

import events
import pipeline
from events import (build_events, cluster_by_event_key, detect_big_event_clusters, describe_cluster,
                    key_tokens, keys_match, match_score, normalize_key, public_event, tier_for)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def art(key, country, source=None, hl="en", place="Strait of Hormuz", url=None, title=None):
    n = len(country) + len(source or country) + hash((key, country, source)) % 1000
    return {
        "title": title or f"{key} ({country})", "url": url or f"https://news.example/{country}/{abs(n)}/{abs(hash(key))}",
        "domain": source or f"{country}-news.example", "ai_event_key": key, "ai_place": place,
        "ai_country": "イラン", "_country_label": country, "_hl": hl, "_source_type": "top", "ai_genre": "政治",
    }


COUNTRIES = ["日本", "アメリカ", "イギリス", "フランス", "ドイツ", "イタリア", "スペイン", "ブラジル", "インド",
             "韓国", "中国", "トルコ", "ロシア", "カナダ", "オーストラリア", "メキシコ"]
VARIANTS = ["Tanker seized Strait of Hormuz", "Iran seizes tanker in Strait of Hormuz",
            "Tanker seizure Hormuz Strait", "Strait of Hormuz tanker seized by Iran"]


def hormuz(n, sources_per_country=1):
    out = []
    for i, c in enumerate(COUNTRIES[:n]):
        for s in range(sources_per_country):
            out.append(art(VARIANTS[i % len(VARIANTS)], c, source=f"{c}-src{s}.example"))
    return out


def test_normalization_absorbs_case_punctuation_and_inflection():
    assert normalize_key("Tanker SEIZED, Strait-of-Hormuz!") == normalize_key("tanker seized strait of hormuz")
    assert key_tokens("Iran seizes tanker") == key_tokens("Iran seized tankers")
    assert key_tokens("") == frozenset() and key_tokens(None) == frozenset()


def test_keys_match_variants_but_not_unrelated():
    assert keys_match("Nvidia CEO Jensen Huang ousted", "Jensen Huang ousted as Nvidia CEO")
    assert keys_match("Nvidia CEO ousted", "Nvidia CEO Jensen Huang ousted")  # 片方がもう片方に含まれる
    assert keys_match(VARIANTS[0], VARIANTS[1])
    assert not keys_match("Nvidia CEO Jensen Huang ousted", "Tanker seized Strait of Hormuz")
    assert not keys_match("Earthquake hits Turkey", "Earthquake hits Japan")  # 2語/3語の共通だけでは足りない
    assert match_score(frozenset(), frozenset({"a"})) == 0


def test_cluster_groups_variants_across_languages_and_keeps_others_apart():
    arts = hormuz(4) + [art("Nvidia CEO Jensen Huang ousted", c) for c in COUNTRIES[:3]]
    arts.append(art("", "日本"))                  # キー無しは対象外
    arts.append(art("Hi", "日本"))                # 1語は短すぎて対象外
    clusters = cluster_by_event_key(arts)
    sizes = sorted(len(c["articles"]) for c in clusters)
    assert sizes == [3, 4]


def test_big_event_threshold_3_is_nothing_4_is_notable_8_is_big_12_is_major():
    assert detect_big_event_clusters(hormuz(3)) == []
    n4 = detect_big_event_clusters(hormuz(4))
    assert len(n4) == 1 and tier_for(4) == "notable" and tier_for(7) == "notable" and tier_for(3) is None
    assert build_events(n4, [], NOW, pipeline._parse_iso)[0]["tier"] == "notable"
    assert build_events(detect_big_event_clusters(hormuz(7)), [], NOW, pipeline._parse_iso)[0]["tier"] == "notable"
    c8 = detect_big_event_clusters(hormuz(8))
    assert len(c8) == 1 and len(c8[0]["countries"]) == 8
    assert tier_for(8) == "big" and tier_for(11) == "big" and tier_for(12) == "major" and tier_for(7) == "notable"
    evs = build_events(detect_big_event_clusters(hormuz(12)), [], NOW, pipeline._parse_iso)
    assert evs[0]["tier"] == "major" and evs[0]["countriesCount"] == 12
    evs = build_events(detect_big_event_clusters(hormuz(11)), [], NOW, pipeline._parse_iso)
    assert evs[0]["tier"] == "big"


def test_countries_and_sources_are_counted_distinctly():
    # 同じ国の複数媒体は国数に1、媒体数には全部。同じ媒体名(大文字小文字違い)は1
    arts = hormuz(8, sources_per_country=3)
    arts.append(art(VARIANTS[0], "日本", source="日本-SRC0.EXAMPLE"))
    d = detect_big_event_clusters(arts)[0]
    assert len(d["countries"]) == 8
    assert d["sources_count"] == 24
    # 国数が足りなければ媒体が何十あっても大事件にならない
    assert detect_big_event_clusters(hormuz(3, sources_per_country=10)) == []


def test_only_top_articles_should_be_passed_but_cluster_ignores_missing_country():
    arts = hormuz(8)
    arts.append({"title": "x", "url": "https://x.example/1", "domain": "x", "ai_event_key": VARIANTS[0]})
    d = detect_big_event_clusters(arts)[0]
    assert len(d["countries"]) == 8


def test_place_is_majority_vote_and_falls_back_to_country():
    arts = hormuz(8)
    for a in arts[:5]:
        a["ai_place"] = "Strait of Hormuz"
    for a in arts[5:]:
        a["ai_place"] = "Tehran, Iran"
    assert detect_big_event_clusters(arts)[0]["place"] == "Strait of Hormuz"
    for a in arts:
        a["ai_place"] = ""
    assert detect_big_event_clusters(arts)[0]["place"] == "イラン"


def test_related_articles_prefer_one_per_country_max_10_and_english_candidates_first():
    arts = hormuz(12, sources_per_country=2)
    arts[0]["_hl"] = "ja"
    d = detect_big_event_clusters(arts)[0]
    assert len(d["related"]) == 10
    assert len({r["country"] for r in d["related"]}) == 10
    assert all(c.get("_hl", "").startswith("en") for c in d["candidates"])
    assert len(d["candidates"]) <= 5
    assert all(r["url"].startswith("https://") for r in d["related"])


def test_new_event_is_rising_and_has_stable_id_and_internal_fields_are_stripped():
    evs = build_events(detect_big_event_clusters(hormuz(9)), [], NOW, pipeline._parse_iso)
    e = evs[0]
    assert e["rising"] is True and e["_needs_summary"] and e["_needs_location"]
    assert e["id"].startswith("evt-")
    pub = public_event(e)
    assert not any(k.startswith("_") for k in pub)
    evs2 = build_events(detect_big_event_clusters(hormuz(9)), [], NOW, pipeline._parse_iso)
    assert evs2[0]["id"] == e["id"]


def prev_event(n, hours_ago, **over):
    base = {"id": "evt-prev1", "eventKey": VARIANTS[0], "title": "タンカー拿捕", "summary": "要約", "summaryIsHeadlineOnly": False,
            "location": {"lat": 26.5, "lng": 56.5, "name": "Strait of Hormuz"}, "countriesCount": n, "sourcesCount": 20,
            "countries": ["日本"], "tier": "big", "rising": False,
            "firstSeenAt": (NOW - timedelta(hours=30)).isoformat().replace("+00:00", "Z"),
            "lastSeenAt": (NOW - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z"), "articles": []}
    base.update(over)
    return base


def test_matching_previous_event_is_continued_and_rising_only_if_countries_grew():
    grew = build_events(detect_big_event_clusters(hormuz(12)), [prev_event(9, 2)], NOW, pipeline._parse_iso)
    e = grew[0]
    assert e["id"] == "evt-prev1" and e["rising"] is True
    assert e["title"] == "タンカー拿捕" and e["summary"] == "要約"
    assert not e["_needs_summary"] and not e["_needs_location"]
    assert e["firstSeenAt"].startswith("2026-12-06")   # 初出時刻は引き継ぐ
    assert e["lastSeenAt"].startswith("2026-12-07T12:00")
    same = build_events(detect_big_event_clusters(hormuz(9)), [prev_event(9, 2)], NOW, pipeline._parse_iso)[0]
    assert same["rising"] is False and same["tier"] == "big"
    fewer = build_events(detect_big_event_clusters(hormuz(8)), [prev_event(9, 2)], NOW, pipeline._parse_iso)[0]
    assert fewer["rising"] is False


def test_undetected_previous_event_kept_for_24h_then_dropped():
    other = [art("Nvidia CEO Jensen Huang ousted", c) for c in COUNTRIES[:9]]
    clusters = detect_big_event_clusters(other)
    kept = build_events(clusters, [prev_event(10, 23)], NOW, pipeline._parse_iso)
    ids = {e["id"] for e in kept}
    assert "evt-prev1" in ids and len(kept) == 2
    carried = next(e for e in kept if e["id"] == "evt-prev1")
    assert carried["rising"] is False and carried["countriesCount"] == 10
    dropped = build_events(clusters, [prev_event(10, 25)], NOW, pipeline._parse_iso)
    assert {e["id"] for e in dropped} != ids and all(e["id"] != "evt-prev1" for e in dropped)
    broken = build_events([], [prev_event(10, 1, lastSeenAt="garbage")], NOW, pipeline._parse_iso)
    assert broken == []


def test_events_sorted_by_tier_then_rising_then_countries():
    nv = [art("Nvidia CEO Jensen Huang ousted", c) for c in COUNTRIES[:9]]
    quake = [art("Earthquake hits northern Chile coast", c, place="Chile") for c in COUNTRIES[:5]]
    evs = build_events(detect_big_event_clusters(hormuz(12) + nv + quake), [prev_event(12, 2)], NOW, pipeline._parse_iso)
    # 段階が先: 特大(hormuz 12) → 大事件(nvidia 9) → 注目(地震 5)。段階の中では急上昇が先
    assert [e["tier"] for e in evs] == ["major", "big", "notable"]
    assert [e["rising"] for e in evs] == [False, True, True]
    assert evs[2]["eventKey"].startswith("Earthquake")


def test_rising_comes_first_within_the_same_tier():
    a = [art("Nvidia CEO Jensen Huang ousted", c) for c in COUNTRIES[:9]]
    b = [art("Tanker seized Strait of Hormuz", c) for c in COUNTRIES[:10]]
    prev = prev_event(10, 2)   # hormuz 10カ国は前回と同じ(急上昇ではない)
    evs = build_events(detect_big_event_clusters(a + b), [prev], NOW, pipeline._parse_iso)
    assert [e["tier"] for e in evs] == ["big", "big"]
    assert evs[0]["eventKey"].startswith("Nvidia") and evs[0]["rising"] is True


def test_kept_previous_event_gets_tier_from_current_thresholds():
    old = prev_event(10, 2, tier="major", countriesCount=5)
    kept = build_events([], [old], NOW, pipeline._parse_iso)[0]
    assert kept["tier"] == "notable"


# --- 論説・コラムの判定 ---
import pytest


@pytest.mark.parametrize("title,url,expected", [
    ("What Eisenkot's Government Must Do – as Long as It Lasts", "", True),
    ("Opinion: The tariffs will backfire", "", True),
    ("Analysis - Why the ceasefire may not hold", "", True),
    ("Editorial: A better path for the city", "", True),
    ("Is the housing bubble about to burst?", "", True),
    ("Gadi Eisenkot Says He Is Ready to Form New Government in Israel", "", False),
    ("Israeli military kills Hamas chief in Gaza", "", False),
    ("Tanker seized in Strait of Hormuz", "https://example.com/news/world/tanker-seized", False),
    ("Tanker seized", "https://example.com/opinion/tanker-seized", True),
    ("Tanker seized", "https://example.com/opinions/2026/12/tanker", True),
    ("Tanker seized", "https://www.example.com/commentary/x", True),
    ("Tanker seized", "https://example.com/blogs/live", True),
    ("Tanker seized", "https://news.google.com/rss/articles/CBMi/opinion", False),   # 中継URLは見ない
    ("社説: 防衛費の議論を深めよ", "", True),
    ("防衛費が過去最大に", "", False),
    ("", "", False),
])
def test_looks_like_opinion(title, url, expected):
    assert events.looks_like_opinion(title, url) is expected


def test_event_candidates_prefer_news_report_over_opinion_and_ai_flag():
    ops = art("Israel Eisenkot formed government", "イスラエル", title="What Eisenkot's Government Must Do – as Long as It Lasts")
    flagged = art("Israel Eisenkot formed government", "アメリカ", title="Eisenkot and the coalition")
    flagged["ai_is_opinion"] = True
    news = art("Israel Eisenkot formed government", "イギリス", title="Eisenkot sworn in as Israel's prime minister")
    arts = [ops, flagged, news, art("Israel Eisenkot formed government", "日本"), art("Israel Eisenkot formed government", "ドイツ")]
    d = detect_big_event_clusters(arts)[0]
    assert d["candidates"][0]["title"] != ops["title"] and not events.article_is_opinion(d["candidates"][0])
    assert d["candidates"][-1]["title"] in (ops["title"], flagged["title"])


def test_stored_event_with_opinion_representative_is_regenerated_only_if_a_news_article_exists():
    ev = {"id": "evt-x", "eventKey": "Israel Eisenkot formed government", "title": "エイゼンコット政権がすべきこと", "summary": "要約",
          "articles": [{"title": "x", "originalTitle": "What Eisenkot's Government Must Do – as Long as It Lasts", "url": "https://a.example/1"},
                       {"title": "y", "originalTitle": "Eisenkot sworn in as prime minister", "url": "https://a.example/2"}]}
    assert events.event_rep_is_opinion(ev) is True
    only_op = {**ev, "articles": ev["articles"][:1]}
    assert events.event_rep_is_opinion(only_op) is False
    assert events.event_rep_is_opinion({**ev, "articles": [ev["articles"][1], ev["articles"][0]]}) is False


def test_build_events_flags_regeneration_when_prev_rep_was_opinion():
    key = "Israel Eisenkot formed government"
    news = [art(key, c, title=f"Eisenkot forms government ({c})") for c in COUNTRIES[:5]]
    prev = {"id": "evt-op", "eventKey": key, "title": "エイゼンコット政権がすべきこと", "summary": "要約", "summaryIsHeadlineOnly": False,
            "location": {"lat": 1, "lng": 2, "name": "Israel"}, "countriesCount": 5, "countries": ["日本"], "tier": "notable",
            "firstSeenAt": "2026-12-07T04:00:00Z", "lastSeenAt": "2026-12-07T10:00:00Z",
            "articles": [{"title": "t", "originalTitle": "What Eisenkot's Government Must Do – as Long as It Lasts", "url": "https://a.example/1"},
                         {"title": "u", "originalTitle": "Eisenkot sworn in", "url": "https://a.example/2"}]}
    ev = build_events(detect_big_event_clusters(news), [prev], NOW, pipeline._parse_iso)[0]
    assert ev["id"] == "evt-op" and ev["_needs_summary"] is True
    fine = {**prev, "articles": list(reversed(prev["articles"]))}
    ev2 = build_events(detect_big_event_clusters(news), [fine], NOW, pipeline._parse_iso)[0]
    assert ev2["_needs_summary"] is False


# ---------------------------------------------------------------------------
# 同じ話の大事件の統合(2026-12-07: エイゼンコット氏の組閣が3件に割れた)
# ---------------------------------------------------------------------------
def _evt(id_, key, countries, entities=(), first="2026-12-07T05:00:00Z", place="Israel", sources=None, title="題"):
    return {
        "id": id_, "eventKey": key, "title": title, "summary": "要約", "summaryIsHeadlineOnly": False,
        "location": {"lat": 1.0, "lng": 2.0, "name": place}, "countriesCount": len(countries),
        "sourcesCount": sources or len(countries), "countries": list(countries), "tier": tier_for(len(countries)),
        "rising": False, "firstSeenAt": first, "lastSeenAt": first, "keyEntities": list(entities),
        "articles": [{"title": "t", "originalTitle": "t", "url": f"https://x.example/{id_}/{c}", "sourceName": f"{id_}-{c}",
                      "country": c} for c in countries],
    }


def test_eisenkot_events_merge_into_one():
    a = _evt("evt-a", "Eisenkot formed Israeli government",
             ["サウジアラビア", "ポルトガル", "イスラエル", "スリランカ", "日本", "ブラジル", "インド", "スイス", "オランダ",
              "イタリア", "スウェーデン"], first="2026-12-07T04:16:10Z")   # 旧データはkeyEntitiesなし
    b = _evt("evt-b", "Eisenkot announces emergency minority government in Israel",
             ["イタリア", "スリランカ", "サウジアラビア", "ドイツ"], ["eisenkot"])
    c = _evt("evt-c", "Eisenkot can form government ousting Netanyahu",
             ["イギリス", "ブラジル", "イスラエル", "オランダ"], ["eisenkot", "netanyahu"])
    merged = events.merge_similar_events([b, c, a])
    assert len(merged) == 1
    m = merged[0]
    assert m["id"] == "evt-a" and m["title"] == "題" and m["firstSeenAt"] == "2026-12-07T04:16:10Z"
    assert set(m["countries"]) == set(a["countries"]) | set(b["countries"]) | set(c["countries"])
    assert m["countriesCount"] == len(m["countries"]) == 13 and m["tier"] == "major"
    assert m["sourcesCount"] >= m["countriesCount"]
    urls = [x["url"] for x in m["articles"]]
    assert len(urls) == len(set(urls)) and urls[0] == a["articles"][0]["url"]
    assert set(m["keyEntities"]) == {"eisenkot", "netanyahu"}


def test_build_events_merges_new_clusters_into_previous_and_cleans_published_data():
    prev = [_evt("evt-a", "Eisenkot formed Israeli government", ["日本", "インド", "ブラジル", "スイス", "オランダ"],
                 first="2026-12-07T04:00:00Z"),
            _evt("evt-b", "Eisenkot announces emergency minority government in Israel",
                 ["イタリア", "ドイツ", "スリランカ", "サウジアラビア"], ["eisenkot"])]
    # 前回の2件が(今回再検出されなくても)統合される
    out = build_events([], prev, NOW, pipeline._parse_iso)
    assert len(out) == 1 and out[0]["id"] == "evt-a" and out[0]["countriesCount"] == 9
    # 新しい別クラスタも前回の件に吸収される
    arts = [art("Eisenkot can form government ousting Netanyahu", c, place="Israel")
            for c in ["イギリス", "日本", "フランス", "中国"]]
    out = build_events(detect_big_event_clusters(arts), prev[:1], NOW, pipeline._parse_iso)
    assert len(out) == 1 and out[0]["id"] == "evt-a"
    assert {"イギリス", "フランス", "中国", "インド"} <= set(out[0]["countries"])


def test_same_country_different_entities_stay_separate():
    quake = _evt("evt-q", "Earthquake hits Turkey", ["日本", "ドイツ", "フランス", "イギリス"], place="Turkey")
    vote = _evt("evt-v", "Turkey election", ["アメリカ", "インド", "ブラジル", "イタリア"], place="Turkey")
    assert len(events.merge_similar_events([quake, vote])) == 2
    # 同じ「Turkey」でも固有名詞が別なら別の話
    q2 = _evt("evt-q2", "Erdogan hosts summit in Turkey", ["日本", "ドイツ", "フランス", "イギリス"], ["erdogan"], place="Turkey")
    q3 = _evt("evt-q3", "Istanbul flood kills dozens in Turkey", ["日本", "ドイツ", "フランス", "イギリス"], ["istanbul"], place="Turkey")
    assert len(events.merge_similar_events([q2, q3])) == 2


def test_unrelated_stories_sharing_only_a_country_stay_separate():
    a = _evt("evt-1", "Hormuz tanker seized by Iran", ["日本", "ドイツ", "フランス", "イギリス"], ["hormuz"], place="Iran")
    b = _evt("evt-2", "Tehran protests over fuel prices in Iran", ["アメリカ", "インド", "ブラジル", "イタリア"], ["tehran"], place="Iran")
    assert len(events.merge_similar_events([a, b])) == 2


def test_very_common_entity_does_not_merge():
    evs = [_evt(f"evt-{i}", f"Trump story number {i} in America", [f"国{i}a", f"国{i}b", f"国{i}c", f"国{i}d"], ["trump"],
                place="United States") for i in range(6)]
    assert len(events.merge_similar_events(evs)) == 6
