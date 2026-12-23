# -*- coding: utf-8 -*-
"""場所の整合: 本文から分かった場所の反映と、国レベルの座標に街の placeJa が付いたピンの修復。"""
import pipeline

PLACES = {
    "united states": (39.78, -100.44, "country", 0.9, "United States", "United States"),
    "brazil": (-10.3, -53.2, "country", 0.9, "Brazil", "Brazil"),
    "são paulo, brazil": (-23.55, -46.63, "municipality", 0.82, "São Paulo", "Brazil"),
    "ogden, utah, united states": (41.22, -111.97, "city", 0.55, "Ogden", "United States"),
    "オグデン, united states": (41.22, -111.97, "city", 0.55, "Ogden", "United States"),
    "サンパウロ": (-23.55, -46.63, "municipality", 0.82, "São Paulo", "Brazil"),
    "フォルダタ島": (-7.0, 131.0, "island", 0.3, "Fordata", "Indonesia"),
    "スプリングフィールド": (39.8, -89.6, "city", 0.5, "Springfield", "United States"),
    "houston, united states": (29.76, -95.37, "city", 0.7, "Houston", "United States"),
}


def fake_geocode(calls):
    def geocode(place, cache, detail=False):
        calls.append(place)
        row = PLACES.get(place.casefold())
        return dict(zip(("lat", "lng", "type", "importance", "name", "country"), row)) if row else None
    return geocode


def article(**kw):
    return {"title": "Barber helps kids", "url": "https://x.example/1", "ai_genre": "ほっこり", "ai_country": "アメリカ",
            "ai_region": "北米", "ai_place": "United States", "ai_place_ja": "サンパウロ", "ai_place_en": "São Paulo, Brazil",
            "ai_body_country": "ブラジル", **kw}


def build(monkeypatch, **kw):
    calls = []
    monkeypatch.setattr(pipeline, "geocode_place", fake_geocode(calls))
    return pipeline.build_new_items([article(**kw)], {})[0], calls


def test_body_place_replaces_wrong_country(monkeypatch):
    it, _ = build(monkeypatch)
    assert it["location"] == {"lat": -23.55, "lng": -46.63, "name": "São Paulo, Brazil"}
    assert (it["country"], it["region"], it["placeJa"], it["tz"]) == ("ブラジル", "中南米", "サンパウロ", "America/Sao_Paulo")


def test_body_city_refines_country_level(monkeypatch):
    it, _ = build(monkeypatch, ai_place_ja="オグデン", ai_place_en="Ogden, Utah, United States", ai_body_country="アメリカ")
    assert it["location"]["lat"] == 41.22 and it["placeJa"] == "オグデン" and it["tz"] == "America/Denver"


def test_failed_or_unknown_city_leaves_no_place_ja(monkeypatch):
    for place in ("Nowhere, United States", "United States", ""):
        it, _ = build(monkeypatch, ai_place_ja="オグデン", ai_place_en=place, ai_body_country="アメリカ")
        assert it["location"]["name"] == "United States" and it["country"] == "アメリカ" and "placeJa" not in it
    it, _ = build(monkeypatch, ai_place_en="Brazil")      # 国だけ分かって、仕分けと違う
    assert it["location"]["name"] == "Brazil" and it["country"] == "ブラジル" and "placeJa" not in it


def test_unlisted_country_is_not_applied(monkeypatch):
    it, _ = build(monkeypatch, ai_place_en="Kingston, Jamaica", ai_body_country="ジャマイカ")
    assert it["location"]["name"] == "United States" and it["country"] == "アメリカ" and "placeJa" not in it


def test_same_city_is_not_geocoded_again(monkeypatch):
    it, calls = build(monkeypatch, ai_place="Houston, United States", ai_place_ja="ヒューストン",
                      ai_place_en="Houston, Texas, United States", ai_body_country="アメリカ")
    assert calls == ["Houston, United States"] and it["placeJa"] == "ヒューストン"


def pin(place_ja, **kw):
    return {"location": {"lat": 39.78, "lng": -100.44, "name": "United States"}, "country": "アメリカ", "region": "北米",
            "tz": "America/Chicago", "placeJa": place_ja, **kw}


def test_repair_existing_pins(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "geocode_place", fake_geocode(calls))
    ogden, sao, island, small = pin("オグデン"), pin("サンパウロ"), pin("フォルダタ島"), pin("スプリングフィールド")
    assert pipeline.repair_places([ogden, sao, island, small], {}) == 2
    assert ogden["location"]["name"] == "Ogden, United States" and ogden["tz"] == "America/Denver"
    assert (sao["country"], sao["region"], sao["location"]["name"], sao["placeJa"]) == \
        ("ブラジル", "中南米", "São Paulo, Brazil", "サンパウロ")
    assert "placeJa" not in island and "placeJa" not in small     # 街でない・大都市と言えないものは消す
    assert island["location"]["name"] == "United States"


def test_repair_is_bounded(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "geocode_place", fake_geocode(calls))
    items = [pin("オグデン") for _ in range(5)]
    assert pipeline.repair_places(items, {}, limit=2) == 2
    assert len(calls) == 2 and items[4]["location"]["name"] == "United States"


def test_geocode_detail_refetches_old_cache(monkeypatch):
    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"lat": "1", "lon": "2", "addresstype": "city", "importance": 0.7, "name": "A", "address": {"country": "Japan"}}]
    seen = []
    monkeypatch.setattr(pipeline.requests, "get", lambda *a, **k: seen.append(1) or Resp())
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)
    cache = {"a": {"lat": 1.0, "lng": 2.0}}
    assert pipeline.geocode_place("A", cache) == {"lat": 1.0, "lng": 2.0} and not seen
    assert pipeline.geocode_place("A", cache, detail=True)["type"] == "city" and len(seen) == 1


def test_body_summary_asks_for_place_and_country():
    system, _ = pipeline._build_body_summary_prompt({"title": "t", "body": "b"})
    assert "City, Region, Country" in system and '"country"' in system

    class Client:
        def chat_json(self, *a, **k):
            return {"title_ja": "見出し", "summary_ja": "要約。", "place_ja": "サンパウロ", "place": "São Paulo, Brazil", "country": "ブラジル"}
    e = {"title": "t", "body": "b"}
    assert pipeline._summarize_one_with_body(e, Client())
    assert (e["place_en"], e["body_country"]) == ("São Paulo, Brazil", "ブラジル")
