# -*- coding: utf-8 -*-
"""
article_body.py
===============
選ばれた記事(と大事件の代表記事)のページを1回だけ取得して、
  ・本文テキスト(AIに要約させる材料。先頭 ARTICLE_BODY_MAX_CHARS 文字だけ)
  ・og:image(サムネイル画像のURL)
を取り出す(2026-12 v2)。

- 本文の抽出は trafilatura を使い、使えない/失敗したときは簡易的な段落抽出にフォールバックする。
- 本文そのものはnews_data.jsonに保存しない(著作権への配慮)。ここで返す本文はAIに渡すためだけに使う。
- Google Newsの中継URLの解決は resolver(pipeline._resolve_google_news_url)を呼び出し側から渡す。
"""

import re
from html.parser import HTMLParser

import requests

from config import (
    ARTICLE_BODY_MAX_CHARS,
    ARTICLE_BODY_MIN_CHARS,
    ARTICLE_FETCH_MAX_BYTES,
    ARTICLE_FETCH_TIMEOUT_SEC,
    RESOLVE_GOOGLE_NEWS_URLS,
)

try:  # trafilatura が入っていない環境でも、簡易抽出で動き続ける
    import trafilatura
except Exception:  # pragma: no cover - 環境依存
    trafilatura = None

# Google Newsの中の人にbotだと弾かれないよう、普通のブラウザっぽいUser-Agentを付ける。
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",   # brは展開できる保証が無いので頼まない
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


def headers_for(lang=""):
    """フィードの言語(例 "ja" "es-419" "pt-BR")に合わせたAccept-Languageを付けたヘッダー。"""
    headers = dict(BROWSER_HEADERS)
    lang = (lang or "").strip()
    if lang and lang.lower() != "en-us":
        base = lang.split("-")[0]
        parts = [lang] + ([f"{base};q=0.9"] if base != lang else []) + (["en;q=0.7"] if base != "en" else [])
        headers["Accept-Language"] = ",".join(parts)
    return headers

# og:image(SNSシェア用画像)のURLを抜き出す正規表現。属性の順番が逆のサイトにも対応する。
_OG_IMAGE_PATTERNS = [
    re.compile(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', re.IGNORECASE),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', re.IGNORECASE),
]


def valid_http_url(url):
    return isinstance(url, str) and (url.startswith("http://") or url.startswith("https://"))


def extract_og_image(html):
    """HTMLからog:imageのURLを返す(無ければNone)。http/https以外は弾く。"""
    head = (html or "")[:200000]
    for pattern in _OG_IMAGE_PATTERNS:
        m = pattern.search(head)
        if m:
            img = m.group(1).strip().replace("&amp;", "&")
            if valid_http_url(img):
                return img
    return None


# ---------------------------------------------------------------------------
# 本文抽出
# ---------------------------------------------------------------------------
class _ParagraphParser(HTMLParser):
    """<p>の中の文章だけを集める簡易パーサー(trafilaturaが使えない時のフォールバック)。"""

    _SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paragraphs = []
        self._skip_depth = 0
        self._in_p = False
        self._buf = []

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag == "p" and self._skip_depth == 0:
            self._in_p = True
            self._buf = []

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag == "p" and self._in_p:
            text = " ".join("".join(self._buf).split())
            if text:
                self.paragraphs.append(text)
            self._in_p = False
            self._buf = []

    def handle_data(self, data):
        if self._in_p and self._skip_depth == 0:
            self._buf.append(data)


def simple_paragraph_extract(html, min_paragraph_chars=40):
    """HTMLの<p>から、ある程度長い段落だけをつなげて返す(広告・ナビの短い文言を除く)。"""
    parser = _ParagraphParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        pass
    paras = [p for p in parser.paragraphs if len(p) >= min_paragraph_chars]
    return "\n".join(paras)


def extract_body_text(html, url=None):
    """HTMLから記事本文を取り出し、先頭 ARTICLE_BODY_MAX_CHARS 文字に切って返す。
    ARTICLE_BODY_MIN_CHARS に満たない(=本文として使えない)場合は空文字を返す。"""
    text = ""
    if trafilatura is not None and html:
        try:
            text = trafilatura.extract(
                html, url=url, include_comments=False, include_tables=False, favor_precision=True
            ) or ""
        except Exception:
            text = ""
    if len(text.strip()) < ARTICLE_BODY_MIN_CHARS:
        fallback = simple_paragraph_extract(html)
        if len(fallback) > len(text):
            text = fallback
    text = text.strip()
    if len(text) < ARTICLE_BODY_MIN_CHARS:
        return ""
    return text[:ARTICLE_BODY_MAX_CHARS]


def _decode_html(raw, content_type):
    """バイト列をHTML文字列にする。Content-Type → <meta charset> → UTF-8 の順に文字コードを推定。"""
    charset = None
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.IGNORECASE)
    if m:
        charset = m.group(1)
    if not charset:
        m = re.search(rb'<meta[^>]+charset=["\']?([\w\-]+)', raw[:4096], re.IGNORECASE)
        if m:
            charset = m.group(1).decode("ascii", errors="ignore")
    for enc in (charset, "utf-8"):
        if not enc:
            continue
        try:
            return raw.decode(enc, errors="replace" if enc == "utf-8" else "strict")
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# 記事ページの取得
# ---------------------------------------------------------------------------
def fetch_article(url, resolver=None, lang=""):
    """記事のページを1回取得して、本文とog:imageを返す。
    戻り値: {"body": 本文(取れなければ""), "image": og:imageのURL or None, "reason": 理由コード}
    reason は診断用("ok" / "no_body" / "gnews_resolve_failed" / "http_403" / "timeout" など)。
    失敗は珍しくないので例外は投げず、パイプライン全体は止めない。"""
    result = {"body": "", "image": None, "reason": "invalid_url", "final_url": ""}
    if not valid_http_url(url):
        return result

    target_url = url
    if RESOLVE_GOOGLE_NEWS_URLS and "news.google.com" in url:
        resolved = resolver(url) if resolver else None
        if not resolved or not valid_http_url(resolved) or "news.google.com" in resolved:
            result["reason"] = "gnews_resolve_failed"
            return result
        target_url = resolved

    try:
        resp = requests.get(
            target_url, timeout=ARTICLE_FETCH_TIMEOUT_SEC, headers=headers_for(lang),
            allow_redirects=True, stream=True,
        )
        if resp.status_code != 200:
            result["reason"] = f"http_{resp.status_code}"
            resp.close()
            return result
        chunks, total = [], 0
        for part in resp.iter_content(chunk_size=16384):
            chunks.append(part)
            total += len(part)
            if total >= ARTICLE_FETCH_MAX_BYTES:
                break
        content_type = resp.headers.get("Content-Type", "")
        result["final_url"] = str(getattr(resp, "url", "") or target_url)  # 論説かどうかをURLのパスでも見る
        resp.close()
        html = _decode_html(b"".join(chunks), content_type)
    except requests.exceptions.Timeout:
        result["reason"] = "timeout"
        return result
    except requests.exceptions.SSLError:
        result["reason"] = "ssl_error"
        return result
    except requests.exceptions.ConnectionError:
        result["reason"] = "connection_error"
        return result
    except requests.exceptions.TooManyRedirects:
        result["reason"] = "too_many_redirects"
        return result
    except Exception as e:
        result["reason"] = f"other:{type(e).__name__}"
        return result

    result["image"] = extract_og_image(html)
    result["body"] = extract_body_text(html, url=target_url)
    result["reason"] = "ok" if result["body"] else "no_body"
    return result

