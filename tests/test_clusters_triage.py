# -*- coding: utf-8 -*-
"""仕分けの取りこぼしの送り直し・言い回しの違うevent_keyの名寄せ・記事取得のヘッダー。"""
import re

import article_body
import events as ev_mod
import pipeline


def arts(n):
    return [{"title": f"headline {i}", "url": f"https://a.example/{i}", "_country_label": "ケニア"} for i in range(n)]


class HalfAI:
    """1回目は偶数番目だけ返す。"""

    def __init__(self, always_drop=()):
        self.seen, self.sizes, self.always_drop = set(), [], set(always_drop)

    def chat_json(self, system, user, max_tokens=None, salvage=None, **kw):
        lines = [re.match(r"(\d+)\. (.*?) \| ", ln) for ln in user.split("\n")[1:]]
        self.sizes.append(len(lines))
        assert max_tokens >= len(lines) * 100 and salvage is not None
        out = []
        for m in lines:
            i, title = int(m.group(1)), m.group(2)
            n = int(title.split()[1])
            if (n % 2 and title not in self.seen) or n in self.always_drop:
                self.seen.add(title)
                continue
            out.append({"index": str(i), "category": "暮らし", "score": 3})
        return {"results": out}


def test_missing_triage_results_are_requested_once_more():
    client = HalfAI(always_drop={4})
    got = pipeline.triage_articles(arts(50), client)
    assert client.sizes == [20, 20, 10, 20, 6]                      # 本番3回 + 欠けた26件を1回だけ
    assert [a["title"] for a in got] == [f"headline {i}" for i in range(50) if i != 4]


def top(i, key, country, title=None):
    return {"title": title or f"t{i}", "url": f"https://t.example/{i}", "domain": f"m{i}.example", "_gl": country,
            "_country_label": country, "_hl": "fr", "_rank": 0, "_source_type": "top", "ai_event_key": key}


WORDINGS = ["Powerful earthquake struck Osaka", "Osaka quake killed dozens", "Japan tremor toppled Osaka buildings",
            "Rescuers searched rubble after Japanese temblor"]


def quake_articles():
    out = [top(n, WORDINGS[n % 4], f"C{n}") for n in range(8)]
    return out + [top(90 + n, "Parliament passed budget in Lima", f"P{n}") for n in range(2)]


def test_differently_worded_keys_are_merged_before_counting_countries(capsys):
    assert ev_mod.detect_big_event_clusters(quake_articles()) == []     # 単語の重なりだけでは2カ国ずつ

    class Canon:
        def chat_json(self, system, user, validator=None, **kw):
            ids = [int(ln.split(".")[0]) for ln in user.split("\n") if "Lima" not in ln]
            lima = [int(ln.split(".")[0]) for ln in user.split("\n") if "Lima" in ln]
            out = {"groups": [ids, [ids[0], lima[0]]]}                   # 2つめは番号の取り違え(単語が重ならない)
            assert validator(out) and "[C0,C4]" in user
            return out

    found = ev_mod.detect_big_event_clusters(
        quake_articles(), merge_groups=lambda items: pipeline.canonicalize_keys(items, Canon()))
    # "temblor" の言い回しは、他のkeyと単語を1つも共有しないので合体しない(取り違え防止の歯止め)
    assert len(found) == 1 and sorted(found[0]["countries"]) == ["C0", "C1", "C2", "C4", "C5", "C6"]
    assert "Parliament" not in found[0]["key"]
    log = capsys.readouterr().out
    assert "[CLUSTER] 1. " in log and "例: " in log


def test_canonicalization_uses_at_most_two_calls_and_repeats_the_top_keys():
    class AI:
        prompts = []

        def chat_json(self, system, user, **kw):
            self.prompts.append(user.split("\n"))
            return {"groups": [[0, 200]] if len(self.prompts) == 2 else []}

    items = [{"key": f"story {i}", "countries": ["JP"]} for i in range(500)]
    assert pipeline.canonicalize_keys(items, AI()) == [[0, 200]]
    assert [len(p) for p in AI.prompts] == [120, 160]
    assert AI.prompts[1][0].startswith("0. ") and AI.prompts[1][40].startswith("120. ")


def test_article_request_headers_look_like_a_browser_in_the_feed_language():
    h = article_body.headers_for("es-419")
    assert h["Accept-Language"] == "es-419,es;q=0.9,en;q=0.7"
    assert h["Sec-Fetch-Mode"] == "navigate" and h["Upgrade-Insecure-Requests"] == "1"
    assert "text/html" in h["Accept"] and "br" not in h["Accept-Encoding"]
    assert article_body.headers_for("")["Accept-Language"].startswith("en-US")
