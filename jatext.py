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


# ---------------------------------------------------------------------------
# 見出しの掃除: 末尾の媒体名を落とす(index.html の cleanHeadline と同じ考え方)
# ---------------------------------------------------------------------------
_LEADING_BAIT = re.compile(r"^(見てください|ご覧ください|注目|WATCH|Watch)\s*[:：]\s*")
_TAIL_PAREN = re.compile(r"^(.*?)\s*[（(]([^（）()]*(?:[（(][^（）()]*[）)])?[^（）()]*)[）)]$")
_TAIL_PIPE = re.compile(r"^(.{8,}?)\s*[|｜]\s*([^|｜]{1,30})$")
_TAIL_DASH = re.compile(r"^(.{8,}?)(?:\s+[-—–]\s+|\s*[—–―]\s*)([^-—–―]{1,30})$")


def _outlet_key(text):
    t = re.sub(r"^the\s+", "", str(text or "").lower())
    t = re.sub(r"\.(com|net|org|co\.[a-z]{2}|co|il|in|uk|au)$", "", t)
    return "".join(c for c in t if unicodedata.category(c)[0] in "LN")


def _is_outlet(tail, source):
    t = str(tail or "").strip()
    if re.match(r"(媒体|出典|情報源)\s*[:：]", t) or re.fullmatch(r"オンライン|ニュース|速報|公式サイト", t):
        return True
    if re.fullmatch(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)+", t) and re.search(r"[A-Za-z]", t):
        return True
    a, b = _outlet_key(t), _outlet_key(source)
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) >= 4 and (a in b or b in a))


def clean_headline(title, source=""):
    """見出しの末尾の媒体名・区切りと、頭の「見てください：」を落とす。文の途中では切らない。
    媒体名と分からない括弧(「（公式）」「（79歳）」など)は残す。短くなりすぎる場合は元のまま。"""
    original = str(title or "").strip()
    t = _LEADING_BAIT.sub("", original)
    for _ in range(3):
        before = t
        m = _TAIL_PAREN.match(t)
        if m and _is_outlet(m.group(2), source):
            t = m.group(1)
        m = _TAIL_PIPE.match(t)
        if m:
            t = m.group(1)
        m = _TAIL_DASH.match(t)
        if m and _is_outlet(m.group(2), source):
            t = m.group(1)
        t = t.strip()
        if t == before:
            break
    return t if len(t) >= 6 else original


# ---------------------------------------------------------------------------
# よく出る固有名詞の定着した表記(AIへの指示と、訳し残し・誤表記の直しに使う)
# ---------------------------------------------------------------------------
# (原文での書き方, 日本語の表記, よくある誤表記)
NAME_TABLE = [
    (("Haifa", "Хайфа"), "ハイファ", ("海ファ",)),
    (("Kremlin", "Кремль"), "クレムリン", ("クリムリン",)),
    (("El Niño", "El Nino"), "エルニーニョ", ()),
    (("La Niña", "La Nina"), "ラニーニャ", ()),
    (("Zurich", "Zürich", "Zurigo"), "チューリヒ", ()),
    (("Geneva", "Genève", "Ginevra"), "ジュネーブ", ()),
    (("Kampala",), "カンパラ", ()),
    (("Hormuz",), "ホルムズ", ()),
    (("Gaza",), "ガザ", ()),
    (("Hezbollah",), "ヒズボラ", ()),
    (("Hamas",), "ハマス", ()),
    (("Netanyahu",), "ネタニヤフ", ()),
    (("Zelensky", "Zelenskyy", "Zelenski"), "ゼレンスキー", ()),
    (("Putin",), "プーチン", ()),
    (("Trump",), "トランプ", ()),
    (("Kyiv", "Kiev"), "キーウ", ()),
    (("Kharkiv",), "ハルキウ", ()),
    (("Zaporizhzhia", "Zaporizhia"), "ザポリージャ", ()),
    (("Los Zetas",), "ロス・セタス", ()),
    (("Valparaíso", "Valparaiso"), "バルパライソ", ()),
    (("Guayaquil",), "グアヤキル", ()),
    (("Medellín", "Medellin"), "メデジン", ()),
]


def _name_pattern(latin):
    # 前後に別のラテン文字の単語がある場合(社名・作品名の一部など)は置き換えない
    return re.compile(f"(?<![{_LAT}])(?<![{_LAT}] ){re.escape(latin)}(?![{_LAT}])(?! [{_LAT}])", re.IGNORECASE)


def name_hints(text):
    """原文に出てくる固有名詞の表記の指示(無ければ空文字)。"""
    found = [f"{forms[0]}={ja}" for forms, ja, _ in NAME_TABLE
             if any(re.search(f"(?<![{_LAT}]){re.escape(f)}(?![{_LAT}])", text or "", re.IGNORECASE) for f in forms)]
    return "表記: " + "、".join(found) if found else ""


def fix_names(text):
    """日本語の文に残った原語の固有名詞と、よくある誤表記を、定着した表記に直す。日本語でない文は変えない。"""
    t = str(text or "")
    if not (has_kana(t) or has_kanji(t)):
        return t
    for forms, ja, wrong in NAME_TABLE:
        for w in wrong:
            t = t.replace(w, ja)
        for f in forms:
            t = _name_pattern(f).sub(ja, t)
    return t
