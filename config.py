# -*- coding: utf-8 -*-
"""
config.py
=========
地図×ニュースアプリのパイプライン設定。基本的にはこのファイルの数字・文字列を
いじるだけで挙動を調整できます。コードの中身(pipeline.py)は触らなくてOKです。
"""

import os

# ---------------------------------------------------------------------------
# ① AI (OpenAI互換のチャットAPIを、プロバイダ×モデルの順に試す。2026-12 v2)
# ---------------------------------------------------------------------------
# 上から順に試し、キー(環境変数 key_env)が無いプロバイダは黙ってスキップする。
# 今はGroqのキー(GROQ_API_KEY)だけでも必ず動く。GEMINI_API_KEY / OPENROUTER_API_KEY は
# 後から登録すれば自動で使われる(1社1アカウント。アカウントを増やして枠を増やす仕組みは作らない)。
# 1つのモデルが1日の上限・廃止(404)・認証エラー(401)になったら、その実行中は
# 「使い切り」扱いにして次のモデル/プロバイダへ回す(ai_client.py)。
# 注意: モデル名は各社で変わる(2026-08にGroqが llama-3.3-70b-versatile を、2026-12に llama-3.1-8b-instant を
#       廃止して404になった前例あり)。実行の最初に各社の /models で一覧を取り、載っていないモデルは
#       自動で外す(ai_client.AIClient.discover_models)ので、名前が古くなっても実行は止まらない。
#       各社のコンソール(Groq: console.groq.com / Gemini: aistudio.google.com / OpenRouter: openrouter.ai/models)
#       で最新のモデル名と無料枠を確認して書き換えること。
# model_options: モデル名の先頭一致で、リクエストにそのまま足す追加パラメータ。
#   gpt-ossは考える(reasoning)分も出力トークンに数えられるので、軽くして節約する。
# tpm: モデルごとの「1分あたりトークン数」の上限(Groq無料枠の公表値。2026-12時点の目安で要確認)。
#   ai_client はこの値の AI_TPM_SAFETY 倍を超えないよう、送る前に待つ(429を出させない)。載っていない
#   モデルは、レスポンスヘッダー x-ratelimit-remaining-tokens / x-ratelimit-reset-tokens だけで調整する。
#   Groqの無料枠は「モデルごと」に別枠なので、gpt-oss-120b(1日約20万トークン)が尽きたら次のモデル…と
#   回すことで1日の合計を増やせる。後ろ2つ(llama-4-scout 1日約50万・kimi-k2 約30万トークン)は
#   1日の枠が大きいので予備として足してある(名前が違っていても /models の確認で外れるだけで害は無い)。
AI_PROVIDERS = [
    {
        "name": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "models": [
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "moonshotai/kimi-k2-instruct-0905",
            # 予備の候補。/models の一覧に無ければ自動で外れる(名前は要確認)
            "qwen/qwen3.8-27b",
            "minimaxai/minimax-m2.7",
        ],
        "model_options": {"openai/gpt-oss": {"reasoning_effort": "low"}},
        "tpm": {
            "openai/gpt-oss-120b": 8000,
            "openai/gpt-oss-20b": 8000,
            "meta-llama/llama-4-scout-17b-16e-instruct": 30000,
            "moonshotai/kimi-k2-instruct-0905": 10000,
            "qwen/qwen3.8-27b": 6000,   # 公表値を未確認なので低めの目安
        },
    },
    {
        "name": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
        "models": ["gemini-flash-lite-latest"],
    },
    {
        "name": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
        "models": ["meta-llama/llama-3.3-70b-instruct:free"],
    },
]

# AI呼び出し1回の失敗(通信エラー・5xx・壊れたJSONなど)ごとのリトライ回数(モデルごと)
AI_MAX_RETRIES = 3

# 429(レート制限)のRetry-Afterがこの秒数以下(または無い)なら「1分あたりの上限」とみなし、
# その秒数(+少しのゆらぎ)だけ待って同じモデルで再試行する。この秒数を超える、または応答に
# 「1日の上限」(tokens per day / TPD / RPD など)を示す文言がある場合は、このモデルはこの実行中は
# 回復しないとみなして使い切り扱いにし、次のモデルへ回す。
# 2026-07-07: 本番でRetry-Afterが816秒なのに60秒だけ待って再試行を繰り返し、1バッチで6分を無駄にした前例。
# 2026-12-07: 逆に、Retry-After=13秒の「毎分の上限」で即「使い切り」にして全モデルを失った前例
#             (仕分け139/400件・要約ゼロ・タイトルが原題のまま公開された)。
AI_RETRY_GIVE_UP_THRESHOLD_SEC = 90
# 1回のリクエストで、429のために待って再試行する回数の上限(超えたらそのリクエストは次のモデルへ)
AI_RATE_LIMIT_MAX_WAITS = 6
# 429で待つときに足すゆらぎ(秒)の上限
AI_RETRY_JITTER_MAX_SEC = 1.0

# 送る前の待ち(ペーシング): 1分の上限(tpm)のうち使う割合と、送る前のトークン数の見積もり。
AI_TPM_SAFETY = 0.85
AI_CHARS_PER_TOKEN = 2.5           # 日本語・多言語の見出しが混ざるので、少し多めに見積もる
AI_DEFAULT_OUTPUT_TOKENS = 1500    # 呼び出し側が出力の見積もりを渡さなかったときの値
AI_MAX_PACING_WAIT_SEC = 65        # ペーシングで1回に待つ秒数の上限
# 使いたい順のモデルがこの秒数より長く待つ必要があるときは、毎分の枠が空いている別のモデルへ回す。
AI_SPREAD_WAIT_SEC = 8

# 見出し・要約を書く呼び出しと校閲(role="write")は、このモデルを優先し、毎分の枠が空くのをこの秒数まで待つ。
# 仕分け・出来事のキー付け(role="bulk")は、このモデルを後回しにして枠を残す。
AI_WRITER_MODEL = "openai/gpt-oss-120b"
AI_WRITER_MAX_WAIT_SEC = 25

# 実行の最初に各社の GET {base_url}/models でモデル一覧を取り、載っていないモデルを外す。
# 一覧が取れなかった(通信エラーなど)ときは、設定のモデルをそのまま使う。
AI_VERIFY_MODELS = True
AI_MODELS_LIST_TIMEOUT_SEC = 15

# AI呼び出し1回のタイムアウト秒数
AI_REQUEST_TIMEOUT_SEC = 60

# AI呼び出しは、無料枠の「毎分のトークン数」に引っかからないよう、1モデルにつき必ず1件ずつ
# (直列)で行う。並列にはしない(pipeline.py も順番に呼ぶ)。

# ---------------------------------------------------------------------------
# ①-b 1回の実行(2時間ごと)で扱う件数 (2026-12 v2)
# ---------------------------------------------------------------------------
# 見出し仕分け(AI・軽量)にかける見出し数の上限と、1回のリクエストにまとめる件数。
# 目安: 仕分け1回 約4千トークン × 8バッチ + 本文要約 約2.5千トークン × 十数件 = 1回 約6万トークン。
# 2026-12-07: 400件→250件。仕分けでAI枠を使い切り、選ばれた記事の要約・和訳が回らなかった前例があるため、
#             要約・和訳の分を残す(下の AI_TRIAGE_TOKEN_BUDGET も参照)。
MAX_TRIAGE_PER_RUN = 250
TRIAGE_BATCH_SIZE = 20
# 仕分けの出力の上限(max_tokens)= 件数×1件分 + 考える(reasoning)分の余裕
TRIAGE_OUTPUT_TOKENS_PER_ITEM = 120
TRIAGE_REASONING_MARGIN = 1500

# 仕分け枠のうち、国別トップニュース(大事件の判定用)に使う割合。残りがローカル候補。
# 2026-12-07: 注目(4カ国〜)も拾うため 0.5→0.6。仕分けの総数(MAX_TRIAGE_PER_RUN)は変えないので、AIの使用量はほぼ同じ
# (ローカル候補の仕分けが減る分、国別トップの仕分けが増えるだけ)。
TRIAGE_TOP_SHARE = 0.6

# 1回の実行でAIに使ってよいトークン数の目安(実際の usage の合計で数える)。
#   AI_TRIAGE_TOKEN_BUDGET: 仕分けがこれを超えたら、残りのバッチは回さず要約・和訳に枠を残す。
#   AI_RUN_TOKEN_BUDGET   : 修復ステップ(過去の未翻訳分の直し)は、全体がこれを超えたら次回に回す。
AI_TRIAGE_TOKEN_BUDGET = 70000
AI_RUN_TOKEN_BUDGET = 150000
# 1件あたりのトークン数の見積もり。予算を超えそうな回は、おすすめ度の低い記事から
# 「本文から要約」をやめて「見出しからまとめて要約」に切り替える(それでも足りなければ件数を減らす)。
AI_EST_TOKENS_BODY_SUMMARY = 2600
AI_EST_TOKENS_HEADLINE_SUMMARY = 300

# 見出しの校閲(原題・本文の抜粋と日本語の見出しを突き合わせる)。
AI_EST_TOKENS_VERIFY = 350          # 1件あたりのトークン数の見積もり
VERIFY_BATCH_SIZE = 10
VERIFY_OLD_MAX_PER_RUN = 30         # 地図に残っている未校閲の見出しを、1回の実行で校閲する件数
VERIFY_MAX_TRIES = 3                # 直せない見出しに何度もAIを使わない

# 実行時間の締め切り(開始からの秒数)。GitHub Actionsの40分制限に当たらないようにする。
# EVENTを過ぎたら出来事の数え直し(追加のAIパス)をやめる。SOFTを過ぎたら本文要約をやめて見出し要約にする。
# HARDを過ぎたらAIを呼ばずに書き出しへ進む。
# 2026-12: SOFT=14分だと、取得(約8分)+仕分け+出来事の判定だけで超えてしまい、本文要約が1件も実行されなかった。
RUN_EVENT_DEADLINE_SEC = 15 * 60
RUN_SOFT_DEADLINE_SEC = 18 * 60
RUN_HARD_DEADLINE_SEC = 21 * 60
# 全体を約22分に収める: WRITERを過ぎたら優先モデルの空きを待たない。VERIFYを過ぎたら校閲しない。
RUN_WRITER_WAIT_DEADLINE_SEC = 16 * 60
RUN_VERIFY_DEADLINE_SEC = 20 * 60

# 修復ステップ: 地図にすでにある記事・大事件のうち、タイトルが日本語になっていない/要約が無いものを、
# 1回の実行で最大この件数まで直す(新規の要約・和訳のあとに、残りのAI枠で行う)。
REPAIR_MAX_PER_RUN = 20

# 国別トップニュースのうち、仕分けに回す各国の先頭件数(取得は NEWS_MAX_ITEMS_PER_COUNTRY 件まで)。
TOP_TRIAGE_PER_COUNTRY = 5

# 1回の実行で新しく地図に足すローカルニュースのピン数(実際の更新は1日3〜4回なので約100件)
# 2026-12 v3: 14→30。
NEW_PINS_PER_RUN = 30

# 本文要約: 選ばれた記事のページを取得して本文を読むための設定
ARTICLE_FETCH_TIMEOUT_SEC = 8          # 1ページの取得タイムアウト
ARTICLE_FETCH_MAX_BYTES = 400000       # HTMLを読み込む上限(これ以上は打ち切る)
ARTICLE_BODY_MAX_CHARS = 3000          # AIに渡す本文の長さ(本文そのものはJSONに保存しない)
ARTICLE_BODY_MIN_CHARS = 200           # これより短い本文は「取れなかった」扱い(見出しからの要約にする)
SUMMARY_HEADLINE_BATCH_SIZE = 8        # 本文が取れなかった記事を見出しから要約するときの1リクエスト件数

# ---------------------------------------------------------------------------
# ①-c 大事件の判定 (2026-12 v2。AIを使わない集計)
# ---------------------------------------------------------------------------
# 各国のトップニュースの見出しに付けた event_key をまとめ、何カ国のトップに入っているかを数える。
NOTABLE_EVENT_MIN_COUNTRIES = 4    # この国数以上で「注目」(帯・地図に出す小さめの段階。2026-12-07: 大きい出来事が1件しか無く不自然だったため追加)
BIG_EVENT_MIN_COUNTRIES = 8        # この国数以上で「大事件」
BIG_EVENT_MAJOR_COUNTRIES = 12     # この国数以上は「特大」(見た目を強くする)
# event_keyの単語の重なり(Jaccard)がこれ以上なら同じ出来事。低いと別の出来事が混ざり
# (例: "Earthquake hits Turkey" と "Earthquake hits Japan" が0.5)、高いと同じ出来事が割れて国数が足りなくなる。
EVENT_KEY_MATCH_JACCARD = 0.6

# 出来事を数えるための専用の軽いAIパス(2026-12 v3)。各国トップの見出し上位N件を、まとめて
# 「番号: 英語のevent_key」だけ返させる。英語版のフィードは固有名詞と単語の重なりで束ねるのでAIを使わない。
EVENT_PASS_PER_COUNTRY = 10
EVENT_PASS_BATCH_SIZE = 60
EVENT_PASS_TOKEN_BUDGET = 40000
# 言い回しの違うevent_keyを同じ出来事にまとめる追加のAI呼び出し(最大2回)。1回目は国数の多い順に CANON_BATCH_SIZE 件、
# 2回目は上位 CANON_ANCHORS 件 + 続きの CANON_BATCH_SIZE 件。
CANON_BATCH_SIZE = 120
CANON_ANCHORS = 40
EVENT_LOG_TOP_CLUSTERS = 12        # 実行のたびにログへ出す、まとまりの上位件数
EVENT_TTL_HOURS = 24               # この時間再検出されなければ大事件を消す
EVENT_MAX_RELATED_ARTICLES = 10    # 大事件1件に持たせる関連記事の最大数
EVENT_MAX_DISPLAY = 20             # JSONに載せる出来事の最大数(画面の帯に出すのは段階順に最大6件)

# ---------------------------------------------------------------------------
# ② ニュース取得 (Google News RSS / 無料・キー不要・国別)
# ---------------------------------------------------------------------------
# 重要な経緯: 以前はGDELT 2.0 DOC APIを使っていたが、実際にGitHub Actions上で
# 動かしたところ、クエリをどう工夫しても(1国だけの単純なクエリでも)ほぼ100%
# 429(レート制限)になることが実測でわかった。GDELT側がGitHub Actionsのような
# クラウドの共有IPそのものを広範囲にブロックしている可能性が高く、リクエストの
# 減らし方やリトライ待機時間をいくら調整しても解決しなかった(実際に検証したところ、
# 6グループ×5回リトライ=合計30リクエストが「全て」429になった)。
# そのため取得元をGoogle News RSS(国・言語ごとの「トップニュース」フィード、
# https://news.google.com/rss?hl=..&gl=..&ceid=.. )に切り替えた。APIキー不要・
# クラウドIPからでも問題なく使え、国ごとに1リクエストで済むため合計リクエスト数も
# 少ない。ただし記事本文への直リンクではなくGoogle Newsの中継URLになる点、
# サムネイル画像が付かない点(→プレースホルダー画像で補う)には留意。
NEWS_RSS_URL_TEMPLATE = "https://news.google.com/rss?hl={hl}&gl={gl}&ceid={ceid}"

# Google Newsへのリクエスト間隔(秒)。GDELTほど神経質になる必要はないが、
# 短時間に連打すると一時的に弾かれることがあるので余裕を持たせてある。
NEWS_REQUEST_DELAY_SEC = 1.5

# ニュース取得全体の締め切り(秒)。過ぎたら残りのフィードは飛ばして先へ進む。
NEWS_FETCH_DEADLINE_SEC = 10 * 60
# Google Newsの5xx・429・通信エラーがこの回数続いたら、少し休んでから再開する。
NEWS_FAIL_STREAK_LIMIT = 5
NEWS_COOLDOWN_SEC = 60

# 1リクエストのタイムアウト秒数。
NEWS_REQUEST_TIMEOUT_SEC = 10

# 取得が失敗した場合のリトライ回数と待機時間(秒、指数的に増加、上限あり)。
# GDELTでの反省を踏まえ、万一Google News側も塞がっていた場合に備えて短めにしてある
# (1国あたり最大でもリクエストタイムアウト10秒×3回+待機10秒程度に収まるようにし、
# 仮に全滅しても全体の実行時間が際限なく伸びないようにしている)。
NEWS_MAX_RETRIES = 2
NEWS_MAX_RETRY_WAIT_SEC = 10

# 1つの国のフィードから読み込む記事数の上限(Google News RSSは1フィードにつき
# だいたい30〜100件程度を返す。多すぎる場合はここで頭打ちにする)。
# 2026-12 v2: 大事件の判定用なので先頭20件で十分(AI仕分けに回すのはさらにその先頭 TOP_TRIAGE_PER_COUNTRY 件)。
NEWS_MAX_ITEMS_PER_COUNTRY = 20

# 取得対象の国・言語の一覧。(表示用ラベル, gl=国コード, hl=言語コード, ceid)。
# ここを増減させることで「どの国から記事を集めてくるか」を調整できる。
# 実際にどの地域のノルマに割り振られるかはAIの判定(ai_region)で決まるため、
# ここに無い国の都市名がAIによって記事から読み取られることもある
# (例: 記事本文中に別の国の地名が出てくる場合など)。
# ザンビア・ボリビアのような、通常あまり報道で目立たない国もあえて含めている。
# 2026-07-05: 西欧・北欧・中東・アフリカ・中南米の追加国を足して、地図全体の
# 偏り(特にヨーロッパ・北米方面が薄く見える問題)を緩和した。
NEWS_COUNTRIES = [
    # --- 日本 ---
    {"label": "日本", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    # --- 東アジア ---
    {"label": "中国", "gl": "CN", "hl": "zh-Hans", "ceid": "CN:zh-Hans"},
    {"label": "韓国", "gl": "KR", "hl": "ko", "ceid": "KR:ko"},
    {"label": "台湾", "gl": "TW", "hl": "zh-Hant", "ceid": "TW:zh-Hant"},
    # --- 東南アジア ---
    {"label": "インドネシア", "gl": "ID", "hl": "id", "ceid": "ID:id"},
    {"label": "タイ", "gl": "TH", "hl": "th", "ceid": "TH:th"},
    {"label": "ベトナム", "gl": "VN", "hl": "vi", "ceid": "VN:vi"},
    {"label": "フィリピン", "gl": "PH", "hl": "en-PH", "ceid": "PH:en"},
    {"label": "マレーシア", "gl": "MY", "hl": "en-MY", "ceid": "MY:en"},
    {"label": "シンガポール", "gl": "SG", "hl": "en-SG", "ceid": "SG:en"},
    # --- 南アジア ---
    {"label": "インド", "gl": "IN", "hl": "en-IN", "ceid": "IN:en"},
    {"label": "パキスタン", "gl": "PK", "hl": "en-PK", "ceid": "PK:en"},
    {"label": "バングラデシュ", "gl": "BD", "hl": "bn-BD", "ceid": "BD:bn"},
    {"label": "スリランカ", "gl": "LK", "hl": "en-LK", "ceid": "LK:en"},
    {"label": "ネパール", "gl": "NP", "hl": "ne-NP", "ceid": "NP:ne"},
    # --- 中東 ---
    {"label": "サウジアラビア", "gl": "SA", "hl": "ar", "ceid": "SA:ar"},
    {"label": "イスラエル", "gl": "IL", "hl": "en-IL", "ceid": "IL:en"},
    {"label": "トルコ", "gl": "TR", "hl": "tr", "ceid": "TR:tr"},
    {"label": "アラブ首長国連邦", "gl": "AE", "hl": "en-AE", "ceid": "AE:en"},
    {"label": "ヨルダン", "gl": "JO", "hl": "ar", "ceid": "JO:ar"},
    {"label": "イラン", "gl": "IR", "hl": "fa", "ceid": "IR:fa"},
    {"label": "イラク", "gl": "IQ", "hl": "ar", "ceid": "IQ:ar"},
    # --- アフリカ北部 ---
    {"label": "エジプト", "gl": "EG", "hl": "ar", "ceid": "EG:ar"},
    {"label": "モロッコ", "gl": "MA", "hl": "fr", "ceid": "MA:fr"},
    {"label": "アルジェリア", "gl": "DZ", "hl": "fr", "ceid": "DZ:fr"},
    {"label": "チュニジア", "gl": "TN", "hl": "fr", "ceid": "TN:fr"},
    # --- アフリカ南部・東部 ---
    {"label": "南アフリカ", "gl": "ZA", "hl": "en-ZA", "ceid": "ZA:en"},
    {"label": "ケニア", "gl": "KE", "hl": "en-KE", "ceid": "KE:en"},
    {"label": "ナイジェリア", "gl": "NG", "hl": "en-NG", "ceid": "NG:en"},
    {"label": "ガーナ", "gl": "GH", "hl": "en-GH", "ceid": "GH:en"},
    {"label": "タンザニア", "gl": "TZ", "hl": "en-TZ", "ceid": "TZ:en"},
    {"label": "ウガンダ", "gl": "UG", "hl": "en-UG", "ceid": "UG:en"},
    {"label": "ザンビア", "gl": "ZM", "hl": "en-ZM", "ceid": "ZM:en"},
    {"label": "ジンバブエ", "gl": "ZW", "hl": "en-ZW", "ceid": "ZW:en"},
    {"label": "エチオピア", "gl": "ET", "hl": "en-ET", "ceid": "ET:en"},
    {"label": "セネガル", "gl": "SN", "hl": "fr", "ceid": "SN:fr"},
    # --- 西欧 ---
    {"label": "イギリス", "gl": "GB", "hl": "en-GB", "ceid": "GB:en"},
    {"label": "フランス", "gl": "FR", "hl": "fr", "ceid": "FR:fr"},
    {"label": "ドイツ", "gl": "DE", "hl": "de", "ceid": "DE:de"},
    {"label": "イタリア", "gl": "IT", "hl": "it", "ceid": "IT:it"},
    {"label": "スペイン", "gl": "ES", "hl": "es", "ceid": "ES:es"},
    {"label": "オランダ", "gl": "NL", "hl": "nl", "ceid": "NL:nl"},
    {"label": "スウェーデン", "gl": "SE", "hl": "sv", "ceid": "SE:sv"},
    {"label": "スイス", "gl": "CH", "hl": "de", "ceid": "CH:de"},
    {"label": "ポルトガル", "gl": "PT", "hl": "pt-PT", "ceid": "PT:pt-150"},
    {"label": "ギリシャ", "gl": "GR", "hl": "el", "ceid": "GR:el"},
    {"label": "アイルランド", "gl": "IE", "hl": "en-IE", "ceid": "IE:en"},
    # --- 東欧・ロシア ---
    {"label": "ロシア", "gl": "RU", "hl": "ru", "ceid": "RU:ru"},
    {"label": "ポーランド", "gl": "PL", "hl": "pl", "ceid": "PL:pl"},
    {"label": "ウクライナ", "gl": "UA", "hl": "uk", "ceid": "UA:uk"},
    {"label": "ルーマニア", "gl": "RO", "hl": "ro", "ceid": "RO:ro"},
    # --- 北米 ---
    {"label": "アメリカ", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "カナダ", "gl": "CA", "hl": "en-CA", "ceid": "CA:en"},
    {"label": "メキシコ", "gl": "MX", "hl": "es-419", "ceid": "MX:es-419"},
    # --- 中南米 ---
    {"label": "ブラジル", "gl": "BR", "hl": "pt-BR", "ceid": "BR:pt-419"},
    {"label": "アルゼンチン", "gl": "AR", "hl": "es-419", "ceid": "AR:es-419"},
    {"label": "コロンビア", "gl": "CO", "hl": "es-419", "ceid": "CO:es-419"},
    {"label": "ペルー", "gl": "PE", "hl": "es-419", "ceid": "PE:es-419"},
    {"label": "ボリビア", "gl": "BO", "hl": "es-419", "ceid": "BO:es-419"},
    {"label": "エクアドル", "gl": "EC", "hl": "es-419", "ceid": "EC:es-419"},
    {"label": "チリ", "gl": "CL", "hl": "es-419", "ceid": "CL:es-419"},
    {"label": "キューバ", "gl": "CU", "hl": "es-419", "ceid": "CU:es-419"},
    # --- オセアニア ---
    {"label": "オーストラリア", "gl": "AU", "hl": "en-AU", "ceid": "AU:en"},
    {"label": "ニュージーランド", "gl": "NZ", "hl": "en-NZ", "ceid": "NZ:en"},
]

# ---------------------------------------------------------------------------
# ②-b ローカルニュース取得 (Google News RSS「地名検索」フィード)
# ---------------------------------------------------------------------------
# NEWS_COUNTRIESの「国別トップニュース」は、その国の全国的なニュースしか
# ほとんど拾えない(例: 日本のトップニュースに札幌のローカルニュースはまず出てこない)。
# そこでGoogleニュースの検索フィード(rss/search?q=地名)を都市名で叩くことで、
# 全国紙だけでなく地方メディア(例: 札幌のSTVなど)の記事も横断的に拾えるようにする。
# 新しいAPIキーは不要(Google News RSSの仕組みをそのまま流用)。
#
# 都市はあえて首都・最大都市ではなく、二番手都市や地方都市を中心に選んである
# (首都圏の話題はNEWS_COUNTRIESの国別トップニュース側で既にカバーされているため、
# ここで同じ都市を選んでも新しい情報が増えにくい)。
# パイロットとしてまず各大陸から40都市前後を選定。様子を見て増減させる。
NEWS_SEARCH_RSS_URL_TEMPLATE = "https://news.google.com/rss/search?q={query}&hl={hl}&gl={gl}&ceid={ceid}"

# 検索フィード1件あたりの読み込み記事数上限(国別トップニュースより少なめでよい)。
# 2026-12 v2: ローカル枠の主な取得元。1都市あたり10件まで。
NEWS_MAX_ITEMS_PER_LOCAL_CITY = 10

LOCAL_CITIES = [
    # --- 日本 ---
    {"label": "札幌", "query": "札幌", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    {"label": "仙台", "query": "仙台", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    {"label": "福岡", "query": "福岡", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    {"label": "那覇", "query": "那覇 沖縄", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    # --- 東アジア ---
    {"label": "成都", "query": "成都", "gl": "CN", "hl": "zh-Hans", "ceid": "CN:zh-Hans"},
    {"label": "西安", "query": "西安", "gl": "CN", "hl": "zh-Hans", "ceid": "CN:zh-Hans"},
    {"label": "釜山", "query": "부산", "gl": "KR", "hl": "ko", "ceid": "KR:ko"},
    {"label": "高雄", "query": "高雄", "gl": "TW", "hl": "zh-Hant", "ceid": "TW:zh-Hant"},
    # --- 東南アジア ---
    {"label": "スラバヤ", "query": "Surabaya", "gl": "ID", "hl": "id", "ceid": "ID:id"},
    {"label": "チェンマイ", "query": "Chiang Mai", "gl": "TH", "hl": "th", "ceid": "TH:th"},
    {"label": "ダナン", "query": "Da Nang", "gl": "VN", "hl": "vi", "ceid": "VN:vi"},
    {"label": "セブ", "query": "Cebu", "gl": "PH", "hl": "en-PH", "ceid": "PH:en"},
    # --- 南アジア ---
    {"label": "ベンガルール", "query": "Bengaluru", "gl": "IN", "hl": "en-IN", "ceid": "IN:en"},
    {"label": "コルカタ", "query": "Kolkata", "gl": "IN", "hl": "en-IN", "ceid": "IN:en"},
    # --- 中東 ---
    {"label": "ジェッダ", "query": "Jeddah", "gl": "SA", "hl": "ar", "ceid": "SA:ar"},
    {"label": "イズミル", "query": "Izmir", "gl": "TR", "hl": "tr", "ceid": "TR:tr"},
    # --- アフリカ北部 ---
    {"label": "アレクサンドリア", "query": "Alexandria Egypt", "gl": "EG", "hl": "ar", "ceid": "EG:ar"},
    # --- アフリカ南部・東部 ---
    {"label": "ダーバン", "query": "Durban", "gl": "ZA", "hl": "en-ZA", "ceid": "ZA:en"},
    {"label": "モンバサ", "query": "Mombasa", "gl": "KE", "hl": "en-KE", "ceid": "KE:en"},
    {"label": "カノ", "query": "Kano Nigeria", "gl": "NG", "hl": "en-NG", "ceid": "NG:en"},
    # 2026-07-07: アフリカのピンが少ないとの指摘を受けて追加(ラゴス/アクラ/
    # ダルエスサラーム/カンパラ)。都市検索フィードは国別トップニュースより
    # 地元色の強い(≒マイナーでほのぼのした)ニュースも拾いやすい。
    {"label": "ラゴス", "query": "Lagos Nigeria", "gl": "NG", "hl": "en-NG", "ceid": "NG:en"},
    {"label": "アクラ", "query": "Accra", "gl": "GH", "hl": "en-GH", "ceid": "GH:en"},
    {"label": "ダルエスサラーム", "query": "Dar es Salaam", "gl": "TZ", "hl": "en-TZ", "ceid": "TZ:en"},
    {"label": "カンパラ", "query": "Kampala", "gl": "UG", "hl": "en-UG", "ceid": "UG:en"},
    # --- アフリカ北部(追加) ---
    {"label": "カサブランカ", "query": "Casablanca", "gl": "MA", "hl": "fr", "ceid": "MA:fr"},
    # --- 西欧 ---
    {"label": "マンチェスター", "query": "Manchester", "gl": "GB", "hl": "en-GB", "ceid": "GB:en"},
    {"label": "グラスゴー", "query": "Glasgow", "gl": "GB", "hl": "en-GB", "ceid": "GB:en"},
    {"label": "マルセイユ", "query": "Marseille", "gl": "FR", "hl": "fr", "ceid": "FR:fr"},
    {"label": "ミュンヘン", "query": "München", "gl": "DE", "hl": "de", "ceid": "DE:de"},
    {"label": "ミラノ", "query": "Milano", "gl": "IT", "hl": "it", "ceid": "IT:it"},
    {"label": "バルセロナ", "query": "Barcelona", "gl": "ES", "hl": "es", "ceid": "ES:es"},
    # --- 東欧・ロシア ---
    {"label": "ノヴォシビルスク", "query": "Новосибирск", "gl": "RU", "hl": "ru", "ceid": "RU:ru"},
    # --- 北米 ---
    {"label": "シカゴ", "query": "Chicago", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "ヒューストン", "query": "Houston", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "シアトル", "query": "Seattle", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "マイアミ", "query": "Miami", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "バンクーバー", "query": "Vancouver", "gl": "CA", "hl": "en-CA", "ceid": "CA:en"},
    {"label": "モントリオール", "query": "Montreal", "gl": "CA", "hl": "en-CA", "ceid": "CA:en"},
    {"label": "グアダラハラ", "query": "Guadalajara", "gl": "MX", "hl": "es-419", "ceid": "MX:es-419"},
    # --- 中南米 ---
    {"label": "レシフェ", "query": "Recife", "gl": "BR", "hl": "pt-BR", "ceid": "BR:pt-419"},
    {"label": "ポルトアレグレ", "query": "Porto Alegre", "gl": "BR", "hl": "pt-BR", "ceid": "BR:pt-419"},
    {"label": "コルドバ", "query": "Córdoba Argentina", "gl": "AR", "hl": "es-419", "ceid": "AR:es-419"},
    # 2026-07-07: 南アメリカのピンが少ないとの指摘を受けて追加(サルバドール/
    # メデジン/グアヤキル/バルパライソ/グアテマラシティ)。グアテマラは
    # NEWS_COUNTRIESに国別トップニュースが無いので、この都市検索フィードが
    # 唯一の取得元になる。
    {"label": "サルバドール", "query": "Salvador Bahia", "gl": "BR", "hl": "pt-BR", "ceid": "BR:pt-419"},
    {"label": "メデジン", "query": "Medellín", "gl": "CO", "hl": "es-419", "ceid": "CO:es-419"},
    {"label": "グアヤキル", "query": "Guayaquil", "gl": "EC", "hl": "es-419", "ceid": "EC:es-419"},
    {"label": "バルパライソ", "query": "Valparaíso", "gl": "CL", "hl": "es-419", "ceid": "CL:es-419"},
    {"label": "グアテマラシティ", "query": "Ciudad de Guatemala", "gl": "GT", "hl": "es-419", "ceid": "GT:es-419"},
    # --- オセアニア ---
    {"label": "メルボルン", "query": "Melbourne", "gl": "AU", "hl": "en-AU", "ceid": "AU:en"},
    {"label": "ブリスベン", "query": "Brisbane", "gl": "AU", "hl": "en-AU", "ceid": "AU:en"},
    {"label": "クライストチャーチ", "query": "Christchurch", "gl": "NZ", "hl": "en-NZ", "ceid": "NZ:en"},
    # ===== 2026-07-07 追加分: 「知らない街のローカルな話題」を厚くするための二番手・地方都市 =====
    # --- 日本 ---
    {"label": "金沢", "query": "金沢", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    {"label": "松山", "query": "松山 愛媛", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    {"label": "鹿児島", "query": "鹿児島", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    {"label": "新潟", "query": "新潟", "gl": "JP", "hl": "ja", "ceid": "JP:ja"},
    # --- 東アジア ---
    {"label": "青島", "query": "青岛", "gl": "CN", "hl": "zh-Hans", "ceid": "CN:zh-Hans"},
    {"label": "大連", "query": "大连", "gl": "CN", "hl": "zh-Hans", "ceid": "CN:zh-Hans"},
    {"label": "台中", "query": "台中", "gl": "TW", "hl": "zh-Hant", "ceid": "TW:zh-Hant"},
    {"label": "大邱", "query": "대구", "gl": "KR", "hl": "ko", "ceid": "KR:ko"},
    # --- 東南アジア ---
    {"label": "バンドン", "query": "Bandung", "gl": "ID", "hl": "id", "ceid": "ID:id"},
    {"label": "ジョグジャカルタ", "query": "Yogyakarta", "gl": "ID", "hl": "id", "ceid": "ID:id"},
    {"label": "プーケット", "query": "Phuket", "gl": "TH", "hl": "th", "ceid": "TH:th"},
    {"label": "ダバオ", "query": "Davao", "gl": "PH", "hl": "en-PH", "ceid": "PH:en"},
    {"label": "ペナン", "query": "Penang", "gl": "MY", "hl": "en-MY", "ceid": "MY:en"},
    # --- 南アジア ---
    {"label": "チェンナイ", "query": "Chennai", "gl": "IN", "hl": "en-IN", "ceid": "IN:en"},
    {"label": "ラホール", "query": "Lahore", "gl": "PK", "hl": "en-PK", "ceid": "PK:en"},
    {"label": "キャンディ", "query": "Kandy Sri Lanka", "gl": "LK", "hl": "en-LK", "ceid": "LK:en"},
    # --- 中東 ---
    {"label": "アンタルヤ", "query": "Antalya", "gl": "TR", "hl": "tr", "ceid": "TR:tr"},
    {"label": "ハイファ", "query": "Haifa", "gl": "IL", "hl": "en-IL", "ceid": "IL:en"},
    {"label": "シャルジャ", "query": "Sharjah", "gl": "AE", "hl": "en-AE", "ceid": "AE:en"},
    # --- アフリカ ---
    {"label": "プレトリア", "query": "Pretoria", "gl": "ZA", "hl": "en-ZA", "ceid": "ZA:en"},
    {"label": "クマシ", "query": "Kumasi", "gl": "GH", "hl": "en-GH", "ceid": "GH:en"},
    {"label": "アルーシャ", "query": "Arusha", "gl": "TZ", "hl": "en-TZ", "ceid": "TZ:en"},
    {"label": "ダカール", "query": "Dakar", "gl": "SN", "hl": "fr", "ceid": "SN:fr"},
    {"label": "アビジャン", "query": "Abidjan", "gl": "CI", "hl": "fr", "ceid": "CI:fr"},
    # --- 西欧 ---
    {"label": "リヨン", "query": "Lyon", "gl": "FR", "hl": "fr", "ceid": "FR:fr"},
    {"label": "ナポリ", "query": "Napoli", "gl": "IT", "hl": "it", "ceid": "IT:it"},
    {"label": "セビリア", "query": "Sevilla", "gl": "ES", "hl": "es", "ceid": "ES:es"},
    {"label": "ハンブルク", "query": "Hamburg", "gl": "DE", "hl": "de", "ceid": "DE:de"},
    {"label": "リヴァプール", "query": "Liverpool", "gl": "GB", "hl": "en-GB", "ceid": "GB:en"},
    {"label": "ポルト", "query": "Porto", "gl": "PT", "hl": "pt-PT", "ceid": "PT:pt-150"},
    # --- 東欧・ロシア ---
    {"label": "カザン", "query": "Казань", "gl": "RU", "hl": "ru", "ceid": "RU:ru"},
    {"label": "クラクフ", "query": "Kraków", "gl": "PL", "hl": "pl", "ceid": "PL:pl"},
    {"label": "リヴィウ", "query": "Львів", "gl": "UA", "hl": "uk", "ceid": "UA:uk"},
    # --- 北米 ---
    {"label": "フィラデルフィア", "query": "Philadelphia", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "オースティン", "query": "Austin Texas", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "デンバー", "query": "Denver", "gl": "US", "hl": "en-US", "ceid": "US:en"},
    {"label": "カルガリー", "query": "Calgary", "gl": "CA", "hl": "en-CA", "ceid": "CA:en"},
    {"label": "モンテレイ", "query": "Monterrey", "gl": "MX", "hl": "es-419", "ceid": "MX:es-419"},
    # --- 中南米 ---
    {"label": "クリチバ", "query": "Curitiba", "gl": "BR", "hl": "pt-BR", "ceid": "BR:pt-419"},
    {"label": "ロサリオ", "query": "Rosario Argentina", "gl": "AR", "hl": "es-419", "ceid": "AR:es-419"},
    {"label": "カリ", "query": "Cali Colombia", "gl": "CO", "hl": "es-419", "ceid": "CO:es-419"},
    {"label": "アレキパ", "query": "Arequipa", "gl": "PE", "hl": "es-419", "ceid": "PE:es-419"},
    {"label": "プエブラ", "query": "Puebla", "gl": "MX", "hl": "es-419", "ceid": "MX:es-419"},
    # --- オセアニア ---
    {"label": "パース", "query": "Perth Australia", "gl": "AU", "hl": "en-AU", "ceid": "AU:en"},
    {"label": "アデレード", "query": "Adelaide", "gl": "AU", "hl": "en-AU", "ceid": "AU:en"},
    {"label": "オークランド", "query": "Auckland", "gl": "NZ", "hl": "en-NZ", "ceid": "NZ:en"},
]

# ---------------------------------------------------------------------------
# ②-c 取得元のON/OFFと、ほっこり・珍ニュース系の取得元 (2026-12 v2)
# ---------------------------------------------------------------------------
# 2026-10-24にいったん「笑える・ほっこり・意外」専用にして国別トップ/都市検索を止めていたが、
# v2では一般ニュースも扱うので復活させた。
#   国別トップニュース(NEWS_COUNTRIES)  → 大事件の判定に使う
#   都市名検索(LOCAL_CITIES)            → ローカル枠の主な取得元
# 以下のほっこり・珍ニュース系の取得元は残してあるが、仕分け枠(MAX_TRIAGE_PER_RUN)と
# 国別の上限(COUNTRY_SHARE_MAX)で自然に件数が抑えられる。
ENABLE_TOP_FEEDS = True
ENABLE_LOCAL_CITY_FEEDS = True

# Google News「キーワード検索」フィード。国(言語)ごとに「ほっこり」「珍事件」等の
# 現地語キーワードで検索する。(ラベル, gl, hl, ceid, [検索語...])
# 検索語に " when:3d" を足して直近3日の記事に絞る。
FUNNY_SEARCH_WHEN = "when:3d"
FUNNY_SEARCH_FEEDS = [
    ("日本", "JP", "ja", "JP:ja", ["ほっこり", "爆笑 ニュース", "珍事件", "珍騒動", "動物 かわいい", "まさかの 驚き 話題", "ユニーク 面白い 話題"]),
    ("アメリカ", "US", "en-US", "US:en", ["funny news", "heartwarming", "weird news", "Florida Man", "wholesome", "animal rescue viral", "bizarre"]),
    ("イギリス", "GB", "en-GB", "GB:en", ["quirky", "heartwarming", "bizarre news"]),
    ("オーストラリア", "AU", "en-AU", "AU:en", ["quirky news", "wholesome", "weird"]),
    ("カナダ", "CA", "en-CA", "CA:en", ["funny news", "heartwarming"]),
    ("インド", "IN", "en-IN", "IN:en", ["funny viral", "heartwarming", "bizarre"]),
    ("フィリピン", "PH", "en-PH", "PH:en", ["viral funny", "heartwarming"]),
    ("南アフリカ", "ZA", "en-ZA", "ZA:en", ["funny", "heartwarming"]),
    ("ケニア", "KE", "en-KE", "KE:en", ["funny", "wholesome"]),
    ("ナイジェリア", "NG", "en-NG", "NG:en", ["funny", "wholesome"]),
    ("韓国", "KR", "ko", "KR:ko", ["훈훈", "황당 해프닝", "웃음 화제"]),
    ("台湾", "TW", "zh-Hant", "TW:zh-Hant", ["暖心", "烏龍", "爆笑 趣聞"]),
    ("中国", "CN", "zh-Hans", "CN:zh-Hans", ["暖心", "爆笑 趣闻", "奇葩"]),
    ("フランス", "FR", "fr", "FR:fr", ["insolite", "histoire drôle"]),
    ("ドイツ", "DE", "de", "DE:de", ["kurios", "skurril", "tierisch"]),
    ("スペイン", "ES", "es", "ES:es", ["insólito", "curioso viral"]),
    ("メキシコ", "MX", "es-419", "MX:es-419", ["insólito", "curioso viral"]),
    ("ブラジル", "BR", "pt-BR", "BR:pt-419", ["inusitado", "curioso viral", "fofo animal"]),
    ("イタリア", "IT", "it", "IT:it", ["insolito", "curiosità"]),
    ("オランダ", "NL", "nl", "NL:nl", ["bizar nieuws"]),
    ("インドネシア", "ID", "id", "ID:id", ["viral lucu", "unik"]),
    ("タイ", "TH", "th", "TH:th", ["ข่าวฮา", "น่ารัก สัตว์"]),
    ("ベトナム", "VN", "vi", "VN:vi", ["hài hước", "ấm lòng"]),
    ("トルコ", "TR", "tr", "TR:tr", ["ilginç haber", "komik"]),
    ("ロシア", "RU", "ru", "RU:ru", ["курьёз", "забавно"]),
    ("ポーランド", "PL", "pl", "PL:pl", ["dziwne", "zabawne"]),
    ("サウジアラビア", "SA", "ar", "SA:ar", ["طريف", "غريب"]),
]

# 面白い話題専門のRSS(キー不要)。(表示名, URL)。2026-10-24にHTTP 200で取得できることを確認済み。
# 失敗しても他の取得元には影響しない(ログに結果が残る)。
FUNNY_RSS_FEEDS = [
    ("カラパイア", "http://karapaia.com/index.rdf"),
    ("らばQ", "http://labaq.com/index.rdf"),
    ("Good News Network", "https://www.goodnewsnetwork.org/feed/"),
    ("UPI Odd News", "https://rss.upi.com/news/odd_news.rss"),
]
# 2026-12-07: GitHub Actions上で Oddity Central(XMLのParseError)と Positive News(HTTP 403)は
# 取得できなかったので外した。Redditも全サブレディットが404/429で取れず、取れた分も米国寄りに
# なるため、取得処理ごと削除した。
FUNNY_RSS_MAX_ITEMS_PER_FEED = 30

# 日本語の取得元(日本のフィード扱い)の表示名。ここに出てきた出来事(event_key)は
# 「日本で既に報じられている」とみなし、ローカル枠から外す。
JAPANESE_FEED_LABELS = ["カラパイア", "らばQ"]

# ---------------------------------------------------------------------------
# ③ 国・地域のバランス (2026-12 v2: 地域ノルマをやめ、国別の上限方式に変更)
# ---------------------------------------------------------------------------
# 日本・アメリカに偏らないよう、地図に同時に出せる1カ国あたりのピン数を
# 「MAX_PINS_TOTAL × COUNTRY_SHARE_MAX」に制限する(300件なら15件)。
# 日本だけはさらに低く JAPAN_MAX_PINS 件。上限は前回までに残っているピンも含めて数える。
COUNTRY_SHARE_MAX = 0.05
JAPAN_MAX_PINS = 10
JAPAN_COUNTRY_NAME = "日本"
# 日本のフィードの日本国内ニュースは「日本で報じられていない話」ではないので、よほど面白いものだけ載せる:
# おすすめ度がこの値以上・選抜の点から減点・1回の実行で最大この件数。
JAPAN_DOMESTIC_MIN_SCORE = 5
JAPAN_DOMESTIC_PENALTY = 1.5
JAPAN_DOMESTIC_MAX_PER_RUN = 2

# ローカル枠は「その土地の話題」を載せる場所。国別トップニュース(全国ニュース・国政)ばかりに
# ならないよう、取得元の種類ごとに選抜のおすすめ度へ足す点数(LOCAL_SOURCE_SCORE_BONUS)と、
# 1回の実行でトップニュース由来を入れてよい件数の上限(LOCAL_TOP_FEED_MAX_PER_RUN)を決める。
# 2026-12-07: 本番の最初の実行で、ローカル14件のうち約10件が各国トップの国政ニュースだった。
LOCAL_SOURCE_SCORE_BONUS = {"local": 1.0, "funny_search": 0.5, "funny_rss": 0.5, "top": 0.0}
LOCAL_TOP_FEED_MAX_PER_RUN = 3

# 1回の選抜で、そのジャンルが占めてよい割合の上限(2026-12 v3。事件ばかりの地図にしない)。
GENRE_SHARE_MAX = {"事件・事故": 0.3, "スポーツ": 0.1}
# 都市検索・キーワード検索などから来た「その土地の話」を優先する加点。
LIFE_GENRES = ["暮らし", "文化・エンタメ", "ほっこり", "動物", "珍ニュース", "テック・科学"]
LIFE_GENRE_SCORE_BONUS = 0.5

# 地域の一覧(フロントの総合画面の絞り込みチップの並びと、AIに選ばせる地域名)。
# 地域は表示用の分類で、選抜のノルマには使わない。
REGIONS = [
    "日本", "東アジア", "東南アジア", "南アジア", "中東", "アフリカ北部", "アフリカ南部・東部",
    "西欧", "東欧・ロシア", "北米", "中南米", "オセアニア",
]

# ---------------------------------------------------------------------------
# ④ ピンの総数・ジャンル
# ---------------------------------------------------------------------------
# 地図に同時に出すニュースピンの上限(大事件 events は対象外)。2026-12 v2: 1600→300。
MAX_PINS_TOTAL = 300

# 記事をどれくらいの期間、地図に残し続けるか(時間)。記事のpublishedAt(RSSに無ければ
# 初めて取得した時刻)からこの時間を過ぎた記事は、次回更新時に地図から自動で消える。
# 1回の更新で足すのは NEW_PINS_PER_RUN 件ずつなので、蓄積の仕組みで地図全体の密度を保つ。
# 2026-12 v2: 120→48時間。v3: 48→72時間(更新回数が少ないので、地図の件数を保つ)。
ITEM_MAX_AGE_HOURS = 72

# AIに判定させるジャンルの許容リスト。ここに無い値が返ってきたら除外扱いにする。
# 2026-12 v2: 一般ニュースも扱うジャンルに作り直した(ほっこり・珍ニュースもこの中に混ざる)。
# AIは載せないもの(広告・セール・星占い・単なる試合結果の羅列・グロテスクなもの)に
# EXCLUDED_GENRE を返し、それはピン化しない。
VALID_GENRES = [
    "政治", "経済", "事件・事故", "災害・環境", "テック・科学", "スポーツ",
    "文化・エンタメ", "暮らし", "ほっこり", "動物", "珍ニュース",
]
EXCLUDED_GENRE = "除外"

# 前回までのデータに残っている旧ジャンルの付け替え表(merge_with_previous で適用)。
# 表に無い旧ジャンル(VALID_GENRESにも無いもの)は従来どおり捨てる。
GENRE_MIGRATION = {
    "爆笑": "珍ニュース",
    "コミカル": "珍ニュース",
    "驚き": "珍ニュース",
}

# おすすめ度(1-5)がこの値未満の記事はピンにしない(「かろうじて該当」の1点を落とす)。
MIN_PIN_SCORE = 2

# AIが国名を英語や略称で返すことがあるため、日本語の国名に揃えるための表(小文字で引く)。
# 国の絞り込みチップが「日本」と「Japan」に割れるのを防ぐ。
COUNTRY_ALIASES = {
    "japan": "日本", "usa": "アメリカ", "us": "アメリカ", "united states": "アメリカ", "united states of america": "アメリカ",
    "america": "アメリカ", "uk": "イギリス", "united kingdom": "イギリス", "england": "イギリス", "scotland": "イギリス",
    "china": "中国", "south korea": "韓国", "korea": "韓国", "taiwan": "台湾", "india": "インド", "indonesia": "インドネシア",
    "thailand": "タイ", "vietnam": "ベトナム", "viet nam": "ベトナム", "philippines": "フィリピン", "malaysia": "マレーシア",
    "singapore": "シンガポール", "pakistan": "パキスタン", "bangladesh": "バングラデシュ", "sri lanka": "スリランカ",
    "nepal": "ネパール", "turkey": "トルコ", "türkiye": "トルコ", "turkiye": "トルコ", "israel": "イスラエル", "saudi arabia": "サウジアラビア",
    "uae": "アラブ首長国連邦", "united arab emirates": "アラブ首長国連邦", "iran": "イラン", "iraq": "イラク", "jordan": "ヨルダン",
    "egypt": "エジプト", "morocco": "モロッコ", "algeria": "アルジェリア", "tunisia": "チュニジア", "south africa": "南アフリカ",
    "kenya": "ケニア", "nigeria": "ナイジェリア", "ghana": "ガーナ", "tanzania": "タンザニア", "uganda": "ウガンダ",
    "zambia": "ザンビア", "zimbabwe": "ジンバブエ", "ethiopia": "エチオピア", "senegal": "セネガル",
    "france": "フランス", "germany": "ドイツ", "italy": "イタリア", "spain": "スペイン", "netherlands": "オランダ",
    "sweden": "スウェーデン", "switzerland": "スイス", "portugal": "ポルトガル", "greece": "ギリシャ", "ireland": "アイルランド",
    "russia": "ロシア", "poland": "ポーランド", "ukraine": "ウクライナ", "romania": "ルーマニア", "canada": "カナダ",
    "mexico": "メキシコ", "brazil": "ブラジル", "argentina": "アルゼンチン", "colombia": "コロンビア", "peru": "ペルー",
    "bolivia": "ボリビア", "ecuador": "エクアドル", "chile": "チリ", "cuba": "キューバ", "australia": "オーストラリア",
    "new zealand": "ニュージーランド", "norway": "ノルウェー", "denmark": "デンマーク", "finland": "フィンランド",
    "belgium": "ベルギー", "austria": "オーストリア", "czech republic": "チェコ", "hungary": "ハンガリー",
}

# ジャンルごとのピンの色(index.html のジャンル色と合わせる)。
GENRE_COLORS = {
    "政治": "#4F6BED",
    "経済": "#0E9F8E",
    "事件・事故": "#E5484D",
    "災害・環境": "#F08C00",
    "テック・科学": "#8E5CF2",
    "スポーツ": "#2F9E44",
    "文化・エンタメ": "#D6409F",
    "暮らし": "#4C8DCB",
    "ほっこり": "#FF7A59",
    "動物": "#7FA02B",
    "珍ニュース": "#E0A800",
}

# 似たタイトルの記事(同じ出来事を別ソースが報じたもの)を重複ピンとして弾くための
# 類似度しきい値(0〜1、difflib.SequenceMatcher基準)。1に近いほど判定が厳しくなる。
DUPLICATE_TITLE_SIMILARITY_THRESHOLD = 0.85

# 同じ地名(=同じ座標)に複数のピンが重なる場合、地図上で視覚的に散らして見せる
# ためのずらし幅(緯度経度の度数、およそ0.03度=3km程度)。都市代表点の
# ジオコーディング自体が元々数百m〜数km程度の誤差を持つ大雑把なものなので、
# この処理は位置精度を実質的に悪化させるものではない
# (「東京」のピンが常に全く同じ1点に積み重なって見えるのを防ぐ目的)。
DUPLICATE_COORD_JITTER_DEGREES = 0.03

# 見出しにこれらのキーワード(部分一致・大文字小文字/全角半角区別なし)が含まれる
# 記事は、閲覧体験に配慮してピン化しない(完全なフィルタではなく簡易的な
# ブロックリスト方式)。過激・グロテスクな見出しをそのまま地図に載せないための
# 簡易ガード。必要に応じて増減させてよい。
SENSITIVE_KEYWORDS = [
    "死体", "遺体画像", "遺体の写真", "惨殺", "斬首", "轢死", "焼死体",
    "自殺の方法", "首吊り", "凄惨な現場",
    "beheading video", "graphic footage", "murder scene photo",
]

# ---------------------------------------------------------------------------
# ⑤ ジオコーディング (Nominatim / OpenStreetMap)
# ---------------------------------------------------------------------------
# 利用規約で必須。アプリ名と連絡先メールアドレスを入れておくこと。
NOMINATIM_USER_AGENT = "WorldNewsMapApp/1.0 (sekai.news.info@gmail.com)"

# Nominatimは「1秒に1回まで」が利用規約上のルール。余裕を持って1.1秒にしてある。
# なお、無人の定期実行から継続的にアクセスし続ける使い方はNominatimの利用ポリシー上
# 「bulk geocoding」に近く、本来はセルフホストや商用ジオコーダー推奨とされている。
# geocode_cache.json による再利用でリクエスト数そのものを減らすのが最大の対策。
NOMINATIM_DELAY_SEC = 1.1

# 検索結果の表記を英語に揃えるための言語指定(同名地名の表記ゆれを減らす目的)。
NOMINATIM_ACCEPT_LANGUAGE = "en"

GEOCODE_CACHE_FILE = "geocode_cache.json"

# ---------------------------------------------------------------------------
# ⑥ 出力・その他
# ---------------------------------------------------------------------------
OUTPUT_FILE = "news_data.json"

# 記事のサムネイル画像について。
# Google News RSS自体には記事画像が含まれないため、まず記事の実際のページ(中継URLの
# リンク先)から og:image(SNSシェア用に各サイトが用意している画像)を軽量に取得しに行く。
# 取得できた場合はその実画像を使い、取得できなかった場合は「画像なし」として表示する
# (2026-07-05: 以前はここでランダムなプレースホルダー画像を出していたが、記事内容と
# 無関係な写真が出るのは誤解を招く、というユーザー指摘を受けて変更した)。
# なお、スポンサーピン(SPONSOR_PINS)はこことは別に、画像未指定時の穴埋め用として
# 引き続きこのプレースホルダーを使う。
PLACEHOLDER_IMAGE_BASE = "https://picsum.photos/seed"

# 2026-12 v2: og:imageは、本文要約のために取得した同じHTMLから取る(1記事1回の取得)。
# 取得のタイムアウト・読み込み上限は ARTICLE_FETCH_TIMEOUT_SEC / ARTICLE_FETCH_MAX_BYTES。
# 記事ページの取得を何件同時並列で行うか。Nominatimジオコーディングと違い、取得先は
# 記事ごとに別々のニュースサイトなので並列化してもポリシー上の問題になりにくい。
ARTICLE_FETCH_MAX_WORKERS = 10

# 2026-07-07: og:image取得が本番で0%成功だった原因は、Google News RSSのlinkが
# 実記事ではなく「JavaScriptで最終URLへ飛ぶ中継ページ」で、requestsのHTTPリダイレクト
# 追跡だけでは実記事に到達できず、中継ページ自体にog:imageが無いためだった
# (run #31のログでも失敗17件が全て no_og_image_tag)。そこで画像取得の前に
# Googleの内部エンドポイントで中継URLを実記事URLへ解決する処理を挟む。
# Trueで有効。Google側の仕様変更で解決が壊れた場合はFalseにすれば従来動作
# (画像なし)に戻せる。
RESOLVE_GOOGLE_NEWS_URLS = True

# 中継URLの解決(2リクエスト発生する)1回あたりのタイムアウト秒数。
GOOGLE_NEWS_RESOLVE_TIMEOUT_SEC = 8

# 自動更新の実行間隔(分)。.github/workflows/update.yml のcron設定(現在は2時間ごと=120分間隔)
# と必ず合わせること。フロント側で「次回更新予定」を計算するために news_data.json に
# 埋め込む next_update_at の算出に使う。
UPDATE_INTERVAL_MINUTES = 120

# ---------------------------------------------------------------------------
# ⑦ スポンサーピン(将来のマネタイズ用の枠組み)
# ---------------------------------------------------------------------------
# 企業・個人からお金をもらって地図上に「広告ピン」を常時表示するための枠組み。
# ここにエントリを追加すると、次回のpipeline.py実行から自動的に地図に反映される
# (ニュースのように期限で消えたりせず、ここに書いてある限り常に表示され続ける)。
# 表示上は必ず「PR」バッジが付き、広告であることが一目でわかるようにしてある
# (2023年施行のステマ規制=景品表示法対応。広告と明示しない表示は不可)。
# デフォルトは空(実際のスポンサーが決まったらここに追記する)。
#
# 書き方の例:
# SPONSOR_PINS = [
#     {
#         "name": "サンプル株式会社",              # ピンのタイトルに使われる
#         "place": "Tokyo, Japan",                 # 表示用の地名
#         "lat": 35.6812,                          # 緯度
#         "lng": 139.7671,                         # 経度
#         "message": "新商品発売中！詳しくはこちら。",  # AI要約欄に表示される文言
#         "url": "https://example.com",            # クリック時の遷移先
#         "imageUrl": "https://example.com/banner.jpg",  # 任意。省略可
#         "color": "#eab308",                      # 任意。省略時は金色になる
#     },
# ]
SPONSOR_PINS = []

# 注意: サイトタイトル/サブタイトル(「せかにゅ」「ニュースと地理」)や、
# ダークモード・検索・投げ銭リンクなどのフロント側設定は index.html 側に直接
# 書いてある(フロントは静的1ファイルでテンプレート化していないため)。
# 変更する場合は index.html の該当箇所(#site-title, SUPPORT_URL 等)を編集すること。
