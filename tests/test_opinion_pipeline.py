# -*- coding: utf-8 -*-
"""論説より報道を代表記事に選ぶ・出来事の見出しは中立な事実の見出しにする(2026-12-07: Haaretzの論説が代表になっていた)。"""
import pipeline
import events as ev_mod


class Fake:
    def __init__(self, out):
        self.out, self.calls = out, []

    def has_providers(self):
        return True

    def available_slots(self):
        return 1

    def total_tokens(self):
        return 0

    def chat_json(self, system, user, **kw):
        self.calls.append((system, user))
        return self.out


def test_triage_parses_is_opinion_flag_and_prompt_asks_for_it():
    batch = [{"title": "What X Must Do", "domain": "a", "url": "u1"}, {"title": "Tanker seized", "domain": "b", "url": "u2"}]
    sysmsg, _ = pipeline._build_triage_prompt(batch)
    assert "is_opinion" in sysmsg
    out = {"results": [
        {"index": 0, "event_key": "k k", "country": "イスラエル", "place": "Israel", "region": "中東", "category": "政治", "score": 3, "is_opinion": True},
        {"index": 1, "event_key": "k2 k2", "country": "イラン", "place": "Iran", "region": "中東", "category": "政治", "score": 3}]}
    res, _ = pipeline._process_triage_batch(batch, 1, 1, Fake(out))
    assert res[0]["ai_is_opinion"] is True and res[1]["ai_is_opinion"] is False


def cands():
    return [
        {"title": "What Eisenkot's Government Must Do – as Long as It Lasts", "url": "https://g/1", "domain": "Haaretz"},
        {"title": "Eisenkot sworn in as Israel's prime minister", "url": "https://g/2", "domain": "Reuters"},
        {"title": "Coalition deal signed", "url": "https://g/3", "domain": "BBC"},
    ]


def test_event_rep_prefers_news_report_with_body():
    c = cands()
    pages = {"https://g/1": {"body": "x" * 500}, "https://g/2": {"body": "y" * 500}, "https://g/3": {"body": ""}}
    rep, body = pipeline._choose_event_rep(c, pages)
    assert rep["url"] == "https://g/2" and body


def test_event_rep_skips_report_whose_final_url_is_opinion_path():
    c = cands()
    pages = {"https://g/1": {"body": "o" * 500, "final_url": "https://haaretz.com/opinion/x"},
             "https://g/2": {"body": "n" * 500, "final_url": "https://reuters.com/world/opinion/analysis-x"},
             "https://g/3": {"body": "z" * 500, "final_url": "https://bbc.com/news/world-1"}}
    rep, _ = pipeline._choose_event_rep(c, pages)
    assert rep["url"] == "https://g/3"


def test_event_rep_falls_back_to_opinion_with_body_then_first_when_nothing_else():
    c = cands()[:1]
    assert pipeline._choose_event_rep(c, {"https://g/1": {"body": "b" * 300}})[0]["url"] == "https://g/1"
    assert pipeline._choose_event_rep(c, {})[0]["url"] == "https://g/1"


def test_event_title_prompt_asks_for_neutral_news_headline_not_translation(monkeypatch):
    e = {"title": "What Eisenkot's Government Must Do", "domain": "x", "body": "本文" * 200, "is_event": True, "event_key": "Eisenkot formed Israeli government"}
    s, u = pipeline._build_body_summary_prompt(e)
    assert "中立" in s and "エイゼンコット氏が連立政権を樹立" in s and "Eisenkot formed Israeli government" in u
    plain = {"title": "t", "domain": "x", "body": "b"}
    assert "中立なニュースの見出し" not in pipeline._build_body_summary_prompt(plain)[0]
    hs, hu = pipeline._build_headline_summary_prompt([{**e}])
    assert "中立な事実の見出し" in hu


def test_attach_summaries_to_events_uses_news_report_and_sets_rep_first(monkeypatch):
    c = cands()
    ev = {"id": "evt-1", "eventKey": "Eisenkot formed Israeli government", "title": "", "summary": "", "articles": [],
          "_needs_summary": True, "_candidates": [{**x, "_country_label": "イスラエル"} for x in c]}
    monkeypatch.setattr(pipeline, "fetch_pages", lambda urls, langs=None: {"https://g/1": {"body": "o" * 500}, "https://g/2": {"body": "n" * 500}})
    client = Fake({"title_ja": "イスラエルでエイゼンコット氏が連立政権を樹立", "summary_ja": "要約です。"})
    pipeline.attach_summaries_to_events([ev], client)
    assert ev["title"].startswith("イスラエルで") and ev["articles"][0]["url"] == "https://g/2"
    assert "Reuters" in client.calls[0][1] or "Eisenkot sworn in" in client.calls[0][1]


def test_prepare_event_repairs_rebuilds_from_non_opinion_stored_articles():
    ev = {"id": "e", "eventKey": "k", "title": "エイゼンコット政権がすべきこと", "summary": "要約", "_needs_summary": False,
          "articles": [{"title": "a", "originalTitle": "What Eisenkot's Government Must Do – as Long as It Lasts", "url": "https://a.example/1", "sourceName": "H", "country": "イスラエル"},
                       {"title": "b", "originalTitle": "Eisenkot sworn in", "url": "https://a.example/2", "sourceName": "R", "country": "イギリス"}]}
    assert pipeline.prepare_event_repairs([ev], 5) == 1
    assert [c["url"] for c in ev["_candidates"]] == ["https://a.example/2"] and ev["_needs_summary"] is True
