# -*- coding: utf-8 -*-
"""2回目の本番実行で見つかった不具合の再現テスト。"""

from datetime import datetime, timedelta, timezone

import config
import junk
import pipeline
from jatext import mixed_script_words, restore_latin_words


class Client:
    def __init__(self, repair=None, fail=False):
        self.prompts, self.repair, self.fail = [], repair, fail

    def chat_json(self, system, user, **kw):
        self.prompts.append(system)
        if "表記を直して" in system:
            return {"results": [{"index": 0, "title_ja": self.repair}] if self.repair else []}
        if "本文(先頭部分)" in system:
            if self.fail:
                raise ValueError("壊れた応答")
            return {"title_ja": "バルパラísoで事件", "summary_ja": "事件が起きた。", "place_ja": "バルパラíso"}
        return {"results": [{"index": 0, "title_ja": "見出しの訳", "summary_ja": "事実の一文。推測の二文目とみられる。"}]}


def entry(**kw):
    return {"title": "Muerte en Valparaíso", "domain": "x", "body": "本文" * 200, **kw}


def test_slow_run_still_summarizes_from_body(monkeypatch):
    """取得と仕分けで14分半かかった本番の回。以前は本文要約が黙って全部飛ばされた。"""
    monkeypatch.setattr(pipeline, "_RUN_STARTED", pipeline.time.monotonic() - 14.6 * 60)
    out = pipeline.summarize_entries([entry()], Client(repair="バルパライソで事件"))
    assert out[0]["headline_only"] is False


def test_fallback_reason_is_logged(monkeypatch, capsys):
    monkeypatch.setattr(pipeline, "_RUN_STARTED", pipeline.time.monotonic() - config.RUN_SOFT_DEADLINE_SEC - 1)
    out = pipeline.summarize_entries([entry()], Client())
    assert out[0]["headline_only"] is True
    assert "[WARN] 本文要約を1件飛ばします" in capsys.readouterr().out
    monkeypatch.setattr(pipeline, "_RUN_STARTED", None)
    pipeline.summarize_entries([entry()], Client(fail=True))
    assert "壊れた応答" in capsys.readouterr().out


def test_headline_summary_is_one_sentence():
    out = pipeline.summarize_entries([entry(body="")], Client())
    assert out[0]["summary_ja"] == "事実の一文。"


def test_prompts_require_katakana_and_plain_style():
    body, _ = pipeline._build_body_summary_prompt(entry())
    head, _ = pipeline._build_headline_summary_prompt([entry()])
    assert pipeline.NAME_RULE in body and pipeline.NAME_RULE in head
    assert "言い切る" in body and "1文だけ" in head


def test_mixed_script_detection():
    for bad in ("バルパラíso刑務所", "バルパラiso", "Córdoバ", "モスкバ"):
        assert mixed_script_words(bad), bad
    for ok in ("iPhoneケース", "Tシャツ", "eスポーツ", "Googleマップ", "Beyoncéが歌う", "100キロkm圏", "NATOがん"):
        assert not mixed_script_words(ok), ok
    assert restore_latin_words("バルパラíso刑務所", "cárcel de Valparaíso") == "Valparaíso刑務所"


def test_mixed_script_is_retried_once_then_restored():
    client = Client(repair="バルパライソで事件")
    out = pipeline.summarize_entries([entry()], client)
    assert out[0]["title_ja"] == "バルパライソで事件" and out[0]["place_ja"] == ""
    assert sum("表記を直して" in p for p in client.prompts) == 1
    out = pipeline.summarize_entries([entry()], Client(repair="バルパラíso"))
    assert out[0]["title_ja"] == "Valparaísoで事件"


def test_junk_items():
    assert junk.is_junk("Licensable picture: Sri Lankan Dilshan is run out", "Reuters Connect")
    assert junk.is_junk("Sri Lanka: Cyclone Ditwah: Assessment Report", "ReliefWeb")
    assert junk.is_junk("Pictures of the week", "Reuters")
    assert junk.is_junk("In pictures: floods", "BBC")
    assert junk.is_junk("x", "", "https://www.reutersconnect.com/item/1")
    assert not junk.is_junk("Getty Images wins court case over AI", "Reuters")
    assert not junk.is_junk("Police release photos of suspect", "BBC")


def test_old_and_junk_are_dropped_at_collection_and_from_previous():
    now = datetime.now(timezone.utc)
    old = (now - timedelta(hours=config.ITEM_MAX_AGE_HOURS + 1)).isoformat()
    new = now.isoformat()
    articles = [{"title": "a", "url": "u1", "published_at": old},
                {"title": "b", "url": "u2", "published_at": new, "domain": "Reuters Connect"},
                {"title": "c", "url": "u3", "published_at": new},
                {"title": "d", "url": "u4", "published_at": None}]
    out = []
    assert pipeline._add_new_articles(out, set(), articles, "local") == 2
    assert [a["url"] for a in out] == ["u3", "u4"]
    base = {"category": "暮らし", "firstSeenAt": new}
    kept, expired, purged, _ = pipeline.prepare_previous_items(
        [{**base, "title": "a", "publishedAt": old},
         {**base, "title": "b", "sourceName": "ReliefWeb", "publishedAt": new},
         {**base, "title": "c", "publishedAt": new}], None, now)
    assert [i["title"] for i in kept] == ["c"] and (expired, purged) == (1, 1)
