# -*- coding: utf-8 -*-
"""言語違いの同じ話が2つのピンにならないこと(2026-12-07 本番: リヴィウのドローン被害とハマス幹部殺害が2本ずつ出ていた)。"""
import pipeline
import events as ev_mod
from pipeline import dedupe_same_story, dedupe_items_same_story, select_local_pins


def c(key, country, score=4, hl="en", i=0, source="local", title=None):
    return {"title": title or f"{key} {i}", "url": f"https://news.example/{abs(hash((key, i, country)))}", "domain": "x.example",
            "ai_event_key": key, "ai_country": country, "ai_place": "Somewhere", "ai_genre": "事件・事故", "ai_score": score,
            "_hl": hl, "_japan": False, "_source_type": source}


LVIV_A = "Russian drone debris damages building in Lviv"
LVIV_B = "Shahed missile hits building in Lviv"
HAMAS_A = "Israel says killed Hamas air force leader"
HAMAS_B = "Israeli military kills Hamas chief in Gaza"


def test_same_story_detects_production_duplicates():
    sig = ev_mod.story_signature
    assert ev_mod.same_story(sig(LVIV_A, "ウクライナ"), sig(LVIV_B, "ウクライナ"))
    assert ev_mod.same_story(sig(HAMAS_A, "イスラエル"), sig(HAMAS_B, "イスラエル"))


def test_same_story_keeps_different_stories_apart():
    sig = ev_mod.story_signature
    assert not ev_mod.same_story(sig(LVIV_A, "ウクライナ"), sig("Lviv opens new tram line", "ウクライナ"))
    assert not ev_mod.same_story(sig(LVIV_A, "ウクライナ"), sig(LVIV_B, "ポーランド"))        # 国が違う
    assert not ev_mod.same_story(sig("Heavy rain floods Lagos streets", "ナイジェリア"), sig("Heavy rain floods Abuja streets", "ナイジェリア"))
    assert not ev_mod.same_story(sig("Trump signs tariff order", "アメリカ"), sig("Trump signs health bill", "アメリカ"),
                                 ev_mod.build_entity_freq([sig(f"Trump does thing{i} number{i}", "アメリカ") for i in range(6)]))


def test_candidates_dedupe_keeps_the_higher_scored_one():
    a, b = c(LVIV_A, "ウクライナ", score=3, hl="uk"), c(LVIV_B, "ウクライナ", score=5, hl="en")
    other = c("Giraffe wanders into Nairobi market", "ケニア")
    kept = dedupe_same_story([a, b, other])
    assert b in kept and a not in kept and other in kept


def test_candidates_dedupe_prefers_english_feed_on_tie():
    a, b = c(HAMAS_A, "イスラエル", hl="he"), c(HAMAS_B, "イスラエル", hl="en")
    assert dedupe_same_story([a, b]) == [b]


def test_candidate_matching_an_existing_pin_is_dropped():
    new = c(LVIV_B, "ウクライナ", score=5)
    kept = dedupe_same_story([new], existing_stories=[(LVIV_A, "ウクライナ")])
    assert kept == []
    picked = select_local_pins([new, c("Giraffe wanders into Nairobi market", "ケニア")], set(), [], [], {},
                               existing_stories=[(LVIV_A, "ウクライナ")])
    assert [p["ai_country"] for p in picked] == ["ケニア"]


def item(key, country, score=4, body=True, i=0, title="t"):
    return {"id": i, "eventKey": key, "country": country, "score": score, "aiSummaryIsHeadlineOnly": not body,
            "aiSummary": "要約" if body else "", "title": title, "url": f"https://e.example/{i}"}


def test_merge_pass_removes_duplicate_pins_and_keeps_the_one_with_a_body_summary():
    items = [item(LVIV_A, "ウクライナ", body=False, i=1), item(LVIV_B, "ウクライナ", body=True, i=2),
             item(HAMAS_A, "イスラエル", score=4, body=True, i=3), item(HAMAS_B, "イスラエル", score=5, body=True, i=4),
             item("Giraffe wanders into Nairobi market", "ケニア", i=5), item("", "日本", i=6), item("", "日本", i=7)]
    out = dedupe_items_same_story(items)
    ids = [it["id"] for it in out]
    assert ids == [2, 4, 5, 6, 7]   # 並び順は保つ。keyが空のピンは対象外
