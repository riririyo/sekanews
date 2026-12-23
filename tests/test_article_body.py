# -*- coding: utf-8 -*-
"""本文抽出・og:image・本文要約とフォールバック(headline only)・RSSパース。"""
import json
import os

import pytest

import article_body
import pipeline

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def read(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def test_extract_body_with_trafilatura_and_truncation():
    body = article_body.extract_body_text(read("article_full.html"))
    assert "capybaras" in body and "Copyright 2026" not in body
    assert len(body) <= article_body.ARTICLE_BODY_MAX_CHARS
    long_html = "<html><body><article>" + "".join(
        f"<p>This is paragraph number {i} with enough words to count as real article text for extraction.</p>" for i in range(200)
    ) + "</article></body></html>"
    assert len(article_body.extract_body_text(long_html)) == article_body.ARTICLE_BODY_MAX_CHARS


def test_fallback_paragraph_extraction_when_trafilatura_unavailable(monkeypatch):
    monkeypatch.setattr(article_body, "trafilatura", None)
    body = article_body.extract_body_text(read("article_full.html"))
    assert "capybaras" in body
    assert "Home" not in body and "Copyright" not in body    # nav/footerと短い段落は除外
    assert "<p>" not in body


def test_fallback_when_trafilatura_raises(monkeypatch):
    class Boom:
        @staticmethod
        def extract(*a, **k):
            raise RuntimeError("boom")
    monkeypatch.setattr(article_body, "trafilatura", Boom)
    assert "bakery" in article_body.extract_body_text(read("article_full.html"))


def test_short_body_is_treated_as_unavailable():
    assert article_body.extract_body_text(read("article_short.html")) == ""
    assert article_body.extract_body_text("") == ""


def test_og_image_extraction_and_scheme_filter():
    assert article_body.extract_og_image(read("article_full.html")) == "https://cdn.example.com/img/capybara.jpg?x=1&y=2"
    assert article_body.extract_og_image('<meta content="https://a.example/i.png" property="og:image">') == "https://a.example/i.png"
    assert article_body.extract_og_image('<meta property="og:image" content="javascript:alert(1)">') is None
    assert article_body.extract_og_image("<html></html>") is None


class FakeStreamResp:
    def __init__(self, html, status=200):
        self.status_code = status
        self.headers = {"Content-Type": "text/html; charset=utf-8"}
        self._raw = html.encode("utf-8")

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self._raw), chunk_size):
            yield self._raw[i:i + chunk_size]

    def close(self):
        pass


def test_fetch_article_reuses_one_page_for_body_and_image(monkeypatch):
    calls = []
    monkeypatch.setattr(article_body.requests, "get", lambda url, **kw: calls.append(url) or FakeStreamResp(read("article_full.html")))
    r = article_body.fetch_article("https://news.example/a", resolver=None)
    assert len(calls) == 1
    assert r["reason"] == "ok" and r["body"] and r["image"] == "https://cdn.example.com/img/capybara.jpg?x=1&y=2"


def test_fetch_article_resolves_google_news_and_reports_failures(monkeypatch):
    got = []
    monkeypatch.setattr(article_body.requests, "get", lambda url, **kw: got.append(url) or FakeStreamResp(read("article_full.html")))
    r = article_body.fetch_article("https://news.google.com/rss/articles/CBMi123?oc=5",
                                   resolver=lambda u: "https://real.example/story")
    assert got == ["https://real.example/story"] and r["reason"] == "ok"
    r = article_body.fetch_article("https://news.google.com/rss/articles/CBMi123", resolver=lambda u: None)
    assert r["reason"] == "gnews_resolve_failed" and r["body"] == "" and r["image"] is None
    monkeypatch.setattr(article_body.requests, "get", lambda url, **kw: FakeStreamResp("", status=403))
    assert article_body.fetch_article("https://x.example/")["reason"] == "http_403"
    monkeypatch.setattr(article_body.requests, "get", lambda url, **kw: FakeStreamResp(read("article_short.html")))
    r = article_body.fetch_article("https://x.example/")
    assert r["reason"] == "no_body" and r["body"] == ""
    assert article_body.fetch_article("javascript:alert(1)")["reason"] == "invalid_url"

    def raise_timeout(url, **kw):
        raise article_body.requests.exceptions.Timeout()
    monkeypatch.setattr(article_body.requests, "get", raise_timeout)
    assert article_body.fetch_article("https://x.example/")["reason"] == "timeout"


class StubAI:
    """本文要約・見出し要約のプロンプトを見分けて答えるAI。"""

    def __init__(self, fail_body=False, fail_headline=False):
        self.fail_body, self.fail_headline, self.calls = fail_body, fail_headline, []

    def chat_json(self, system, user, temperature=0.3, validator=None, **kw):
        if "校閲者" in system:
            out = {"results": [{"index": i, "ok": True} for i in range(len(user.split("\n")))]}
        elif "本文:" in user:
            self.calls.append(("body", user))
            if self.fail_body:
                raise RuntimeError("down")
            out = {"title_ja": "カピバラ型パンが行列", "summary_ja": "ナイロビのパン屋がカピバラの形のパンを焼き、毎朝行列ができている。"}
        else:
            self.calls.append(("headline", user))
            if self.fail_headline:
                raise RuntimeError("down")
            n = user.count("\n")
            out = {"results": [{"index": i, "title_ja": f"和訳{i}", "summary_ja": f"見出しからの説明{i}"} for i in range(n)]}
        assert validator is None or validator(out)
        return out


def entries():
    return [{"title": "A", "domain": "a.example", "body": "x" * 300}, {"title": "B", "domain": "b.example", "body": ""},
            {"title": "C", "domain": "c.example", "body": ""}]


def test_summarize_entries_body_vs_headline_only():
    ai = StubAI()
    es = pipeline.summarize_entries(entries(), ai)
    assert es[0]["headline_only"] is False and es[0]["title_ja"] == "カピバラ型パンが行列"
    assert es[1]["headline_only"] is True and es[1]["summary_ja"].startswith("見出しからの説明")
    assert es[2]["headline_only"] is True
    kinds = [k for k, _ in ai.calls]
    assert kinds.count("body") == 1 and kinds.count("headline") == 1   # 見出しだけの2件は1リクエストにまとめる
    body_user = next(u for k, u in ai.calls if k == "body")
    assert "xxx" in body_user


def test_body_summary_failure_falls_back_to_headline_only():
    es = pipeline.summarize_entries(entries(), StubAI(fail_body=True))
    assert es[0]["headline_only"] is True and es[0]["summary_ja"].startswith("見出しからの説明")


def test_total_ai_failure_keeps_original_title_and_empty_summary():
    es = pipeline.summarize_entries(entries(), StubAI(fail_body=True, fail_headline=True))
    assert all(e["headline_only"] is True and e["summary_ja"] == "" and e["title_ja"] == e["title"] for e in es)


def test_body_never_leaks_into_output_items(monkeypatch):
    secret_body = "UNIQUE-BODY-TEXT-" + "z" * 400
    monkeypatch.setattr(pipeline.article_body, "fetch_article", lambda url, resolver=None, lang="": {"body": secret_body, "image": "https://img.example/a.jpg", "reason": "ok"})
    monkeypatch.setattr(pipeline, "geocode_place", lambda place, cache: {"lat": 1.0, "lng": 2.0})
    arts = [{"title": "T", "url": "https://x.example/1", "domain": "x.example", "published_at": None,
             "ai_genre": "暮らし", "ai_region": "北米", "ai_country": "カナダ", "ai_score": 4, "ai_place": "Calgary, Canada",
             "ai_event_key": "k k k"}]
    pipeline.attach_summaries_to_articles(arts, StubAI())
    items = pipeline.build_new_items(arts, {})
    blob = json.dumps(items, ensure_ascii=False)
    assert "UNIQUE-BODY-TEXT" not in blob
    assert items[0]["aiSummaryIsHeadlineOnly"] is False and items[0]["aiSummary"]
    assert items[0]["imageUrl"] == "https://img.example/a.jpg" and items[0]["title"] == "カピバラ型パンが行列"
    assert not any(k.startswith("_") or k == "body" for k in items[0])


def test_parse_news_rss_fixture_and_meta():
    xml = read("news_top.xml").encode("utf-8")
    meta = pipeline._feed_meta("KE", "en-KE", "ケニア")
    arts = pipeline._parse_news_rss(xml, "ケニア", meta)
    assert [a["title"] for a in arts] == ["Iran seizes tanker near Strait of Hormuz", "Local bakery sells bread shaped like capybara",
                                          "Third story without source"]
    assert arts[0]["domain"] == "Reuters" and arts[0]["published_at"] == "2026-12-07T01:30:00Z"
    assert arts[2]["published_at"] is None
    assert arts[0]["_feed_country"] == "ケニア" and arts[0]["_hl"] == "en-KE" and arts[0]["_japan"] is False
    jp = pipeline._parse_news_rss(xml, "札幌", pipeline._feed_meta("JP", "ja", "日本"))
    assert all(a["_japan"] for a in jp)
