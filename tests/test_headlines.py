# -*- coding: utf-8 -*-
"""見出しを短く保つ仕組み: 末尾の媒体名の掃除、長すぎる見出しの1回だけの書き直し、地図に残った記事の少しずつの修復。"""
import pipeline
from jatext import clean_headline

import pytest


@pytest.mark.parametrize("title,source,want", [
    ("テキサスの運河床で救出された犬（upi.com）", "upi.com", "テキサスの運河床で救出された犬"),
    ("グアテマラが戒厳令を延長（El Nuevo Día）", "El Nuevo Día", "グアテマラが戒厳令を延長"),
    ("コロンビア西部で虐殺、8人死亡（媒体: CNN）", "CNN", "コロンビア西部で虐殺、8人死亡"),
    ("UAEでトラックがバスに衝突（The Times of India）", "The Times of India", "UAEでトラックがバスに衝突"),
    ("メトロケーブルが営業再開 | エル・コロンビアーノ", "El Colombiano", "メトロケーブルが営業再開"),
    ("ザポリージャで負傷者が出る — オンライン", "NV", "ザポリージャで負傷者が出る"),
    ("見てください：タイで行方不明のカピバラを回収", "x", "タイで行方不明のカピバラを回収"),
    # 意味のある括弧・区切りは残す
    ("交通事故で14人死亡（公式）", "Abidjan.net News", "交通事故で14人死亡（公式）"),
    ("歌手のAさん死去（79歳）", "BBC", "歌手のAさん死去（79歳）"),
    ("サッカー決勝はPK戦で決着 — 3人が退場", "ESPN", "サッカー決勝はPK戦で決着 — 3人が退場"),
])
def test_clean_headline(title, source, want):
    assert clean_headline(title, source) == want


class Client:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def chat_json(self, system_prompt, user_prompt, **kw):
        self.calls.append((system_prompt, user_prompt))
        return {"results": [{"index": 0, "title_ja": self.answer}]}


LONG = "ロシア軍がウクライナ南部の都市を夜通し攻撃し、橋が崩れ落ちて複数の死傷者が出ていると当局が発表した"


def test_overlong_title_is_rewritten_once_and_never_cut():
    client = Client("露軍がザポリージャ攻撃、橋崩落で3人死亡")
    entries = [{"title": "orig", "title_ja": LONG, "domain": "x"}]
    pipeline._tidy_titles(entries, client)
    assert entries[0]["title_ja"] == "露軍がザポリージャ攻撃、橋崩落で3人死亡" and len(client.calls) == 1
    worse = Client(LONG + "という")     # 短くならない答えは使わず、途中で切ることもしない
    entries = [{"title": "orig", "title_ja": LONG, "domain": "x"}]
    pipeline._tidy_titles(entries, worse)
    assert entries[0]["title_ja"] == LONG and len(worse.calls) == 1


def test_existing_items_are_cleaned_for_free_and_long_ones_shortened_with_a_retry_limit():
    items = [{"title": "犬を救出（upi.com）のニュース（upi.com）", "originalTitle": "dog", "sourceName": "upi.com"},
             {"title": LONG, "originalTitle": "long", "sourceName": "x"}]
    client = Client(LONG + "よ")
    assert pipeline.shorten_item_titles(items, client) == 0
    assert items[0]["title"] == "犬を救出（upi.com）のニュース" and items[1]["titleTries"] == 1
    pipeline.shorten_item_titles(items, client)
    pipeline.shorten_item_titles(items, client)
    assert len(client.calls) == pipeline.TITLE_SHORTEN_MAX_TRIES and items[1]["title"] == LONG
