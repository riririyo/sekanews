# -*- coding: utf-8 -*-
"""
jatext.py
=========
「このタイトルは日本語になっているか」を判定する小さな道具(2026-12 修復ステップ用)。
AIが使えなかった回に原題(スペイン語・ロシア語・トルコ語など)のまま公開された記事・大事件を、
次回以降に見つけて直すために使う。
"""

import re

_KANA = re.compile(r"[぀-ゟ゠-ヿｦ-ﾟ]")   # ひらがな・カタカナ(半角カナ含む)
_KANJI = re.compile(r"[㐀-䶿一-鿿]")


def has_kana(text):
    return bool(_KANA.search(text or ""))


def has_kanji(text):
    return bool(_KANJI.search(text or ""))


def needs_japanese_title(title, original_title="", country=""):
    """タイトルが日本語になっていなければTrue(空も True)。
    ・かなを含む → 日本語
    ・漢字だけ → 原題と同じで、かつ日本の記事でなければ中国語の原題のままとみなす
      (日本の記事の「米中貿易協議」のような漢字だけの見出しを、毎回直し続けないため)
    ・それ以外(英語・ロシア語・ハングルなど) → 日本語ではない"""
    t = (title or "").strip()
    if not t:
        return True
    if has_kana(t):
        return False
    if has_kanji(t):
        return t == (original_title or "").strip() and country != "日本"
    return True
