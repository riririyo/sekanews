# -*- coding: utf-8 -*-
"""見出しの校閲、固有名詞の表記、「歴史上の今日」の除外、書くモデルの優先。"""
import pytest

import ai_client
import junk
import pipeline
from jatext import fix_names, name_hints


class Client:
    def __init__(self, results=None, fail=False):
        self.results, self.fail, self.calls, self.kw = results or [], fail, [], []

    def chat_json(self, system, user, **kw):
        self.calls.append((system, user))
        self.kw.append(kw)
        if self.fail:
            raise RuntimeError("down")
        return {"results": self.results}


def record(title="スイス航空機、機内異臭でジュネーブ発着", **kw):
    return {"original": "Odore insolito a bordo, aereo Swiss costretto a tornare a Zurigo", "title": title,
            "excerpt": "Il volo è tornato a Zurigo.", "source": "x", **kw}


def test_wrong_title_is_corrected_and_marked():
    client = Client([{"index": 0, "ok": False, "title_ja": "スイス機、機内の異臭でチューリヒへ引き返す"}])
    r = record()
    pipeline.verify_titles([r], client)
    assert r["title"] == "スイス機、機内の異臭でチューリヒへ引き返す" and r["verified"]
    system, user = client.calls[0]
    assert "tornare a Zurigo" in user and "Il volo" in user and "Zurich=チューリヒ" in system
    assert client.kw[0]["role"] == "write"


@pytest.mark.parametrize("client", [Client(fail=True), Client([{"index": 0, "ok": False, "title_ja": "Swiss plane"}])])
def test_unverified_keeps_title_and_warns(client, capsys):
    r = record()
    pipeline.verify_titles([r], client)
    assert r["title"] == "スイス航空機、機内異臭でジュネーブ発着" and not r.get("verified")
    assert "校閲できなかった見出し: 1件" in capsys.readouterr().out


def test_existing_pins_are_verified_once_with_a_cap(monkeypatch):
    monkeypatch.setattr(pipeline, "VERIFY_OLD_MAX_PER_RUN", 2)
    items = [{"title": f"見出し{i}です、テスト", "originalTitle": f"t{i}", "firstSeenAt": f"2026-12-0{i + 1}T00:00:00Z"}
             for i in range(3)]
    client = Client([{"index": 0, "ok": True}, {"index": 1, "ok": True}])
    pipeline.verify_existing(items, [], client)
    assert [bool(i.get("titleVerified")) for i in items] == [False, True, True]
    client.results = [{"index": 0, "ok": True}]
    pipeline.verify_existing(items, [], client)
    pipeline.verify_existing(items, [], client)
    assert all(i["titleVerified"] for i in items) and len(client.calls) == 2


def test_names():
    assert fix_names("海ファでクリムリン声明") == "ハイファでクレムリン声明"
    assert fix_names("El Niñoが発達、Haifaで大雨") == "エルニーニョが発達、ハイファで大雨"
    assert fix_names("映画「The Trump Story」公開") == "映画「The Trump Story」公開"
    assert fix_names("Haifa port reopens") == "Haifa port reopens"
    assert "Haifa=ハイファ" in name_hints("Fire in Haifa") and name_hints("Fire in Paris") == ""


@pytest.mark.parametrize("title", [
    "Today in History: Nicholas Opiyo Arrested in Kampala", "On this day in 1969, man walked on the Moon",
    "Un día como hoy: cayó el muro", "Ce jour-là : la chute du mur", "今日は何の日 12月23日",
    "历史上的今天", "Efemérides del 23 de diciembre", "Этот день в истории"])
def test_history_items_are_junk(title):
    assert junk.is_junk(title)


@pytest.mark.parametrize("title", ["Police arrest suspect on this day of protests", "History museum opens today in Paris",
                                   "Ce jour férié sera travaillé"])
def test_current_news_is_not_junk(title):
    assert not junk.is_junk(title)


def test_writer_model_preferred_for_writing_and_spared_for_bulk(monkeypatch):
    providers = [{"name": "groq", "base_url": "u", "key_env": "K",
                  "models": ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]}]
    client = ai_client.AIClient(providers, environ={"K": "k"})
    slots = client.available_slots()
    waits = {"openai/gpt-oss-20b": 0, "openai/gpt-oss-120b": 20}
    monkeypatch.setattr(client, "_wait_needed", lambda s, need: waits[s["model"]])
    assert client._pick(slots, 1, "write")["model"] == "openai/gpt-oss-120b"
    waits["openai/gpt-oss-120b"] = 60
    assert client._pick(slots, 1, "write")["model"] == "openai/gpt-oss-20b"
    waits["openai/gpt-oss-120b"] = 0
    assert client._pick(slots[::-1], 1, "bulk")["model"] == "openai/gpt-oss-20b"
