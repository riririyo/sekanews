# -*- coding: utf-8 -*-
"""
events.py
=========
大事件の判定(2026-12 v2)。AIは使わない純粋な集計処理。

流れ:
  1. 国別トップニュースの見出しに付いた event_key(AIが付けた英語の短い出来事名)を、
     正規化(小文字化・記号除去・簡易な語幹処理)+単語の重なり(Jaccard)でまとめる。
  2. まとまりごとに「何カ国のトップに入っているか」「何媒体が報じているか」を数える。
  3. BIG_EVENT_MIN_COUNTRIES 以上なら大事件、BIG_EVENT_MAJOR_COUNTRIES 以上なら「特大」。
  4. 前回の大事件と照合して継続(id・初出時刻・要約を引き継ぐ)。国数が増えた/新しく出たものは
     rising=True。直近 EVENT_TTL_HOURS 時間再検出されなければ消す。

ここでは要約・座標は付けない(pipeline.py側で、_needs_summary / _needs_location の付いた
イベントにだけ後から付与する)。
"""

import hashlib
import re
import unicodedata
from collections import Counter
from datetime import timedelta

from config import (
    BIG_EVENT_MAJOR_COUNTRIES,
    BIG_EVENT_MIN_COUNTRIES,
    EVENT_KEY_MATCH_JACCARD,
    EVENT_MAX_DISPLAY,
    EVENT_MAX_RELATED_ARTICLES,
    EVENT_TTL_HOURS,
)

# 出来事の同一判定に意味を持たない語(冠詞・前置詞など)
_STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "with", "by", "is", "are",
    "as", "after", "over", "from", "amid", "into", "its", "his", "her", "their", "has", "have", "be",
}
_SUFFIXES = ("ing", "ed", "es", "s", "e")


def _stem(word):
    """とても簡易な語幹処理(seized/seizes/seize → seiz)。表記ゆれを吸収できれば十分なので厳密さは求めない。"""
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 4:
            return word[: -len(suf)]
    return word


def key_tokens(key):
    """event_keyを、小文字化・記号除去・ストップワード除去・語幹処理した単語集合にする。"""
    if not key or not isinstance(key, str):
        return frozenset()
    text = unicodedata.normalize("NFKC", key).casefold()
    words = re.findall(r"[^\W_]+", text, flags=re.UNICODE)
    return frozenset(_stem(w) for w in words if w not in _STOPWORDS)


def normalize_key(key):
    """表記ゆれを吸収した比較用の文字列(単語をソートして連結)。"""
    return " ".join(sorted(key_tokens(key)))


def match_score(a, b):
    """2つの単語集合の「同じ出来事らしさ」(0〜1)。Jaccard、または片方がもう片方にほぼ含まれる場合は0.8。
    (例: "Nvidia CEO ousted" と "Nvidia CEO Jensen Huang ousted")"""
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    jaccard = inter / len(a | b)
    contained = inter >= 3 and inter / min(len(a), len(b)) >= 0.8
    return max(jaccard, 0.8 if contained else 0.0)


def keys_match(a, b, threshold=None):
    """a, b はキー文字列または単語集合のどちらでもよい。"""
    th = EVENT_KEY_MATCH_JACCARD if threshold is None else threshold
    ta = a if isinstance(a, frozenset) else key_tokens(a)
    tb = b if isinstance(b, frozenset) else key_tokens(b)
    return match_score(ta, tb) >= th


def matches_any_key(key, token_sets, threshold=None):
    """keyが、token_sets(単語集合のリスト)のどれかと同じ出来事か。"""
    tokens = key if isinstance(key, frozenset) else key_tokens(key)
    if len(tokens) < 2:
        return False
    return any(keys_match(tokens, ts, threshold) for ts in token_sets)


# ---------------------------------------------------------------------------
# まとめる(クラスタリング)
# ---------------------------------------------------------------------------
def cluster_by_event_key(articles, threshold=None):
    """ai_event_key を持つ記事を、同じ出来事ごとにまとめて返す。
    戻り値: [{"token_sets": [...], "articles": [...]}, ...](小さいキーから順ではなく、単語数の多い順に走査)。
    単語が2つ未満のキーは短すぎて他と区別できないので対象外。"""
    th = EVENT_KEY_MATCH_JACCARD if threshold is None else threshold
    entries = []
    for a in articles:
        tokens = key_tokens(a.get("ai_event_key"))
        if len(tokens) >= 2:
            entries.append((tokens, a))
    entries.sort(key=lambda e: -len(e[0]))  # sortは安定。長い(具体的な)キーを核にする

    clusters = []
    for tokens, a in entries:
        best, best_score = None, 0.0
        for c in clusters:
            s = max(match_score(tokens, ts) for ts in c["token_sets"])
            if s > best_score:
                best, best_score = c, s
        if best is not None and best_score >= th:
            best["token_sets"].append(tokens)
            best["articles"].append(a)
        else:
            clusters.append({"token_sets": [tokens], "articles": [a]})
    return clusters


def _majority(values):
    """空でない値の最頻値(同数なら先に出たもの)。無ければ空文字。"""
    vals = [v for v in values if v]
    if not vals:
        return ""
    counts = Counter(vals)
    best = max(counts.values())
    for v in vals:
        if counts[v] == best:
            return v
    return ""


def _is_english_feed(article):
    return str(article.get("_hl", "")).lower().startswith("en")


def describe_cluster(cluster):
    """まとまり1つ分の集計結果(国数・媒体数・場所・代表記事の候補・関連記事)を作る。"""
    members = cluster["articles"]
    countries = []
    for a in members:
        c = a.get("_country_label")
        if c and c not in countries:
            countries.append(c)
    sources = {str(a.get("domain", "")).casefold() for a in members if a.get("domain")}

    key_text = _majority([a.get("ai_event_key", "").strip() for a in members])

    # 場所: placeの多数決(正規化して数え、元の表記で返す)。無ければ国名。
    place_by_norm = {}
    for a in members:
        p = (a.get("ai_place") or "").strip()
        if p:
            place_by_norm.setdefault(" ".join(unicodedata.normalize("NFKC", p).casefold().split()), p)
    norm_places = [" ".join(unicodedata.normalize("NFKC", (a.get("ai_place") or "")).casefold().split())
                   for a in members if (a.get("ai_place") or "").strip()]
    place = place_by_norm.get(_majority(norm_places), "") if norm_places else ""
    if not place:
        place = _majority([a.get("ai_country", "") for a in members]) or _majority(
            [a.get("_country_label", "") for a in members])

    # 代表記事の候補: 英語フィードの記事を優先(取得に失敗したら次の候補へ)
    seen_urls = set()
    candidates = []
    for a in sorted(members, key=lambda x: 0 if _is_english_feed(x) else 1):
        url = a.get("url")
        if url and url not in seen_urls:
            seen_urls.add(url)
            candidates.append(a)

    # 関連記事: まず国ごとに1本ずつ、足りなければ残りで埋める(最大 EVENT_MAX_RELATED_ARTICLES 件)
    related, used_urls, used_countries = [], set(), set()
    for second_pass in (False, True):
        for a in candidates:
            if len(related) >= EVENT_MAX_RELATED_ARTICLES:
                break
            if a["url"] in used_urls:
                continue
            if not second_pass and a.get("_country_label") in used_countries:
                continue
            used_urls.add(a["url"])
            used_countries.add(a.get("_country_label"))
            related.append({
                "title": a.get("title", ""),
                "originalTitle": a.get("title", ""),
                "url": a["url"],
                "sourceName": a.get("domain", ""),
                "country": a.get("_country_label", ""),
            })

    return {
        "key": key_text,
        "token_sets": cluster["token_sets"],
        "countries": countries,
        "sources_count": len(sources),
        "place": place,
        "candidates": candidates[:3],
        "related": related,
        "member_urls": {a.get("url") for a in members if a.get("url")},
    }


def tier_for(countries_count):
    """国数から段階を決める。大事件に満たなければNone。"""
    if countries_count >= BIG_EVENT_MAJOR_COUNTRIES:
        return "major"
    if countries_count >= BIG_EVENT_MIN_COUNTRIES:
        return "big"
    return None


def _event_id(key):
    return "evt-" + hashlib.sha1(normalize_key(key).encode("utf-8")).hexdigest()[:10]


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def detect_big_event_clusters(top_articles, threshold=None):
    """国別トップニュースの記事から、BIG_EVENT_MIN_COUNTRIES カ国以上にまたがるまとまりを返す(describe_cluster済み)。"""
    described = [describe_cluster(c) for c in cluster_by_event_key(top_articles, threshold)]
    return [d for d in described if len(d["countries"]) >= BIG_EVENT_MIN_COUNTRIES]


def build_events(big_clusters, previous_events, now_dt, parse_iso, threshold=None):
    """今回検出したまとまりと前回の大事件を照合して、出力用の大事件リストを作る。
    戻り値のイベントのうち、_needs_summary / _needs_location が True のものは、
    pipeline側で要約・座標を後から付ける。先頭が "_" のキーは出力時に取り除く(public_event)。"""
    th = EVENT_KEY_MATCH_JACCARD if threshold is None else threshold
    now_iso = _iso(now_dt)
    prev_list = [p for p in (previous_events or []) if isinstance(p, dict) and p.get("id")]
    used_prev = set()
    events = []

    # 国数の多いまとまりから順に、前回の大事件の中でいちばん近いものと結びつける
    for d in sorted(big_clusters, key=lambda x: -len(x["countries"])):
        best, best_score = None, 0.0
        for p in prev_list:
            if p["id"] in used_prev:
                continue
            p_tokens = key_tokens(p.get("eventKey"))
            s = max((match_score(p_tokens, ts) for ts in d["token_sets"]), default=0.0)
            if s > best_score:
                best, best_score = p, s
        matched = best if (best is not None and best_score >= th) else None

        count = len(d["countries"])
        ev = {
            "id": matched["id"] if matched else _event_id(d["key"]),
            "eventKey": matched.get("eventKey") if matched and matched.get("eventKey") else d["key"],
            "title": (matched or {}).get("title", ""),
            "summary": (matched or {}).get("summary", ""),
            "summaryIsHeadlineOnly": bool((matched or {}).get("summaryIsHeadlineOnly", True)),
            "location": (matched or {}).get("location"),
            "countriesCount": count,
            "sourcesCount": d["sources_count"],
            "countries": d["countries"],
            "tier": tier_for(count),
            "rising": (count > int(matched.get("countriesCount") or 0)) if matched else True,
            "firstSeenAt": (matched or {}).get("firstSeenAt") or now_iso,
            "lastSeenAt": now_iso,
            "articles": d["related"],
            "_place": d["place"],
            "_candidates": d["candidates"],
            "_needs_summary": not (matched and matched.get("summary") and matched.get("title")),
            "_needs_location": not (matched and isinstance(matched.get("location"), dict)),
        }
        if matched:
            used_prev.add(matched["id"])
        events.append(ev)

    # 今回は再検出されなかった前回の大事件: 直近 EVENT_TTL_HOURS 時間以内なら残す
    ttl = timedelta(hours=EVENT_TTL_HOURS)
    for p in prev_list:
        if p["id"] in used_prev:
            continue
        last_seen = parse_iso(p.get("lastSeenAt"))
        if last_seen is None or now_dt - last_seen > ttl:
            continue
        kept = {k: v for k, v in p.items() if not k.startswith("_")}
        kept["rising"] = False
        events.append(kept)

    # 並び順: 急上昇(国数が増えた・新しく出た)を上に、その中は国数の多い順
    events.sort(key=lambda e: (not e.get("rising"), -int(e.get("countriesCount") or 0),
                               -int(e.get("sourcesCount") or 0)))
    return events[:EVENT_MAX_DISPLAY]


def public_event(ev):
    """JSONに書き出す形(先頭が "_" の内部用キーを除く)にする。"""
    return {k: v for k, v in ev.items() if not k.startswith("_")}
