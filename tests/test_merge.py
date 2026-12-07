# -*- coding: utf-8 -*-
"""merge_with_previous: 旧ジャンルの付け替え(爆笑/コミカル/驚き→珍ニュース)・期限切れ・未知ジャンルの破棄。"""
from datetime import datetime, timedelta, timezone

import pipeline
from config import GENRE_COLORS

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


TITLES = ["札幌で雪まつりの準備が始まる", "ナイロビの商店街にキリンが迷い込む", "リオの海岸でイルカの群れが目撃される",
          "ベルリンの動物園でパンダの赤ちゃん誕生", "ケープタウン沖でペンギンが港を散歩", "メルボルンの図書館が深夜開館を開始",
          "バンクーバーの橋で大規模なイルミネーション点灯", "ドバイの砂漠で珍しい大雨"]


def iso(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")


def item(i, category, hours_ago=1, title=None, **extra):
    d = {"id": i, "category": category, "title": title or TITLES[i % len(TITLES)],
         "url": f"https://example.com/{i}", "color": "#000000", "firstSeenAt": iso(hours_ago),
         "location": {"lat": 1, "lng": 2, "name": "x"}, "country": "ブラジル"}
    d.update(extra)
    return d


def test_old_genres_are_migrated_not_purged():
    prev = [item(1, "爆笑"), item(2, "コミカル"), item(3, "驚き"), item(4, "ほっこり"), item(5, "動物")]
    merged = pipeline.merge_with_previous([], prev, iso(2), NOW)
    by_id = {m["id"]: m for m in merged}
    assert set(by_id) == {1, 2, 3, 4, 5}
    for i in (1, 2, 3):
        assert by_id[i]["category"] == "珍ニュース"
        assert by_id[i]["color"] == GENRE_COLORS["珍ニュース"]
    assert by_id[4]["category"] == "ほっこり" and by_id[5]["category"] == "動物"


def test_unknown_old_genres_are_still_purged_and_new_genres_kept():
    prev = [item(1, "エンタメ"), item(2, "政治"), item(3, "事件・事故")]
    merged = pipeline.merge_with_previous([], prev, iso(2), NOW)
    assert {m["id"] for m in merged} == {2, 3}


def test_expiry_is_48_hours_and_migration_is_idempotent():
    assert pipeline.ITEM_MAX_AGE_HOURS == 48
    prev = [item(1, "爆笑", hours_ago=47), item(2, "爆笑", hours_ago=49)]
    kept, expired, purged, migrated = pipeline.prepare_previous_items(prev, iso(2), NOW)
    assert [k["id"] for k in kept] == [1] and expired == 1 and migrated == 2 and purged == 0
    again, expired2, _, migrated2 = pipeline.prepare_previous_items(kept, iso(2), NOW)
    assert [k["id"] for k in again] == [1] and expired2 == 0 and migrated2 == 0


def test_new_item_replaces_same_url_and_missing_fields_are_filled():
    new = [item(10, "政治", hours_ago=0, url="https://example.com/1", title="全く違う新規の見出し")]
    prev = [item(1, "爆笑"), item(2, "動物")]
    merged = pipeline.merge_with_previous(new, prev, iso(2), NOW)
    assert {m["id"] for m in merged} == {10, 2}
    old = next(m for m in merged if m["id"] == 2)
    assert old["aiSummaryIsHeadlineOnly"] is True and old["originalTitle"] == old["title"] and old["score"] == 3


def test_load_previous_data_reads_events_and_drops_sponsors(tmp_path, monkeypatch):
    import json
    f = tmp_path / "news_data.json"
    f.write_text(json.dumps({"generated_at": iso(1), "items": [item(1, "政治"), item(2, "PR", isSponsored=True)],
                             "events": [{"id": "evt-1"}, "bad"]}), encoding="utf-8")
    monkeypatch.setattr(pipeline, "OUTPUT_FILE", str(f))
    items, gen, events = pipeline.load_previous_data()
    assert [i["id"] for i in items] == [1] and gen == iso(1) and events == [{"id": "evt-1"}]
    f.write_text("{not json", encoding="utf-8")
    assert pipeline.load_previous_data() == ([], None, [])
    monkeypatch.setattr(pipeline, "OUTPUT_FILE", str(tmp_path / "missing.json"))
    assert pipeline.load_previous_data() == ([], None, [])
