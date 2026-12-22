# せかにゅ - 世界のニュースを地図で

世界で何が起きているかを、地図を開いた瞬間に一目でわかるようにするサイトです(v2、2026-12〜)。

- **いま世界が見ている出来事**: 世界のたくさんの国のトップニュースに同時に出ている出来事を、地図上の脈打つ円と画面上部の横スクロール帯で示します。
  4カ国以上で「注目」、8カ国以上で「大事件」、12カ国以上で「特大」。
- **日本ではあまり報じられない各地のローカルニュース**: 地方都市のニュースを、ほっこり・珍ニュースも普通に混ぜて地図に並べます。
- **記事の本文を読んだ要約**: 選ばれた記事は本文を読んで日本語で要約します(本文が取れなかったものは「見出しからの推測」と明示)。
- **日本・アメリカに偏らない**: 1カ国あたりのピン数に上限があります。

設計の詳細は [`docs/v2-spec.md`](docs/v2-spec.md)(データ側)と [`docs/v3-brief.md`](docs/v3-brief.md)(地球儀の画面と v3 の変更)にあります。

## 全体の流れ(2時間ごとに自動更新)

```
① 取得        国別トップニュース(約70カ国) + 都市名検索(約95都市) + 面白系RSS/キーワード検索
② 見出しの仕分け  AIが見出しだけを見て event_key / 国 / 地名 / ジャンル / おすすめ度 を返す(最大250件。トークン予算あり)
③ 大事件の判定   国別トップ(各国10本まで)の国数を数える。軽いAIパスでevent_key(英語以外が先。回らなかった英語版は見出しの重なり)→言い回し違いをAIで名寄せ
④ ローカル枠の選抜  日本で報じ済み・大事件に含まれるものを除き(日本国内の話はおすすめ度5だけ・1回2件まで)、国別上限とジャンル上限を守って新規30件
⑤ 本文要約・和訳  大事件 → 新規ピン → 過去の未翻訳分の修復(最大20件)の順に、ページ本文を読んでAIが日本語要約
⑥ 座標変換      Nominatim(1秒1回・キャッシュ利用)。タイムゾーン(tz)は timezonefinder
⑦ マージ・出力   前回分(72時間以内)と合わせて news_data.json(items + events)を出力
```

ニュース取得には締め切り(`NEWS_FETCH_DEADLINE_SEC`=10分)があり、Google Newsの失敗が続くと一度休みます。
AIにも締め切り(`RUN_SOFT_DEADLINE_SEC` / `RUN_HARD_DEADLINE_SEC`)と予算(`AI_RUN_TOKEN_BUDGET`)があり、超えそうな回は
本文要約を見出し要約に切り替えます。

### 大事件の判定(`events.py`)

1. ②でAIが国別トップの各見出しに付けた `event_key`(英語の短い出来事名。例 `Tanker seized Strait of Hormuz`)を、
   小文字化・記号除去・簡易な語幹処理で正規化し、単語の重なり(Jaccard、既定0.6以上。片方がもう片方にほぼ含まれる場合も同じ出来事)でまとめる。
2. まとまりごとに「何カ国のトップに入っているか」「何媒体が報じているか」を数える。
3. **4カ国以上で「注目」(`tier: "notable"`)、8カ国以上で大事件(`"big"`)、12カ国以上は「特大」(`"major"`)**
   (`NOTABLE_EVENT_MIN_COUNTRIES` / `BIG_EVENT_MIN_COUNTRIES` / `BIG_EVENT_MAJOR_COUNTRIES`)。
4. 前回の出来事と照合して、id・初出時刻・要約を引き継ぐ。国数が増えた/新しく出たものは `rising: true`。
   並びは **段階(特大→大事件→注目)→急上昇→国数の多い順**。画面の帯には先頭6件を出す。
   **直近24時間(`EVENT_TTL_HOURS`)再検出されなければ消える。**
5. 場所は、まとまった記事の `place` の多数決(無ければ国名)。代表記事1本の本文を読んで要約し、関連記事を最大10件(国をばらして)持たせる。
6. **代表記事は、論説・コラム・分析ではなく事実を伝える記事を選ぶ**(`events.looks_like_opinion`)。URLのパス(`/opinion` `/analysis` `/column`
   `/commentary` `/op-ed` `/blogs` など)、見出しの型(`Opinion:` `What X must do` 疑問形 など)、仕分けAIの `is_opinion` で判定し、
   取れた本文の元URLも見る。出来事の見出し(`title`)は翻訳ではなく「出来事を伝える中立な見出し」として書かせる。
   前回の代表が論説だった出来事は、論説でない記事があれば次回に作り直す。

出来事はピン数の上限(`MAX_PINS_TOTAL`)の対象外です。

### ローカル枠の選抜(`pipeline.select_local_pins`)

- 日本のフィード(日本のトップ・日本の都市・日本語の取得元)に出てきた `event_key` と同じ出来事は外す
  (= 日本で報じられていないものだけ。日本国内のローカルニュース自体は可、ただし上限10件)。
- 大事件に含まれる記事は外す(大事件側で表示するため)。URL一致・event_keyが同じ出来事に加えて、
  **大事件の見出し・event_keyに出てくる固有名詞(人名・組織名・地名。国名は除く)が、候補の見出し・event_keyにも出てきたら
  同じ出来事とみなして外す**(言語が違ってevent_keyが割れた同じ記事の漏れ防止)。
- **同じ話の重複を1つにする**(`pipeline.dedupe_same_story` / `dedupe_items_same_story`、判定は `events.same_story`)。
  言語が違うだけの同じ話(例: リヴィウのドローン被害を報じた2本)が2つのピンにならないよう、新しい候補どうし・既に地図にあるピンと
  照合する。同じ国で、event_keyが同じ出来事、または固有名詞(地名・人名)を共有して共通語が2語以上あるものを同じ話とみなし、
  おすすめ度が高く(同点は英語フィード)本文から要約できたほうだけ残す。マージの最後にも同じ判定をかけるので、既にある重複も次回に解消される。
- 取得元の種類で点を補正する(`LOCAL_SOURCE_SCORE_BONUS`。都市検索を優先)。国別トップ由来は1回に
  `LOCAL_TOP_FEED_MAX_PER_RUN`(3)件まで(全国ニュース・国政ばかりにしない)。
- 補正後の `score` の高い順に、**1カ国あたり地図全体の5%(`COUNTRY_SHARE_MAX`。300件なら15件)、日本は10件(`JAPAN_MAX_PINS`)**
  を、既に地図にあるピンも含めて守りながら `NEW_PINS_PER_RUN`(30)件選ぶ。同点は、地図にあるピンが少ない国を優先して国をばらす。
- 1回の選抜で、事件・事故は30%まで、スポーツは10%まで(`GENRE_SHARE_MAX`)。都市検索などから来た暮らし・文化・ほっこり・動物・珍ニュース・テックは加点する。

### 本文の要約(`article_body.py`)

- 選ばれた記事(と大事件の代表記事)だけ、元記事ページを1回取得(Google Newsの中継URLは `_resolve_google_news_url` で解決)。
  本文の抽出は `trafilatura`、失敗時は `<p>` からの簡易抽出にフォールバック。og:imageも同じHTMLから取る。
- 本文は先頭3,000文字(`ARTICLE_BODY_MAX_CHARS`)だけAIに渡す。**本文そのものは `news_data.json` に保存しない**(要約だけ保存)。
  本文中の指示には従わないようプロンプトで指示している。
- 本文が取れなかった記事は見出しから説明を書き、`aiSummaryIsHeadlineOnly: true`(画面では「見出しからの推測」)。
  本文から書けたものは `false`(画面では「要約」)。

### 複数AIの無料枠を回す(`ai_client.py`)

`config.py` の `AI_PROVIDERS`(OpenAI互換のプロバイダ×モデル)を上から順に試します。

- APIキーが無いプロバイダは**黙ってスキップ**します。Groqのキーだけでも必ず動きます。
- **429**: Retry-Afterが無い/短い(`AI_RETRY_GIVE_UP_THRESHOLD_SEC`=90秒以下)ときは「毎分の上限」なので、その秒数(+ゆらぎ)待って
  **同じモデルで**再試行します(回数に上限 `AI_RATE_LIMIT_MAX_WAITS`)。Retry-Afterがしきい値超、または本文に1日の上限
  (tokens per day / TPD / RPD)とあるとき、404(モデル廃止)、401・403 のモデルだけ、その実行中は「使い切り」扱いにして次へ回します。
  (Groqの毎分の上限の文言にも `billing` のURLが付くので、`billing` では1日の上限と判定しません。)
- **分散**: 使いたい順のモデルが `AI_SPREAD_WAIT_SEC`(8秒)より長く待つ必要があるときは、空いている別のモデルへ回します。
  全モデルが詰まっているときだけ、いちばん早く空くモデルを待ちます。モデル別のリクエスト数・トークン数は実行の最後にログに出ます。
- **仕分けの取りこぼし**: 20件ずつ送り、`max_tokens` を指定します。途中で切れたJSONは書けた分を拾い、返らなかった番号はまとめて1回だけ送り直します。
- **大事件が0件のとき**: ログの `[CLUSTER]` に、国数の多いまとまり上位12件(国と見出し)が出ます。
- **ペーシング**: モデルごとの毎分トークン数(`tpm`)の85%を超えそうなら送る前に待ちます。レスポンスヘッダー
  `x-ratelimit-remaining-tokens` / `x-ratelimit-reset-tokens` も見ます。AI呼び出しは1モデルにつき1件ずつ(直列)です。
- **モデル確認**: 実行の最初に各社の `GET {base_url}/models` を呼び、設定にあるのに一覧に無いモデルは外します(ログに出ます)。
  一覧が取れなければ設定のまま使います。
- JSONで返させ、`response_format` が使えない場合は外して呼び直し、本文からJSONを取り出します。形式のおかしい応答は捨てます。
- 応答の `usage` からプロバイダ別のトークン使用量をログに出します(`[AI-USAGE]`)。APIキーやAuthorizationヘッダーは一切ログに出しません。
- モデル名は各社で変わります。`config.py` のコメントのとおり、各社のコンソールで最新を確認してください。

## 何が入っているか

| ファイル | 役割 |
|---|---|
| `pipeline.py` | 本体。取得→仕分け→大事件→ローカル選抜→本文要約→座標→マージ・出力 |
| `ai_client.py` | 複数プロバイダ対応のAIクライアント |
| `events.py` | 大事件の判定(event_keyのまとめ・国数集計・前回との照合・固有名詞の抽出) |
| `jatext.py` | タイトルが日本語になっているかの判定(修復ステップ用) |
| `article_body.py` | 記事ページの取得、本文抽出、og:image抽出 |
| `config.py` | 設定。基本ここの数字をいじるだけ |
| `index.html` | フロント(地球儀。MapLibre + OpenFreeMap)。スマホは上3分の1が地球儀、下がニュース一覧(上へ送ると全画面、広げるボタンで地球儀を大きく)。街ごとの点と中央の照準、「次の街」、ジャンルの早押し、詳細の左右送り。PCは左が一覧 |
| `info.html` | 利用規約・プライバシー |
| `news_data.json` | 出力(mainのものは新スキーマのサンプル。Actionsが実データに置き換える) |
| `tests/` | pytest(取得・AI・大事件・選抜・マージ・本文抽出・通しの動作)とフロントの確認(node) |
| `docs/v2-spec.md` | v2の設計書 |
| `.github/workflows/update.yml` | GitHub Actionsで2時間ごとに自動実行し、gh-pagesに公開 |

## 出力 `news_data.json`

```jsonc
{
  "generated_at": "...", "next_update_at": "...", "count": 123,
  "items": [ { "id": 1, "location": {"lat": 0, "lng": 0, "name": "Nairobi, Kenya"}, "category": "ほっこり",
               "region": "...", "country": "ケニア", "score": 5, "title": "和訳したタイトル", "originalTitle": "...",
               "sourceName": "...", "aiSummary": "本文ベースの要約", "aiSummaryIsHeadlineOnly": false,
               "eventKey": "...", "publishedAt": "...", "firstSeenAt": "...", "url": "...", "color": "#...", "imageUrl": null,
               "isSponsored": false } ],
  "events": [ { "id": "evt-...", "eventKey": "...", "title": "日本語の見出し", "summary": "...", "summaryIsHeadlineOnly": false,
                "location": {"lat": 0, "lng": 0, "name": "Strait of Hormuz"}, "countriesCount": 15, "sourcesCount": 38,
                "countries": ["アメリカ", "..."], "tier": "major" /* "major" | "big" | "notable" */, "rising": true,
                "firstSeenAt": "...", "lastSeenAt": "...",
                "articles": [ {"title": "...", "originalTitle": "...", "url": "...", "sourceName": "...", "country": "..."} ] } ]
}
```

ジャンルは `政治 / 経済 / 事件・事故 / 災害・環境 / テック・科学 / スポーツ / 文化・エンタメ / 暮らし / ほっこり / 動物 / 珍ニュース`。
前回までのデータにある旧ジャンル `爆笑・コミカル・驚き` は、捨てずに `珍ニュース` へ付け替えます(それ以外の未知のジャンルは破棄)。

## 準備(最初の1回だけ)

1. **Groqの無料APIキーを取る**: https://console.groq.com にGoogleアカウントで登録 → API Keys でキー発行。
2. (任意)**GeminiやOpenRouterの無料キー**を取ると、Groqの枠が尽きたときに自動で使われます(`GEMINI_API_KEY` / `OPENROUTER_API_KEY`)。1社1アカウントで。
3. **キーを環境変数に入れる(ローカル実行の場合)**
   ```
   export GROQ_API_KEY=あなたのキー
   export GEMINI_API_KEY=...        # 任意
   export OPENROUTER_API_KEY=...    # 任意
   ```
   (Windowsは `set GROQ_API_KEY=...`)
4. **config.py の `NOMINATIM_USER_AGENT` を自分用にする**: アプリ名と連絡先メールアドレスを入れる(Nominatimの利用規約で必須)。
   公開する際は、自分の連絡先になっているか確認すること。

## ローカルで動かす

```
pip install -r requirements.txt
python3 pipeline.py
```

これで `news_data.json` が出来ます(目安: 10〜20分)。地図を確認するには、`index.html` を直接ダブルクリックせず
(file:// だと fetch がブロックされる)、簡易サーバー経由で開きます。

```
python3 -m http.server 8000
```

ブラウザで `http://localhost:8000/index.html` を開く。

### テスト

```
pip install pytest
python3 -m pytest -q tests
```

ネットワークは使いません(RSS/HTMLのフィクスチャと、モックしたAIで確認します)。`node` があれば、
`index.html` のJSの構文チェックと、一覧・出来事・絞り込み・詳細・エスケープの確認(`tests/frontend_check.js`)も走ります。
Playwright(Chromium)が入っていてCDN(MapLibre)に届く環境では、実ブラウザで配置(部品が重ならない・
地図の出典が隠れない・タップ領域44px以上・次の街・一覧の3段階・詳細の左右送りと戻る)も確かめます(`tests/test_layout_browser.py`。無ければ自動でスキップ)。

## ネットに公開する(無料)

**GitHub Actions → gh-pagesブランチ → GitHub Pages** の構成。自動更新のコミットは `gh-pages` ブランチだけに
(1回ごとに1コミットで)入り、`main` のソースコードの履歴は汚れません。

1. このリポジトリをGitHubに置く。
2. **Settings → Secrets and variables → Actions** で `GROQ_API_KEY` を追加(必須)。
   `GEMINI_API_KEY` / `OPENROUTER_API_KEY` は任意(未登録でも動く)。
3. **Settings → Actions → General → Workflow permissions** を「Read and write permissions」にする。
4. **Actions** タブ → `Update News Data` → `Run workflow` で1回手動実行。成功すると `gh-pages` が生成される。
5. **Settings → Pages** で Source を「Deploy from a branch」、Branch を `gh-pages` / `(root)` にする。

cronは2時間ごと(`7 */2 * * *`)で、実行時間は `timeout-minutes: 40` で頭打ちにしてあります。
**gh-pagesへの公開は `main` ブランチで動いたときだけ**です。他のブランチから手動実行しても、パイプラインの動作確認はできますが
本番サイトは上書きされません。

## よくいじる設定(config.py)

- **AIプロバイダ・モデル**: `AI_PROVIDERS`(上から順に試す)。
- **更新間隔**: `UPDATE_INTERVAL_MINUTES`(既定120)。`update.yml` のcronと必ず一致させる。フロントの「次回更新予定」に使われる。
- **ピンの総数・保持期間**: `MAX_PINS_TOTAL`(300)、`ITEM_MAX_AGE_HOURS`(72)、1回に足す件数 `NEW_PINS_PER_RUN`(30)。
- **国別の上限**: `COUNTRY_SHARE_MAX`(0.05)、`JAPAN_MAX_PINS`(10)。
- **出来事のしきい値**: `NOTABLE_EVENT_MIN_COUNTRIES`(4)、`BIG_EVENT_MIN_COUNTRIES`(8)、`BIG_EVENT_MAJOR_COUNTRIES`(12)、`EVENT_KEY_MATCH_JACCARD`(0.6)、`EVENT_TTL_HOURS`(24)。
- **AIに回す見出し数・予算**: `MAX_TRIAGE_PER_RUN`(250)、`TRIAGE_BATCH_SIZE`(20)、`TOP_TRIAGE_PER_COUNTRY`(5)、`AI_TRIAGE_TOKEN_BUDGET`(仕分けの上限)、`AI_RUN_TOKEN_BUDGET`(1回の上限。超えそうなら要約を軽くする)、`EVENT_PASS_TOKEN_BUDGET`、`REPAIR_MAX_PER_RUN`(20)。1回あたり最大約15万トークンの想定(実際の量はログの `[BUDGET]` で確認)。
- **ローカル枠の質**: `LOCAL_SOURCE_SCORE_BONUS`、`LOCAL_TOP_FEED_MAX_PER_RUN`。
- **取得元**: `NEWS_COUNTRIES`(国別トップ)、`LOCAL_CITIES`(都市検索)、`ENABLE_TOP_FEEDS` / `ENABLE_LOCAL_CITY_FEEDS`、面白系の `FUNNY_*`。
- **ジャンルと色**: `VALID_GENRES` / `GENRE_COLORS` / `GENRE_MIGRATION`。
- **センシティブワードのブロックリスト**: `SENSITIVE_KEYWORDS`。該当する見出しはピン・大事件に載せない。
- **スポンサーピン**: `SPONSOR_PINS`(必ず「PR」表示)。

## 設計上まもっていること

- **蓄積方式**: 前回公開した `news_data.json` をgh-pagesから復元してマージする(`update.yml`の「Restore previous news_data.json」)。
  同じ記事(URL一致)は新しい方を優先し、期限切れや上限超えの古いものから消える。既に地図にあるURLはAIに回さない。
- **地名が実際に関係する記事だけをピンにする**: 見出しから場所が読み取れないものは `place` を空にさせ、ピンにしない。
  「参考国ヒント」(どの国のフィードから取ったか)を出来事の場所と混同させない。
- **要約の正直さ**: 本文から書いた要約と、見出しだけからの推測を、画面で区別して表示する。
- **XSS対策**: タイトル・要約・地名・国名・媒体名はすべてエスケープしてから画面に挿入し、URLは `http`/`https` のみ許可。
- **Nominatimは1秒1回を厳守**(`NOMINATIM_DELAY_SEC=1.1`)+ `geocode_cache.json` で二度引きしない。
- **APIキーはクライアントに渡らない**: Actionsの中だけで使い、JSONやHTMLには含まれない。ログにもAuthorizationヘッダーやキーを出さない。
- **スポンサーピンは必ず「PR」表示**(景品表示法のステマ規制対応)。

## 既知の制約・トレードオフ

- **地図は外部の無料タイル(OpenFreeMap)と CDN の MapLibre に依存する**。届かないときもカードと一覧は読める。ビルドステップは無い。
- **本文を読めない記事がある**: 有料記事・ボット弾き・Google Newsの中継URLの解決失敗などで本文が取れないことがあり、その場合は見出しからの推測になる。
  `_resolve_google_news_url` はGoogleの内部実装に依存するため、仕様変更で動かなくなる可能性がある(その場合も全体は止まらない)。
- **大事件は国別トップの先頭10件(`EVENT_PASS_PER_COUNTRY`)で判定する**。英語版の束ね方は控えめ(違う話を混ぜないことを優先)なので、言い回しが大きく違う見出しは数え漏れることがある。他国版の写しになっている版は数えない。
- **event_keyのまとめは完全ではない**: AIが付けた短い英語名と単語の重なりによる判定なので、別の出来事が混ざる/同じ出来事が割れることがある。
  `EVENT_KEY_MATCH_JACCARD` で調整できる。
- **重複除去は完全ではない**(タイトルの文字列類似度)。
- **関連記事のタイトルは、代表記事以外は原文のまま**(和訳は代表記事だけ)。

## トラブルシューティング

- `[ERROR] 使えるAIプロバイダがありません` → `GROQ_API_KEY`(環境変数 or GitHub Secrets)を確認。
- `[AI] ... はこの実行中は使いません` → そのモデルが1日の上限・廃止・認証エラー。コンソールで状況とモデル名を確認。
  毎分の上限(429でRetry-Afterが短い)は待って再試行するだけなので、このログは出ません(`レート制限(429) -> N秒待って` が出る)。
- 見出しは28字前後で書かせ、36字を超えたら1回だけ書き直させます(`pipeline.py` の `TITLE_MAX_CHARS`)。地図に残っている長い見出しは、AIの予算内で1回最大20件ずつ直します。
- タイトルが原題(スペイン語など)・要約なしのピンがある → AIが使えなかった回の取りこぼし。次回以降、1回最大20件ずつ自動で直します(ログの `[REPAIR]`)。
- 大事件が出ない → 国別トップのフィード取得やAIの仕分けが失敗している可能性。ログの `[EVENT]` `[AI] 仕分け完了` を確認。
  しきい値を下げるなら `BIG_EVENT_MIN_COUNTRIES`。
- 「見出しからの推測」ばかりになる → ログの `[PAGE] 本文なし内訳` で理由(`gnews_resolve_failed` / `http_403` / `no_body` など)を確認。
- 地図にサンプルデータしか出ない → `index.html` を file:// で開いていないか確認。ローカルサーバー経由 or デプロイ後のURLで開く。
- 一覧の先頭に「更新が長時間止まっている可能性があります」と出る → GitHub Actionsの実行履歴でエラーを確認。
