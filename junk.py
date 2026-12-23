# -*- coding: utf-8 -*-
"""
junk.py
=======
ニュースではないもの(写真素材の販売ページ・写真ギャラリー・人道支援の報告書置き場)と、
過去の振り返り・公開日が古すぎるものを見分ける。AIに渡す前に落とすので、AIの枠も使わない。

Google Newsの項目はURLが中継URLなので、主に媒体名(RSSのsource)と見出しで判定する。
"""

import re
from datetime import datetime, timedelta, timezone

from config import ITEM_MAX_AGE_HOURS

# 媒体名がこれらを含むものは記事ではない(写真素材・報告書の置き場)
_JUNK_SOURCES = re.compile(
    r"reuters\s*connect|reliefweb|shutterstock|alamy|^getty images$|^istock|depositphotos|dreamstime",
    re.IGNORECASE)
_JUNK_URLS = re.compile(
    r"reutersconnect\.com|reliefweb\.int|shutterstock\.com|alamy\.com|gettyimages\.|"
    r"/(?:photo-?gallery|photogallery|in-pictures|fotogaleria)/",
    re.IGNORECASE)
_JUNK_TITLES = re.compile(
    r"\blicensable (?:picture|photo|video|image)|"
    r"\bpictures of the (?:day|week|month|year)\b|\bphotos of the (?:day|week|month|year)\b|"
    r"\bphoto gallery\b|\bstock (?:photo|image|footage)s?\b.*\bdownload\b|"
    r"^(?:in pictures|in photos|photos|gallery|fotogaler[íi]a|galeria de fotos)\s*[:|]|"
    r"[:|–—-]\s*(?:in pictures|in photos|fotogaler[íi]a)\s*$|"
    r"\breuters connect\b|ライセンス可能な(?:写真|画像|動画)",
    re.IGNORECASE)


# 今のニュースではないもの(「歴史上の今日」「今日は何の日」などの振り返り)
_HISTORY_TITLES = re.compile(
    r"\b(?:today|this (?:day|week|month)) in (?:\w+ )?history\b|"
    r"^on this day\b|\bon this day in (?:history|\d{4})\b|[:|–—-]\s*on this day\s*$|"
    r"\b(?:un d[íi]a como hoy|tal d[íi]a como hoy|hoy en la historia)\b|^efem[ée]rides\b|"
    r"\bce jour-l[àa]\s*[:|–—-]|^ce jour-l[àa]\b|[çc]a s['’]est pass[ée] (?:un|le|ce)\b|[ée]ph[ée]m[ée]ride|"
    r"\b(?:hoje na hist[óo]ria|neste dia na hist[óo]ria|accadde oggi|tarihte bug[üu]n|kalenderblatt|"
    r"vandaag in de geschiedenis|hari ini dalam sejarah|ng[àa]y n[àa]y n[ăa]m x[ưu]a|kartka z kalendarza)\b|"
    r"(?:этот|в этот) день в истории|цей день в історії|في مثل هذا اليوم|"
    r"今日は何の日|きょうは何の日|歴史上の今日|[历歷]史上的今天|오늘의 역사|역사 속 오늘",
    re.IGNORECASE)


def is_junk(title="", source="", url=""):
    """記事ではないもの(写真素材・ギャラリー・報告書置き場)ならTrue。"""
    return bool(_JUNK_SOURCES.search((source or "").strip())
                or _JUNK_URLS.search(url or "")
                or _JUNK_TITLES.search((title or "").strip())
                or _HISTORY_TITLES.search((title or "").strip()))


def is_too_old(published_at, now=None):
    """公開日時(ISO8601)が ITEM_MAX_AGE_HOURS より古ければTrue。日時が無い・読めないものはFalse。"""
    if not published_at or not isinstance(published_at, str):
        return False
    try:
        dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - dt > timedelta(hours=ITEM_MAX_AGE_HOURS)
