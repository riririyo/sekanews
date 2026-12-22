# -*- coding: utf-8 -*-
"""ローカル枠の選抜: 日本で報じられた出来事の除外・大事件に含まれる記事の除外・国別上限・仕分け枠の配分。"""
import random

import pipeline
from pipeline import (country_pin_limit, is_pin_candidate, select_local_pins, select_triage_candidates,
                      count_pins_by_country)
import events as ev_mod


def cand(i, country="ブラジル", score=3, key=None, japan=False, genre="暮らし", place="Recife, Brazil", title=None):
    return {
        "title": title or f"unique headline number {i} about {country} {random.random()}",
        "url": f"https://news.example/{country}/{i}", "domain": "x.example",
        "ai_event_key": key if key is not None else f"distinct event {country} item{i} thing{i * 7}",
        "ai_country": country, "ai_place": place, "ai_genre": genre, "ai_score": score,
        "_japan": japan, "_source_type": "local",
    }


def run(triaged, event_urls=(), event_keys=(), japan_keys=(), existing=None, new_count=14):
    return select_local_pins(
        triaged, set(event_urls), [ev_mod.key_tokens(k) for k in event_keys],
        [ev_mod.key_tokens(k) for k in japan_keys], existing or {}, new_count=new_count)


def test_country_limits_from_config_values():
    assert country_pin_limit("ブラジル") == 15   # 300 * 5%
    assert country_pin_limit("日本") == 10
    assert pipeline.MAX_PINS_TOTAL == 300 and pipeline.NEW_PINS_PER_RUN == 30


def test_selects_new_pins_per_run_by_score():
    arts = [cand(i, country=f"国{i % 20}", score=1 + i % 5) for i in range(100)]
    picked = run(arts, new_count=14)
    assert len(picked) == 14
    assert all(a["ai_score"] == 5 for a in picked)   # 5点が20件あるので全部5点


def test_low_score_and_missing_place_and_bad_genre_are_not_candidates():
    assert not is_pin_candidate(cand(1, score=1))
    assert not is_pin_candidate(cand(2, place=""))
    assert not is_pin_candidate(cand(3, genre="除外"))
    bad = cand(4)
    bad["title"] = "遺体画像が拡散"   # SENSITIVE_KEYWORDS
    assert not is_pin_candidate(bad)
    assert is_pin_candidate(cand(5))


def test_events_reported_in_japan_are_excluded_but_japan_feed_items_are_kept():
    brazil_same = cand(1, key="Capybara bakery bread Nairobi hit")
    brazil_other = cand(2)
    japan_item = cand(3, score=5, country="日本", japan=True, key="Capybara bakery bread Nairobi hit", place="Tokyo, Japan")
    picked = run([brazil_same, brazil_other, japan_item], japan_keys=["Capybara bread bakery Nairobi hit"])
    urls = {a["url"] for a in picked}
    assert brazil_same["url"] not in urls                 # 日本で既に報じられている出来事は外す
    assert brazil_other["url"] in urls
    assert japan_item["url"] in urls                      # 日本国内のローカルニュース自体は可


def test_articles_in_big_events_are_excluded_by_url_and_by_key():
    by_url = cand(1)
    by_key = cand(2, key="Iran seizes tanker Strait of Hormuz")
    free = cand(3)
    picked = run([by_url, by_key, free], event_urls=[by_url["url"]], event_keys=["Tanker seized Strait of Hormuz"])
    assert [a["url"] for a in picked] == [free["url"]]


def test_per_country_cap_5_percent_counts_existing_pins():
    arts = [cand(i, country="ブラジル", score=5) for i in range(40)] + [cand(100 + i, country="チリ", score=2, place="Valparaiso, Chile") for i in range(40)]
    picked = run(arts, existing={"ブラジル": 12}, new_count=30)
    by_country = {}
    for a in picked:
        by_country[a["ai_country"]] = by_country.get(a["ai_country"], 0) + 1
    assert by_country["ブラジル"] == 3          # 上限15 - 既存12
    assert by_country["チリ"] == 15             # 高得点の国が埋まったら次へ。チリも上限15
    assert len(picked) == 18


def test_japan_cap_is_10_total_including_existing():
    arts = [cand(i, country="日本", score=5, japan=False, place="Sapporo, Japan") for i in range(30)] + [cand(100 + i, country="ケニア", score=1 + 1, place="Nairobi, Kenya") for i in range(30)]
    picked = run(arts, existing={"日本": 7}, new_count=14)
    assert sum(1 for a in picked if a["ai_country"] == "日本") == 3
    picked = run(arts, existing={}, new_count=14)
    assert sum(1 for a in picked if a["ai_country"] == "日本") == 10


def test_ties_spread_across_countries():
    arts = []
    for c in ["A国", "B国", "C国", "D国"]:
        arts += [cand(i + hash(c) % 1000 * 100, country=c, score=4) for i in range(10)]
    picked = run(arts, new_count=8)
    counts = {}
    for a in picked:
        counts[a["ai_country"]] = counts.get(a["ai_country"], 0) + 1
    assert sorted(counts.values()) == [2, 2, 2, 2]


def test_similar_titles_are_deduplicated():
    a = cand(1, title="Giraffe wanders into shopping street in Nairobi")
    b = cand(2, title="Giraffe wanders into shopping street in Nairobi!")
    assert len(run([a, b])) == 1


def test_count_pins_by_country_ignores_sponsors():
    items = [{"country": "日本"}, {"country": "日本"}, {"country": "ケニア"}, {"country": "日本", "isSponsored": True}]
    assert count_pins_by_country(items) == {"日本": 2, "ケニア": 1}


def mk(source, country, rank, i):
    return {"title": f"{country} {source} {rank} {i}", "url": f"https://x.example/{source}/{country}/{rank}/{i}",
            "_source_type": source, "_country_label": country, "_feed_country": country, "_rank": rank}


def test_triage_budget_top_first_five_per_country_and_balanced_locals(monkeypatch):
    random.seed(1)
    countries = [f"国{i}" for i in range(60)]
    arts = [mk("top", c, r, 0) for c in countries for r in range(20)]            # 各国20件(先頭5件だけ対象)
    arts += [mk("local", "日本", 0, i) for i in range(300)]                          # 日本のローカルだけ大量
    arts += [mk("local", "ケニア", 0, i) for i in range(10)]
    picked = select_triage_candidates(arts, max_total=100)
    assert len(picked) == 100
    tops = [a for a in picked if a["_source_type"] == "top"]
    n_top = int(100 * pipeline.TRIAGE_TOP_SHARE)
    assert len(tops) == n_top == 60                                                # 100 * 0.6
    assert all(a["_rank"] < 5 for a in tops)
    assert len({a["_country_label"] for a in tops}) == n_top                       # 60カ国から均等に1件ずつ
    locals_ = [a for a in picked if a["_source_type"] != "top"]
    assert sum(1 for a in locals_ if a["_country_label"] == "ケニア") == 10        # 少ない国も均等枠で全部残る
    # 全体の上限
    assert len(select_triage_candidates(arts)) <= pipeline.MAX_TRIAGE_PER_RUN == 250


def test_triage_leftover_goes_to_other_group_when_one_is_short():
    arts = [mk("top", f"国{i}", 0, 0) for i in range(5)] + [mk("local", "日本", 0, i) for i in range(50)]
    picked = select_triage_candidates(arts, max_total=40)
    assert len(picked) == 40 and sum(1 for a in picked if a["_source_type"] == "top") == 5


def test_japanese_domestic_items_need_a_top_score_and_are_capped_at_two():
    domestic = [cand(i, country="日本", score=5, japan=True, place="Sapporo, Japan") for i in range(10)]
    ordinary = [cand(50 + i, country="日本", score=4, japan=True, place="Kagoshima, Japan") for i in range(10)]
    abroad = [cand(100 + i, country=f"国{i}", score=3) for i in range(10)]
    picked = run(domestic + ordinary + abroad, new_count=30)
    mine = [a for a in picked if a["ai_country"] == "日本"]
    assert len(mine) == 2 and all(a["ai_score"] == 5 for a in mine)
    assert len(picked) == 12
    # 枠が少ないときは、減点されるので海外の話が先
    assert run([domestic[0], cand(200, score=5)], new_count=1)[0]["ai_country"] == "ブラジル"
