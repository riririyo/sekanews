# -*- coding: utf-8 -*-
"""
jatext.py
=========
「このタイトルは日本語になっているか」を判定する小さな道具(2026-12 修復ステップ用)。
AIが使えなかった回に原題(スペイン語・ロシア語・トルコ語など)のまま公開された記事・大事件を、
次回以降に見つけて直すために使う。
"""

import re
import unicodedata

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


# ---------------------------------------------------------------------------
# 文字の混ざり(「バルパラíso」のように、1つの単語の途中でカタカナとラテン文字がつながったもの)
# ---------------------------------------------------------------------------
_LAT = "A-Za-zÀ-ÖØ-öø-ɏ"
_ACC = "À-ÖØ-öø-ɏ"            # アクセント付きの文字
_KATA = "ァ-ヺー"
_OTHER = "Ͱ-ӿ가-힣"            # ギリシャ・キリル・ハングル
_MIXED = re.compile(
    f"[{_KATA}]+(?!(?:km|cm|mm|kg|mg|ml|kw)(?![{_LAT}]))[a-zß-öø-ɏ][{_LAT}]*"   # バルパラíso / バルパラiso
    f"|[{_KATA}]+[{_LAT}]*[{_ACC}][{_LAT}]*"                                       # カタカナ+アクセント付き
    f"|[{_LAT}]*[{_ACC}][{_LAT}]*[{_KATA}]+"                                       # Córdoバ
    f"|[{_KATA}]+[{_OTHER}]+|[{_OTHER}]+[{_KATA}]+")


def mixed_script_words(text):
    """1語の中で文字の種類が混ざっている部分の一覧(無ければ空)。「iPhoneケース」「Tシャツ」「eスポーツ」は混ざりではない。"""
    return _MIXED.findall(text or "")


def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).casefold()


def restore_latin_words(text, source):
    """AIが直せなかった混ざりの最後の手段: 混ざった部分を、原文にある元の単語(例 "Valparaíso")に置き換える。
    原文に当たる単語が無ければそのまま。"""
    words = re.findall(f"[{_LAT}]{{3,}}", unicodedata.normalize("NFC", source or ""))

    def replace(m):
        latin = re.search(f"[{_LAT}]+", m.group(0))
        if not latin or len(latin.group(0)) < 2:
            return m.group(0)
        frag, head = _fold(latin.group(0)), latin.start() == 0
        for w in words:
            folded = _fold(w)
            if len(folded) > len(frag) and (folded.startswith(frag) if head else folded.endswith(frag)):
                return w
        return m.group(0)

    return _MIXED.sub(replace, text or "")
