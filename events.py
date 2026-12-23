# -*- coding: utf-8 -*-
"""
events.py
=========
大事件の判定(2026-12 v2)。AIは使わない純粋な集計処理。

流れ:
  1. 国別トップニュースの見出しに付いた event_key(AIが付けた英語の短い出来事名)を、
     正規化(小文字化・記号除去・簡易な語幹処理)+単語の重なり(Jaccard)でまとめる。
  2. まとまりごとに「何カ国のトップに入っているか」「何媒体が報じているか」を数える。
  3. NOTABLE_EVENT_MIN_COUNTRIES(4)以上なら「注目」(notable)、BIG_EVENT_MIN_COUNTRIES(8)以上なら大事件(big)、
     BIG_EVENT_MAJOR_COUNTRIES(12)以上なら「特大」(major)。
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
    EVENT_LOG_TOP_CLUSTERS,
    NOTABLE_EVENT_MIN_COUNTRIES,
    EVENT_KEY_MATCH_JACCARD,
    EVENT_MAX_DISPLAY,
    EVENT_MAX_RELATED_ARTICLES,
    EVENT_TTL_HOURS,
)
from config import COUNTRY_ALIASES
from jatext import needs_japanese_title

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
# 固有名詞(人名・組織名・地名)による「ゆるい」同一判定
# ---------------------------------------------------------------------------
# event_keyの単語の重なり(Jaccard)だけだと、同じ出来事でも言語・訳し方でkeyが割れて、
# 別言語の同じ記事がローカル枠に漏れる(2026-12-07: イスラエルの連立政権の記事がトルコ語で漏れた)。
# そこで大事件のまとまりごとに「固有名詞らしい単語」を集め、ローカル候補の見出し・event_keyに
# 同じ固有名詞が出てきたら同じ出来事とみなして外す。
_GENERIC_CAPS = {
    "news", "breaking", "video", "live", "update", "report", "reports", "says", "said", "first", "after",
    "president", "prime", "minister", "government", "court", "police", "state", "states", "city", "national",
    "world", "south", "north", "east", "west", "central", "united", "republic", "kingdom", "new", "former",
    "will", "what", "must", "this", "that", "with", "from", "over", "amid", "tanker", "attack", "deal",
}
_DEMONYMS = {
    "french", "british", "american", "dutch", "swiss", "irish", "greek", "polish", "spanish", "turkish", "danish",
    "finnish", "swedish", "scottish", "welsh", "english", "arab", "arabic", "european", "african", "asian",
    "korean", "chinese", "japanese", "russian", "ukrainian", "israeli", "iranian", "iraqi", "indian", "german",
    "italian", "brazilian", "mexican", "canadian", "australian", "egyptian", "saudi", "syrian", "lebanese",
}
_COUNTRY_WORDS = {w for k in COUNTRY_ALIASES for w in re.findall(r"[a-zü]+", k)} - {"united", "states", "of", "new"}


def _fold_word(word):
    """アクセント記号を除き、小文字化・所有格('s)除去した比較用の語。"""
    w = unicodedata.normalize("NFKD", word)
    w = "".join(ch for ch in w if not unicodedata.combining(ch)).casefold()
    return re.sub(r"['’]s$", "", w)


def _is_country_word(w):
    if w in _COUNTRY_WORDS or w in _DEMONYMS:
        return True
    return any(len(c) >= 5 and w.startswith(c[:5]) and len(w) <= len(c) + 3 for c in _COUNTRY_WORDS)


def _latin_words(text):
    return re.findall(r"[^\W\d_][\w'’\-]*", unicodedata.normalize("NFKC", text or ""))


def extract_entities(keys):
    """event_key(英語の短い出来事名)の一覧から、固有名詞らしい単語(比較用に小文字化した集合)を取り出す。
    ・文中(2語目以降)で大文字始まりの語、または、先頭でも2件以上のkeyで大文字始まりの語
    ・4文字以上。国名・国の形容詞(Israeli等)・ありふれた語は除く(国名だけで同じ出来事とはみなせないため)"""
    mid, initial_count = set(), Counter()
    for key in keys:
        seen = set()
        for i, w in enumerate(_latin_words(key)):
            if not w[0].isupper():
                continue
            f = _fold_word(w)
            if len(f) < 4 or f in _GENERIC_CAPS or f in _STOPWORDS or _is_country_word(f):
                continue
            if i > 0:
                mid.add(f)
            seen.add(f)
        for f in seen:
            initial_count[f] += 1
    return frozenset(mid | {f for f, c in initial_count.items() if c >= 2})


def text_words(*texts):
    """見出し・event_keyに出てくるラテン文字の単語(比較用に小文字化・アクセント除去した集合)。"""
    out = set()
    for t in texts:
        out.update(_fold_word(w) for w in _latin_words(t))
    return out


def shares_entity(entities, *texts):
    """texts(見出しやevent_key)に、entities(extract_entitiesの結果)の固有名詞が1つでも出てくるか。"""
    return bool(entities) and bool(entities & text_words(*texts))


# ---------------------------------------------------------------------------
# 論説・コラム・分析記事の判定(大事件の代表記事には、事実を伝えるふつうの記事を選びたい)
# ---------------------------------------------------------------------------
_OPINION_URL_RE = re.compile(
    r"/(opinions?|editorials?|analysis|analyses|columns?|columnists?|commentary|comment|op-?eds?|blogs?|viewpoints?|"
    r"perspectives?|insight|letters?|voices?|ideas)(/|$|\?|-)", re.I)
_OPINION_TITLE_RES = [re.compile(p, re.I) for p in (
    r"^\s*(opinion|analysis|op-?ed|editorial|commentary|column|comment|view|viewpoint|perspective|explainer)\s*[:|\-–—]",
    r"\b(op-?ed|editorial board|our view|opinion)\b\s*[:|\-–—]?\s*$",
    r"^\s*what\b.{2,70}\b(must|should|needs? to|ought to)\b",
    r"^\s*(why|how)\b.{2,70}\b(must|should|needs? to|ought to)\b",
    r"^\s*(the )?(case (for|against)|a plea for|time to)\b",
    r"\b(must|should|needs? to)\s+(do|be|stop|start|change|learn|act|reckon|face)\b.*\bas long as\b",
    r"^\s*(is|are|can|could|should|will|does|do|why|how)\b[^.]{4,90}\?\s*$",
    r"^\s*(社説|論説|コラム|オピニオン|解説|分析|視点|寄稿)\s*[:：|｜\-–—]",
)]


def looks_like_opinion(title, url=""):
    """URLのパス(/opinion /analysis /column など)や見出しの型("Opinion:" "What X must do" 疑問形)から、
    論説・コラム・分析記事らしいかを判定する。ニュースの見出しを誤って除くより、見逃すほうを許す設計(迷ったらFalse)。"""
    u = (url or "")
    if u and "news.google.com" not in u and _OPINION_URL_RE.search(u.split("#")[0]):
        return True
    t = unicodedata.normalize("NFKC", title or "").strip()
    if not t:
        return False
    return any(r.search(t) for r in _OPINION_TITLE_RES)


def article_is_opinion(article):
    """記事(辞書)が論説らしいか。AIの判定(ai_is_opinion)・見出し・URLのどれかで判定する。"""
    if article.get("ai_is_opinion") is True:
        return True
    return looks_like_opinion(article.get("title", ""), article.get("final_url") or article.get("url", ""))


def event_rep_is_opinion(ev):
    """保存済みの大事件の代表記事(関連記事の先頭)が論説らしく、かつ他に論説でない関連記事があるときTrue
    (代表を選び直せる場合だけ。全部論説なら作り直しても同じなので、毎回やり直さない)。"""
    arts = [a for a in (ev.get("articles") or []) if isinstance(a, dict)]
    if len(arts) < 2:
        return False
    op = [looks_like_opinion(a.get("originalTitle") or a.get("title", ""), "") for a in arts]
    return op[0] and not all(op)


# ---------------------------------------------------------------------------
# 同じ話の重複(言語が違うだけの2本のピンなど)の判定
# ---------------------------------------------------------------------------
def _caps_words(key):
    """event_keyの中の固有名詞らしい単語(大文字始まり。国名・形容詞・ありふれた語を除く)。"""
    out = set()
    for i, w in enumerate(_latin_words(key)):
        if i == 0 or not w[0].isupper():   # 先頭の語は文頭の大文字(Heavy, Policeなど)と区別できないので見ない
            continue
        f = _fold_word(w)
        if len(f) < 4 or f in _GENERIC_CAPS or f in _STOPWORDS or _is_country_word(f):
            continue
        out.add(f)
    return out


def story_signature(key, country=""):
    return {"tokens": key_tokens(key), "caps": frozenset(_caps_words(key)), "country": country or ""}


def same_story(a, b, entity_freq=None, max_entity_freq=4):
    """2つのsignature(story_signature)が同じ話か。
    ・国が違えば別の話。同じ国で、event_keyが同じ出来事(単語の重なり)なら同じ話
    ・そうでなくても、同じ国で、固有名詞(Lviv, Hamasなど)を共有し、さらに共通語が合計2語以上あれば同じ話
      (例: "Russian drone debris damages building in Lviv" と "Shahed missile hits building in Lviv")。
      entity_freqを渡すと、多くのkeyに出る固有名詞(Trumpなど=話題であって出来事の目印にならない)は除く。"""
    ta, tb = a["tokens"], b["tokens"]
    if a["country"] and b["country"] and a["country"] != b["country"]:
        return False
    if len(ta) >= 2 and len(tb) >= 2 and keys_match(ta, tb):
        # 地名・人名がどちらにもあって1つも重ならないなら別の話("Heavy rain floods Lagos" と "... Abuja")
        return not (a["caps"] and b["caps"] and not (a["caps"] & b["caps"]))
    if not a["country"]:
        return False
    shared_caps = {c for c in (a["caps"] & b["caps"])
                   if entity_freq is None or entity_freq.get(c, 0) <= max_entity_freq}
    if not shared_caps:
        return False
    shared_tokens = ta & tb
    return len(shared_tokens) >= 2 or len(shared_caps) >= 2


def build_entity_freq(signatures):
    freq = Counter()
    for s in signatures:
        freq.update(s["caps"])
    return freq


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


# ---------------------------------------------------------------------------
# 英語の見出しを、AIを使わずに束ねる(固有名詞と単語の重なり)
# ---------------------------------------------------------------------------
# 見出しはevent_keyより語数が多く、タイトルケースで大文字だらけのこともあるので、Jaccardではなく
# 「意味のある語が何語重なるか」と「短いほうに対する割合」で判定する。迷ったら束ねない
# (違う話を混ぜると国数が水増しされるため)。
_HEADLINE_NOISE = {
    "say", "says", "said", "new", "news", "live", "update", "updates", "latest", "how", "what", "why", "who", "when",
    "where", "will", "would", "could", "can", "may", "might", "report", "reports", "police", "man", "woman", "men",
    "women", "people", "kill", "kills", "killed", "dead", "dies", "die", "death", "year", "years", "day", "days",
    "week", "month", "today", "first", "last", "more", "than", "out", "up", "down", "off", "back", "set", "get",
    "gets", "take", "takes", "make", "makes", "here", "this", "that", "these", "those", "it", "not", "no", "but",
    "was", "were", "been", "being", "he", "she", "they", "we", "you", "i", "about", "against", "before", "during",
    "under", "between", "government", "minister", "president", "court", "case", "video", "watch", "photos",
    "world", "national", "local", "city", "state", "country", "top", "big", "major", "two", "three", "one",
    "announce", "announces", "announced", "meet", "meets", "talk", "talks", "plan", "plans", "call", "calls", "warn",
    "warns", "face", "faces", "show", "shows", "leader", "official", "officials",
}
_HEADLINE_NOISE_STEMS = {_stem(w) for w in _HEADLINE_NOISE | _STOPWORDS}


_DEMONYM_COUNTRY = {
    "french": "フランス", "british": "イギリス", "american": "アメリカ", "dutch": "オランダ", "swiss": "スイス",
    "irish": "アイルランド", "greek": "ギリシャ", "polish": "ポーランド", "spanish": "スペイン", "turkish": "トルコ",
    "korean": "韓国", "chinese": "中国", "japanese": "日本", "russian": "ロシア", "ukrainian": "ウクライナ",
    "israeli": "イスラエル", "iranian": "イラン", "iraqi": "イラク", "indian": "インド", "german": "ドイツ",
    "italian": "イタリア", "brazilian": "ブラジル", "mexican": "メキシコ", "canadian": "カナダ",
    "australian": "オーストラリア", "egyptian": "エジプト", "saudi": "サウジアラビア",
}


def _country_of_word(word):
    w = _fold_word(word)
    return COUNTRY_ALIASES.get(w) or _DEMONYM_COUNTRY.get(w)


def headline_signature(title):
    """見出し1本を、比較用の (内容語, 固有名詞らしい語, 出てくる国) にする。"""
    tokens, caps, countries = set(), set(), set()
    for w in _latin_words(title or ""):
        country = _country_of_word(w)
        if country and w != "us":
            countries.add(country)
            continue
        folded = _fold_word(w)
        stem = _stem(folded)
        if len(stem) < 2 or stem in _HEADLINE_NOISE_STEMS or _is_country_word(folded):
            continue
        tokens.add(stem)
        if w[0].isupper() and stem not in _GENERIC_STEMS:
            caps.add(stem)
    return {"tokens": frozenset(tokens), "caps": frozenset(caps), "countries": frozenset(countries)}


def headlines_match(a, b):
    """2つの headline_signature が同じ出来事らしいか。
    ・固有名詞を含む3語以上が重なる、または
    ・固有名詞+小文字の普通の語(coalition など)の2語が重なり、短いほうの半分以上を占める
      (人名の「姓+名」だけが重なる別の話は束ねない)。"""
    if a["countries"] and b["countries"] and not (a["countries"] & b["countries"]):
        return False
    shared = a["tokens"] & b["tokens"]
    proper = shared & a["caps"] & b["caps"]
    if len(shared) < 2 or not proper:
        return False
    ratio = len(shared) / max(1, min(len(a["tokens"]), len(b["tokens"])))
    if len(shared) >= 3:
        return ratio >= 0.45
    return bool(shared - proper) and ratio >= 0.5


def _headline_key(members, core):
    """英語の見出しのまとまりに付けるevent_key。いちばん短い見出しから、共通する語を元の表記のまま拾う。"""
    title = min((m[1].get("title", "") for m in members), key=lambda t: (len(t), t))
    words, seen = [], set()
    for w in _latin_words(title):
        stem = _stem(_fold_word(w))
        if (stem in core or _country_of_word(w)) and stem not in seen:
            seen.add(stem)
            words.append(w)
    if len(words) < 3:
        words = _latin_words(title)
    return " ".join(words[:8])


def cluster_headlines(articles, key_clusters):
    """event_keyを持たない英語の記事を、まずkeyのあるまとまり(key_clusters)に寄せ、残りは見出しどうしで束ねる。
    key_clusters は cluster_by_event_key の戻り値(この関数が記事を足す)。新しいまとまりを加えたリストを返す。"""
    anchors = []
    for c in key_clusters:
        sigs = [headline_signature(a.get("ai_event_key", "")) for a in c["articles"]]
        anchors.append((c, sigs, c["articles"][0].get("ai_event_key", "")))

    groups = []   # [(signature, article), ...] のリスト
    for a in articles:
        sig = headline_signature(a.get("title", ""))
        if len(sig["tokens"]) < 3:
            continue
        target = None
        for c, sigs, key in anchors:
            for k in sigs:
                shared = k["tokens"] & sig["tokens"]
                if (len(shared) >= 2 and shared & k["caps"] and len(shared) >= 0.6 * len(k["tokens"])
                        and not (k["countries"] and sig["countries"] and not k["countries"] & sig["countries"])):
                    target = (c, key)
                    break
            if target:
                break
        if target:
            target[0]["articles"].append({**a, "ai_event_key": target[1]})
            continue
        for g in groups:
            # 先頭(核)の見出しと合うものだけを足す(AとB、BとCが似ているだけでAとCがつながるのを防ぐ)
            if headlines_match(g[0][0], sig):
                g.append((sig, a))
                break
        else:
            groups.append([(sig, a)])

    out = list(key_clusters)
    for g in groups:
        if len(g) < 2:
            continue
        counts = Counter(t for sig, _ in g for t in sig["tokens"])
        core = {t for t, n in counts.items() if n * 2 >= len(g)}
        key = _headline_key(g, core)
        out.append({"token_sets": [key_tokens(key)],
                    "articles": [{**a, "ai_event_key": key} for _, a in g]})
    return out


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
        # 取得元フィードの国(_country_label)は「報じた国」であって起きた場所ではないので使わない。
        # 分からなければ空のままにして、要約の段階でAIに場所を聞く。
        place = _majority([a.get("ai_country", "") for a in members])

    # 代表記事の候補: 英語フィードの記事を優先(取得に失敗したら次の候補へ)
    seen_urls = set()
    candidates = []
    # 代表記事の候補: 論説・コラムより事実を伝える記事を先に、その中で英語フィードを先に
    for a in sorted(members, key=lambda x: (1 if article_is_opinion(x) else 0, 0 if _is_english_feed(x) else 1)):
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
        "candidates": candidates[:5],
        "related": related,
        "member_urls": {a.get("url") for a in members if a.get("url")},
        "sources": sources,
        "entities": extract_entities([a.get("ai_event_key", "") for a in members]),
    }


TIER_ORDER = {"major": 0, "big": 1, "notable": 2}


def tier_for(countries_count):
    """国数から段階を決める(特大=major / 大事件=big / 注目=notable)。注目にも満たなければNone。"""
    if countries_count >= BIG_EVENT_MAJOR_COUNTRIES:
        return "major"
    if countries_count >= BIG_EVENT_MIN_COUNTRIES:
        return "big"
    if countries_count >= NOTABLE_EVENT_MIN_COUNTRIES:
        return "notable"
    return None


def _event_id(key):
    return "evt-" + hashlib.sha1(normalize_key(key).encode("utf-8")).hexdigest()[:10]


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def _cluster_countries(cluster):
    out = []
    for a in cluster["articles"]:
        c = a.get("_gl") or a.get("_country_label")
        if c and c not in out:
            out.append(c)
    return out


def _cluster_key(cluster):
    return _majority([a.get("ai_event_key", "").strip() for a in cluster["articles"]])


def merge_clusters(clusters, groups):
    """groups(同じ出来事だとAIが答えた clusters の番号の組)に従ってまとまりを合体する。番号の取り違えで
    無関係な話がつながらないよう、組の中で単語を1つも共有しないものどうしは合体しない。"""
    parent = list(range(len(clusters)))
    words = [frozenset().union(*c["token_sets"]) for c in clusters]

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for group in groups or []:
        if not isinstance(group, list):
            continue
        ids = [i for i in group if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(clusters)]
        for n, i in enumerate(ids):
            for j in ids[n + 1:]:
                if words[i] & words[j]:
                    parent[find(j)] = find(i)

    merged = {}
    for i, c in enumerate(clusters):
        m = merged.setdefault(find(i), {"token_sets": [], "articles": []})
        m["token_sets"] += c["token_sets"]
        m["articles"] += c["articles"]
    return list(merged.values())


def log_top_clusters(clusters, limit=EVENT_LOG_TOP_CLUSTERS):
    """国数の多いまとまりを上位からログに出す(大事件が0件のときに、どこまで届いていたかを確かめる)。"""
    ranked = sorted(clusters, key=lambda c: (-len(_cluster_countries(c)), -len(c["articles"])))[:limit]
    for n, c in enumerate(ranked, 1):
        countries = _cluster_countries(c)
        titles = " / ".join(a.get("title", "")[:60] for a in c["articles"][:2])
        print(f"  [CLUSTER] {n}. {len(countries)}カ国 [{','.join(countries)}] "
              f"key='{normalize_key(_cluster_key(c))}' 例: {titles}")


def detect_big_event_clusters(top_articles, threshold=None, merge_groups=None):
    """国別トップニュースの記事から、NOTABLE_EVENT_MIN_COUNTRIES カ国以上にまたがるまとまりを返す(describe_cluster済み)。
    ai_event_key のある記事はkeyで束ね、keyの無い英語フィードの記事は見出しの重なりで束ねる。
    merge_groups([{"key", "countries"}, ...]) があれば、言い回しの違う同じ出来事を合体してから国数を数える。"""
    clusters = cluster_by_event_key(top_articles, threshold)
    unkeyed = [a for a in top_articles if not a.get("ai_event_key") and _is_english_feed(a)]
    if unkeyed:
        clusters = cluster_headlines(unkeyed, clusters)
    if merge_groups and len(clusters) > 1:
        clusters = sorted(clusters, key=lambda c: (-len(_cluster_countries(c)),
                                                   min(a.get("_rank", 0) for a in c["articles"])))
        groups = merge_groups([{"key": _cluster_key(c), "countries": _cluster_countries(c)} for c in clusters])
        before = len(clusters)
        clusters = merge_clusters(clusters, groups)
        print(f"  [EVENT] 言い回しの違う同じ出来事を合体: {before} -> {len(clusters)}まとまり")
    log_top_clusters(clusters)
    described = [describe_cluster(c) for c in clusters]
    return [d for d in described if len(d["countries"]) >= NOTABLE_EVENT_MIN_COUNTRIES]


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
            **{k: matched[k] for k in ("placeJa", "tz", "titleVerified", "verifyTries") if matched and matched.get(k)},
            "_place": d["place"],
            "_candidates": d["candidates"],
            # 固有名詞による同一判定用(ローカル枠からの除外に使う)。前回までの分も引き継ぐ。
            "keyEntities": sorted(set(d.get("entities") or ()) | set((matched or {}).get("keyEntities") or ())),
            # 前回の分が未翻訳(原題のまま)・要約なしなら、凍結せずに作り直す
            # 保存済みの代表記事が論説で、今回は論説でない候補があるときも作り直す
            "_needs_summary": (event_needs_repair(matched)
                               or (event_rep_is_opinion(matched) and any(not article_is_opinion(c) for c in d["candidates"]))
                               ) if matched else True,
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
        kept["tier"] = tier_for(int(kept.get("countriesCount") or 0)) or "notable"  # 旧しきい値で付いた段階も付け直す
        events.append(kept)

    # 並び順: 段階(特大→大事件→注目)、その中で急上昇(国数が増えた・新しく出た)を上に、さらに国数の多い順
    # 同じ話が別々のまとまり・前回の大事件として並んでいたら1つにまとめる(新規どうし・新規と前回・前回どうし)
    events = merge_similar_events(events)

    events.sort(key=lambda e: (TIER_ORDER.get(e.get("tier"), 9), not e.get("rising"),
                               -int(e.get("countriesCount") or 0), -int(e.get("sourcesCount") or 0)))
    return events[:EVENT_MAX_DISPLAY]


# ---------------------------------------------------------------------------
# 大事件どうしの統合(同じ話が、言語違い等でkeyが割れて複数のまとまりになったものを1つにする)
# ---------------------------------------------------------------------------
# 条件: 固有名詞(人名・組織名など。国名・形容詞・ありふれた語は除く)を共有し、かつ
#       「同じ国・場所」または「ありふれていない共通語が2語以上」。
# 固有名詞が違えば、同じ国の話でも統合しない("Earthquake hits Turkey" と "Turkey election")。
EVENT_MERGE_MAX_ENTITY_FREQ = 4   # これより多くの大事件に出る固有名詞(Trumpなど)は話題であって目印にならない
_GENERIC_STEMS = {_stem(w) for w in _GENERIC_CAPS} | {"government", "govern"}


def _key_words_caps(key):
    """event_keyの大文字始まりの語を (先頭以外, 先頭) に分けて返す(国名・ありふれた語は除く)。
    先頭の語は文頭の大文字と区別できないので別枠にする。"""
    mid, first = set(), set()
    for i, w in enumerate(_latin_words(key)):
        if not w[0].isupper():
            continue
        f = _fold_word(w)
        if len(f) < 4 or f in _GENERIC_CAPS or f in _STOPWORDS or _is_country_word(f):
            continue
        (first if i == 0 else mid).add(f)
    return mid, first


def _event_entity_sets(ev):
    """(確かな固有名詞, 先頭語だけの候補)。keyEntitiesは確かなものとして扱う。"""
    mid, first = _key_words_caps(ev.get("eventKey") or "")
    sure = set(ev.get("keyEntities") or ()) | mid
    return sure, first - sure


def _event_country_stems(ev):
    """eventKeyや場所名に出てくる国名・国の形容詞を、先頭5文字(Israel/Israeli→israe)にそろえた集合。"""
    texts = [ev.get("eventKey") or ""]
    loc = ev.get("location")
    if isinstance(loc, dict):
        texts.append(loc.get("name") or "")
    texts.append(ev.get("_place") or "")
    out = set()
    for t in texts:
        for w in _latin_words(t):
            f = _fold_word(w)
            if len(f) >= 4 and _is_country_word(f):
                out.add(f[:5])
    return out


def _event_place_name(ev):
    loc = ev.get("location")
    name = loc.get("name") if isinstance(loc, dict) else ""
    return " ".join(unicodedata.normalize("NFKC", name or "").casefold().split())


def _shared_entities(a, b, freq):
    sa, fa = a["ent"]
    sb, fb = b["ent"]
    shared = (sa & (sb | fb)) | (sb & fa)
    return {e for e in shared if freq.get(e, 0) <= EVENT_MERGE_MAX_ENTITY_FREQ}


def events_same_story(a, b, freq):
    """a, b は _merge_view の結果。同じ話か。"""
    if not _shared_entities(a, b, freq):
        return False
    pa, pb = a["place"], b["place"]
    if pa and pb and pa == pb:
        return True
    if a["countries"] & b["countries"]:
        return True
    shared = {t for t in (a["tokens"] & b["tokens"]) if t not in _GENERIC_STEMS}
    return len(shared) >= 2


def _merge_view(ev):
    return {"ent": _event_entity_sets(ev), "tokens": key_tokens(ev.get("eventKey")),
            "place": _event_place_name(ev), "countries": _event_country_stems(ev)}


def _parse_dt(value):
    if not value:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _earlier(x, y):
    """古い方のfirstSeenAt(文字列のまま返す)。片方が読めなければもう片方。"""
    dx, dy = _parse_dt(x), _parse_dt(y)
    if dx and dy:
        return x if dx <= dy else y
    return x or y


def _later(x, y):
    dx, dy = _parse_dt(x), _parse_dt(y)
    if dx and dy:
        return x if dx >= dy else y
    return x or y


def _dedupe_urls(items):
    seen, out = set(), []
    for it in items:
        url = it.get("url") if isinstance(it, dict) else None
        if url and url in seen:
            continue
        if url:
            seen.add(url)
        out.append(it)
    return out


def _pick_related(articles):
    """先頭(代表記事)は変えず、残りは国ごとに1本ずつ→足りなければ残りで埋める(最大 EVENT_MAX_RELATED_ARTICLES 件)。"""
    arts = _dedupe_urls([a for a in articles if isinstance(a, dict)])
    if not arts:
        return []
    out, used, countries = [arts[0]], {id(arts[0])}, {arts[0].get("country")}
    for second_pass in (False, True):
        for a in arts:
            if len(out) >= EVENT_MAX_RELATED_ARTICLES:
                break
            if id(a) in used or (not second_pass and a.get("country") in countries):
                continue
            used.add(id(a))
            countries.add(a.get("country"))
            out.append(a)
    return out


def _source_names(ev):
    names = {str(a.get("sourceName", "")).casefold() for a in ev.get("articles") or [] if isinstance(a, dict)}
    return {n for n in names if n}


def merge_two_events(primary, other):
    """primary(国数が多く、同数なら古いもの)にotherを統合した新しい辞書を返す。
    id・eventKey・日本語タイトル/要約・場所はprimaryを引き継ぐ。"""
    m = dict(primary)
    countries = list(primary.get("countries") or [])
    for c in other.get("countries") or []:
        if c not in countries:
            countries.append(c)
    m["countries"] = countries
    m["countriesCount"] = len(countries)
    m["tier"] = tier_for(len(countries)) or primary.get("tier") or "notable"
    # 媒体数: 正確な媒体名は関連記事分しか残っていないので、primaryの数に、otherのうち新しい媒体名を足す
    p_names = _source_names(primary)
    extra = len(_source_names(other) - p_names)
    m["sourcesCount"] = max(int(primary.get("sourcesCount") or 0) + extra, len(countries))
    m["firstSeenAt"] = _earlier(primary.get("firstSeenAt"), other.get("firstSeenAt"))
    m["lastSeenAt"] = _later(primary.get("lastSeenAt"), other.get("lastSeenAt"))
    m["articles"] = _pick_related((primary.get("articles") or []) + (other.get("articles") or []))
    m["keyEntities"] = sorted(set(primary.get("keyEntities") or ()) | set(other.get("keyEntities") or ()))
    if not isinstance(m.get("location"), dict) and isinstance(other.get("location"), dict):
        m["location"] = other["location"]
    m["rising"] = bool(primary.get("rising") or other.get("rising")
                       or len(countries) > int(primary.get("countriesCount") or 0))
    if primary.get("_candidates") is not None or other.get("_candidates") is not None:
        m["_candidates"] = _dedupe_urls(list(primary.get("_candidates") or []) + list(other.get("_candidates") or []))[:5]
    if not m.get("_place") and other.get("_place"):
        m["_place"] = other["_place"]
    for flag in ("_needs_summary", "_needs_location"):
        if flag in primary:
            m[flag] = primary[flag]
    return m


def merge_similar_events(events):
    """同じ話の大事件を統合して返す(順序は呼び出し側で並べ直す)。何も統合しなければ同じ内容のリスト。"""
    items = [e for e in events if isinstance(e, dict)]
    if len(items) < 2:
        return list(items)
    views = [_merge_view(e) for e in items]
    freq = Counter()
    for v in views:
        freq.update(v["ent"][0] | v["ent"][1])

    def rank(e):
        return (-int(e.get("countriesCount") or 0), _parse_dt(e.get("firstSeenAt")) is None,
                str(e.get("firstSeenAt") or ""))

    order = sorted(range(len(items)), key=lambda i: rank(items[i]))
    result = []   # [event, view]
    for i in order:
        ev, view = items[i], views[i]
        target = next((r for r in result if events_same_story(r[1], view, freq)), None)
        if target is None:
            result.append([ev, view])
            continue
        target[0] = merge_two_events(target[0], ev)
        target[1] = _merge_view(target[0])
        target[1]["ent"] = (target[1]["ent"][0] | view["ent"][0], target[1]["ent"][1] | view["ent"][1])
        target[1]["countries"] |= view["countries"]
    # 統合で固有名詞・国が増えて、新たに同じ話になったものがないか(結果どうしを再確認)
    changed = True
    while changed and len(result) > 1:
        changed = False
        for x in range(len(result)):
            for y in range(x + 1, len(result)):
                if events_same_story(result[x][1], result[y][1], freq):
                    a, b = result[x], result[y]
                    if rank(b[0]) < rank(a[0]):
                        a, b = b, a
                    merged = merge_two_events(a[0], b[0])
                    view = _merge_view(merged)
                    view["ent"] = (view["ent"][0] | a[1]["ent"][0] | b[1]["ent"][0],
                                   view["ent"][1] | a[1]["ent"][1] | b[1]["ent"][1])
                    view["countries"] |= a[1]["countries"] | b[1]["countries"]
                    result[x] = [merged, view]
                    del result[y]
                    changed = True
                    break
            if changed:
                break
    return [r[0] for r in result]


def event_needs_repair(ev):
    """大事件のタイトルが日本語になっていない、または要約が空ならTrue(AIが使えなかった回の取りこぼし)。"""
    if not isinstance(ev, dict):
        return True
    return needs_japanese_title(ev.get("title")) or not (ev.get("summary") or "").strip()


def public_event(ev):
    """JSONに書き出す形(先頭が "_" の内部用キーを除く)にする。"""
    return {k: v for k, v in ev.items() if not k.startswith("_")}
