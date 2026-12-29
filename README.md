# tennis-booking — 駒場庭球場の空き監視

目黒区施設予約システムの「駒場体育館 → 駒場庭球場」を定期的に確認し、新しい空きをDiscordへ通知し、条件を満たす場合に自動予約するPythonスクリプトです。

**現在はMac mini上のmacOS LaunchAgentで運用しています。** AWSの定期実行は停止し、固定IPv4も解放済みです（2026年11月28日移行）。

## 仕様

| 項目 | 内容 |
| --- | --- |
| 予約サイト | https://resv.city.meguro.tokyo.jp/Web/ |
| 対象施設 | 駒場体育館内の駒場庭球場 |
| 対象コート | A面・B面・C面・D面兼ゲートボール場 |
| 対象日 | 日本時間の今日を含む14日間のうち、土曜・日曜・日本の祝日 |
| 対象時間枠 | サイトの時間帯別空き状況に表示される枠 |
| 確認間隔 | 90秒（1分30秒） |
| 監視時間帯 | 毎日4:00〜翌1:00 JST（1:00は含まない）。1:00〜3:59は空き取得を行わずログの掃除だけ実行 |
| 通知条件 | 前回「○」ではなかった枠が「○」になったとき。前回「－」だった枠は通知対象外 |
| 通知内容 | 日付・コート・時間帯・予約サイトのリンク |
| ブラウザ | PlaywrightのヘッドレスChromium |
| 状態の保存先 | `.local/state.json`（ローカルファイル） |
| 外部連携 | Discord Webhook。通常運用時にAWSへの接続は不要 |

空き状況の取得はログイン不要です。自動予約を有効にすると、スポーツ利用者としてログインし、条件に合う枠の申込まで行います。

## 自動予約の条件と予定表

ダッシュボードの「自動予約・予定表」で、日単位の予約NGを登録します。対象日はクリックで予約可／NGを切り替えられます。NGにしても既に成立した予約をキャンセルすることはありません。

| 条件 | 現在の設定 |
| --- | --- |
| 曜日・時間帯 | 従来の監視対象と同じ。14日間の土日祝、サイトに表示される枠 |
| 直近日の除外 | 実行日から3日後まで予約しない。例：12/8実行なら12/12以降 |
| 1日の上限 | 1枠。Macの申込履歴に加え、サイトの既存予約一覧で同日の予約を確認 |
| 料金上限 | 1枠2,400円。料金不明・追加の備品使用料ありの場合は申し込まない |
| 利用人数・使用目的 | 2名・硬式テニス |
| 予定表 | NG日の申し込みを除外。申込ボタンを押す直前にも再確認 |
| 開始・停止 | ダッシュボードの「自動予約を開始／停止」、または下記コマンド |

検知した同じ実行の中で、Discord通知の送信を待たずに申込処理へ進みます。最初に条件に合う1枠を処理します。別日の候補が残っている場合は次の定期実行で確認します。空き状況の確認自体は約90秒間隔なので、空き発生と同時の予約を保証するものではありません。

既に空いている枠も毎回条件を再評価します。NG解除・日付の進行・自動予約の再開後にも、条件を満たせば予約対象になります。料金・利用日・時間帯・施設・コート・人数・目的が一致しない確認画面では申込を止めます。

### ログイン情報の保存と確認

```bash
# Mac向け追加パッケージ
venv311/bin/pip install -r requirements-mac.txt

# スポーツの利用者登録番号・パスワードを対話入力してMacキーチェーンへ保存
venv311/bin/python scripts/booking.py credentials

# ログインと既存予約一覧の読み取りテスト（申込なし）
venv311/bin/python scripts/booking.py check

# 指定した空き枠で、申込前の内容確認画面までテスト（申込ボタンは押さない）
venv311/bin/python scripts/booking.py preview --date YYYY-MM-DD --court C面 --slot '15:00〜16:00'

# 検証完了後に自動予約を有効化／停止
venv311/bin/python scripts/booking.py enable
venv311/bin/python scripts/booking.py disable
```

パスワードは `jp.tennis-booking.meguro` のサービス名でMacキーチェーンに保存し、JSON・SQLite・Gitには保存しません。Macログイン時のキーチェーンがロックされている場合や、アクセス許可を求められた場合は利用者側で解除・許可が必要です。Discord Webhookの既存保存先は引き続き `.local/config.json` です。

### 予約結果の確認と二重予約の防止

申込直前に `.local/booking.sqlite3` へ送信予定を保存します。完了画面と予約番号を確認できたら予約成功として記録し、Discordに結果を通知します。タイムアウト・強制終了・完了画面の形式変更などで結果が不明な場合、その日は再申込を止めます。ダッシュボードの「結果要確認」または「処理中・要確認」を見て、予約サイトの予約一覧を直接確認してください。

この予約履歴は監視ログの30日削除とは別で、自動削除しません。結果不明の記録を消して予約を再開すると二重予約につながる場合があります。既存予約一覧に表示される同日の他施設・支払日なども安全側に除外する場合があります。サイトで手動キャンセルしてもMacの成功履歴による同日の再申込は自動再開しません。

NG日や停止設定の変更と申込直前の処理はロックで調整します。「申し込み処理中」と表示された場合は少し待って保存し直してください。既に申込が送信された後の停止操作で、その申込を取り消すことはできません。

## 実行の仕組み

```text
macOS launchd（約90秒ごと）
  → src.local_watch
      → ファイルロックで重複実行を防止
      → ログのローテーション・古いバックアップの削除
      → 時間帯を確認（4:00〜翌1:00未満）
      → Chromiumで空き状況を取得
      → 自動予約が有効なら、予定表・日付・上限・既存予約を確認して申込
      → 新しい空きと自動予約の結果をDiscordへ通知
      → 正常終了後に状態ファイルと最終成功日時を更新
```

- 実行ごとにPythonとChromiumを起動します。ターミナルを開いておく必要はありません。
- 1回の実行には150秒のタイムアウトを設定しています。実行中に次の90秒間隔が来た場合は重複実行せずスキップするため、取得完了の間隔が90秒を超える場合があります。
- 取得・抽出・通知に失敗した場合は状態を更新せず、次の定期実行で再試行します。
- 状態ファイルは一時ファイルに書き込んでから置き換え、途中書き込みによる破損を防ぎます。
- 対象日の抽出漏れを検出した場合は、空の状態で上書きせずエラーにします。
- 通知と状態保存は別処理のため、通知成功後に状態保存が失敗すると、次回に同じ通知が届く可能性があります。
- 予約サイト側からのプッシュ通知ではないため、確認と確認の間に発生して消えた空きは検出できません。

### Macの稼働条件

ユーザーのログイン中に動作し、画面ロック・ディスプレイ消灯中も実行されます。本体のスリープ・ログアウト・電源OFF・回線断中は監視できません。再起動後はユーザーのログインで復帰します。FileVaultが有効な場合などは、停電後の自動再起動だけでは監視が再開しないことがあります。

本体の自動スリープを無効にしてください。監視間隔は厳密な時刻保証ではなく、Macの負荷やスリープなどの影響を受けます。

## 友達と共有する予約予定表（ChatGPT Sites）

共有URL: https://courtwatch-shared-calendar.nativecustard8.chatgpt.site

ChatGPTでログインし、招待された人だけがアクセスする非公開サイトです。初期状態は所有者だけに公開しています。ダミーのメールアドレスへの招待は送っていません。友達の実際のメールアドレスが決まってから、Sitesのアクセス許可に追加します。

- 友達が変更できるのは**日ごとの予約可／NG**だけです。
- 自動予約全体のON／OFF、料金上限、ログイン情報の変更は共有サイトから行えません。
- NG設定と変更者・日時はSitesのD1に保存し、変更履歴は30日保持します。
- Macが監視の実行ごとに最新NGを取得します。申込直前にも再取得します。
- 申込直前は対象日を共有側でも短時間ロックし、NG変更と申込の競合を防ぎます。「申し込み処理中」と出た場合は少し待って再試行してください。
- 共有側に接続できない場合、古い予定表で申し込まず自動予約を見送ります。空き確認・Discord通知は継続します。
- 予約サイトの利用者登録番号・パスワードや予約番号は共有サイトへ送信しません。共有するのはNG日、予約済み／結果確認中の日付、監視対象日、Macの同期状況です。

接続情報はMacキーチェーンの `jp.tennis-booking.shared-calendar` に保存します。`.local/shared-calendar.json` には有効フラグと共有サイトURLのみを保存します。通常の予約認証情報とは別です。

共有機能が有効な間、ローカルダッシュボードのNG変更も共有サイトへ保存されます。Macが停止中でも共有サイトで予定を編集でき、Mac再開時に反映されます。サイトの同期表示は監視実行に合わせて更新するため、監視時間外は更新が止まります。

共有サイトのソースは `shared-calendar-site/` とSites専用の非公開ソースリポジトリで管理します。Mac側のGitHubリポジトリにはその作業ディレクトリを含めません。公開・アクセス許可はSitesで管理し、MacのHTTPポートをインターネットへ公開しません。

## ローカルダッシュボード

ブラウザで **http://127.0.0.1:8765** を開くと、CloudWatch風の監視画面を表示できます。このMac内だけでアクセス可能で、外部公開やクラウドへの履歴転送は行いません。ダッシュボード自体はPython標準ライブラリで動き、自動予約の認証情報保存にはMac用のkeyringを使用します。

- 最終成功時刻と、正常・失敗・停止・監視時間外・長時間成功なしの状態表示
- 過去1時間／6時間／24時間／7日間の成功率、実行回数、失敗・中断数、平均／95パーセンタイル実行時間
- 時系列の実行ステータスと、成功／失敗・中断／実行中による絞り込み
- 各実行の取得枠数、新しい空きの数、出力ログ、エラー詳細
- `watch.log`／`stderr.log`／`stdout.log` の末尾48KBを表示・コピー
- 日単位の予約NG設定、自動予約の開始・停止、申込履歴
- 画面は10秒ごとに自動更新。Webhook URLは表示時・履歴保存時に伏せ字へ変換

```bash
cd ~/github/tennis-booking

# ブラウザで開く
venv311/bin/python scripts/mac_dashboard.py open

# サービスの状態確認
venv311/bin/python scripts/mac_dashboard.py status

# 初回のみ：ログイン時の自動起動と常駐を登録
venv311/bin/python scripts/mac_dashboard.py install

# ダッシュボードだけ停止・登録解除（空き監視は継続）
venv311/bin/python scripts/mac_dashboard.py uninstall
```

現在のMacには登録済みです。自動起動設定は `~/Library/LaunchAgents/jp.tennis-booking.dashboard.plist` です。ブラウザを閉じても監視と履歴保存は続きます。ダッシュボードのPythonコードを更新した場合は、ダッシュボードだけ `uninstall` → `install` で再起動してください。HTML・CSS・JavaScriptの変更はページ再読み込みで反映されます。

実行履歴は `.local/history.sqlite3` に保存し、30日を過ぎた記録は自動削除します。SQLiteは削除済み領域を後続の記録に再利用します。各実行の出力ログとエラー詳細はそれぞれ最大32,000文字に制限します。ログファイルの約28MB上限とは別の保存領域です。

導入前の `watch.log` から成功・失敗履歴を初回起動時に取り込みます。過去ログの実行時間は不明なので「未計測」と表示し、時間の平均・95パーセンタイルの集計から除外します。古い履歴の実行日時は完了ログの時刻です。強制終了などで完了記録が残らない実行は「中断」として扱います。時間帯・重複実行防止によるスキップは実行回数に含めません。

ダッシュボードが開けない場合は `status` で起動状態を確認してください。手動で調査する場合はサービスを停止してから `venv311/bin/python -m src.dashboard` で起動するとエラーをターミナルに表示できます。ポート8765を他のアプリが使用している場合は競合します。

## 日常の使い方

以下はリポジトリのディレクトリで実行します。

```bash
cd ~/github/tennis-booking
```

### 稼働状況を確認

```bash
venv311/bin/python scripts/mac_watch.py status
```

| 表示 | 意味 |
| --- | --- |
| `runs` | このLaunchAgentの実行回数 |
| `last exit code = 0` | 直近の実行が正常終了。監視時間外のスキップも含む |
| `state = not running` | 実行間の待機中なら正常 |
| `run interval = 90 seconds` | 実行間隔 |

取得が成功しているかは、次の最終成功日時も確認してください。

```bash
cat .local/last_success
```

### 成功・失敗ログを確認

```bash
# 直近50行
tail -n 50 .local/watch.log

# リアルタイム表示（終了はCtrl+C）
tail -F .local/watch.log

# 失敗の履歴
 rg -n 'Polling failed|ERROR|Traceback' .local/watch.log*

# 起動そのものの失敗など
tail -n 50 .local/stderr.log
```

`Polling succeeded` は取得・状態保存まで成功したことを示します。`Polling failed` の後には例外の詳細が記録されます。Discordに失敗通知を送る機能はありません。

施設別空き状況で明示的に「休館」と表示された日は、取得成功・予約可能枠なしとして扱います。休館日は時間帯の画面に表示されないため、選択前の表示を確認して記録します。年末年始などに休館日が混在していても、営業日の監視と自動予約は続きます。選択欄がないだけの日や、営業日の時間帯データが欠けた場合はエラーにして、以前の状態を保持します。

自動予約のログイン後は、お知らせのポップアップを閉じ、画面を覆う背景が消えたことを確認してから予約一覧・施設選択に進みます。

### 通知せずに取得テスト

```bash
venv311/bin/python scripts/mac_watch.py check
```

実サイトから取得して `.local/check.json` に保存します。Discord通知と本番の状態ファイル更新は行いません。定期監視が実行中でないタイミングで使ってください。

### 停止・再開

```bash
# 停止し、自動起動設定を削除（状態・設定・ログは残る）
venv311/bin/python scripts/mac_watch.py uninstall

# 再開：自動起動設定を登録し、その場で1回起動
venv311/bin/python scripts/mac_watch.py install
```

すでに登録済みの状態で `install` を再実行しないでください。登録内容を変更するときは `uninstall` → `install` の順です。Pythonコードだけの変更は次回の定期実行から反映されます。

LaunchAgentの設定ファイルは `~/Library/LaunchAgents/jp.tennis-booking.watcher.plist` です。リポジトリや仮想環境を移動・削除すると実行できなくなるため、その場合は登録し直してください。

## ログの容量管理

約90秒ごとの起動時に、監視時間外も含め自動で掃除します。

| ログ | 上限・保存数 |
| --- | --- |
| `watch.log` | 1ファイル約2MB、現在分＋バックアップ5個 |
| `stdout.log` | 2MB以上になったら末尾2MBを退避し、現在分を空にする。バックアップ3個 |
| `stderr.log` | `stdout.log`と同じ |
| すべてのバックアップ | 更新日時から30日を過ぎたら自動削除 |

バックアップ名は `watch.log.1` などで、番号が小さい方が新しいものです。通常の保持容量は合計約28MBです。次の掃除までの出力や、単一の大きなログ記録によって一時的に超える場合があります。現在のログは古くても削除しません。状態・設定ファイルは掃除の対象外です。

## ファイル構成

| パス | 役割 |
| --- | --- |
| `src/local_watch.py` | Mac定期実行の入口、ロック、時間帯・タイムアウト管理 |
| `src/main.py` | 取得・差分検出・通知・状態更新 |
| `src/scraper.py` | Playwrightで予約サイトを操作・抽出 |
| `src/dates.py` | 日本時間と土日祝日の判定 |
| `src/diff.py` | 新しく空いた枠の検出 |
| `src/notify.py` | Discordへの通知 |
| `src/state.py` | ローカル／旧S3の状態読み書き |
| `src/dashboard.py` | ローカル専用のダッシュボードHTTPサーバー・読み取りAPI |
| `src/run_history.py` | 実行履歴の保存・30日保持・過去ログ取込 |
| `dashboard/` | ダッシュボードのHTML・CSS・JavaScript |
| `scripts/mac_dashboard.py` | ダッシュボードの登録・停止・状態確認・ブラウザ起動 |
| `.local/history.sqlite3` | 実行履歴。Git管理対象外 |
| `src/auto_booking.py` | ログイン・既存予約確認・コート選択・申込前照合・確定処理 |
| `src/booking_store.py` | NG日・予約条件・二重送信防止の申込履歴 |
| `src/booking_credentials.py` | Macキーチェーンの認証情報読み書き |
| `scripts/booking.py` | 認証情報設定・ログイン確認・申込前プレビュー・開始停止 |
| `src/log_cleanup.py` | 起動ログの容量制限とバックアップ削除 |
| `scripts/mac_watch.py` | 準備・取得テスト・登録・停止・状態確認 |
| `.local/config.json` | Discord設定。権限600、Git管理対象外 |
| `.local/state.json` | 現在の監視状態。Git管理対象外 |
| `.local/last_success` | 最後に取得成功した日本時間 |
| `.local/failure.png` | 取得エラー時のスクリーンショット（撮影できた場合） |
| `state.json` | 旧GitHub Actions用の過去のスナップショット。本番では使わない |
| `infra/terraform/` | 旧AWS環境。スケジュールは無効化済み |
| `docs/superpowers/` | 過去の設計・作業計画。現在の運用はこのREADMEを参照 |

`.local/` にはWebhook URLが含まれるので、GitHubへアップロードしないでください。

## セットアップ・移行

### Pythonとブラウザの準備

macOS、Python 3.11、インターネット接続、Discord Webhookを用意します。

```bash
git clone https://github.com/i-cezuki/tennis-booking.git
cd tennis-booking
python3.11 -m venv venv311
venv311/bin/pip install -r requirements.txt
venv311/bin/python -m playwright install chromium
```

### 旧AWSからの移行

このプロジェクトの既存AWS環境へのアクセス権とAWS CLIが必要です。**現在のMac運用では実施済みです。日常の起動時に `prepare` は不要です。**

1. `aws login` で認証する。
2. `venv311/bin/python scripts/mac_watch.py prepare` でSSMのDiscord設定とS3の状態を取得する。
3. `venv311/bin/python scripts/mac_watch.py check` で通知なしの実サイト取得を確認する。
4. AWSの `meguro-tennis-watcher-schedule` を停止する。
5. Lambdaの実行終了を待つ（タイムアウト60秒＋余裕）。
6. `prepare` を再実行して最終状態を引き継ぐ。
7. `install` を実行してMacを有効化し、ログと最終成功日時を確認する。
8. 不要なElastic IPを解放する。スケジュール停止だけでは固定IP課金は止まらない。

`prepare` は `.local/config.json` と `.local/state.json` を上書きします。Macでの運用開始後に安易に再実行すると、古いS3状態に戻って重複通知する可能性があります。

### AWSを使わず新しく開始する場合

`.local/config.json` に `{"webhook_url": "DiscordのWebhook URL"}`、`.local/state.json` に `{}` を用意します。設定ファイルを `chmod 600 .local/config.json` で保護し、`check` → `install` を実行します。**空の状態から初回実行すると、現在の「○」の枠が通知対象になります。** 新規開始時の初回通知を抑制する機能はありません。

### AWSへの復旧について

最初にMacの監視を停止します。必要に応じてMacの最新状態をS3へ引き継ぎ、ネットワーク構成を確認してからAWSのスケジュールを再開してください。解放済みの固定IPは同じアドレスで復元できません。

移行時に保存した `.local/aws-schedule.json` はこのMac固有のバックアップで、GitHubには含みません。Terraformのスケジュールは `DISABLED` にしています。旧Lambdaのデプロイと旧GitHub Actionsの監視は手動実行専用です。旧Actionsは古い状態を参照するため、手動実行で重複通知する可能性があります。

## トラブル対応

| 症状 | 確認すること |
| --- | --- |
| `last_success` が更新されない | 4:00〜翌1:00未満か、ログイン中か、本体がスリープしていないか、`status` とログを確認 |
| サービスが見つからない | `install` が済んでいるか確認 |
| Chromiumが見つからない | `venv311/bin/python -m playwright install chromium` を実行 |
| `Polling failed` が続く | `watch.log` の例外、ネット接続、サイトの休止・画面変更、`failure.png` を確認 |
| Discord通知が失敗する | Webhook URLの有効性を確認。失敗後は状態が更新されず次回再試行される |
| 実行は成功しているが通知がない | 新しい空きがない場合は正常。`0 new opening(s)` を確認 |
| 同じ通知が届く | 他の実行環境との二重稼働、状態ファイルの巻き戻し、通知後の状態保存失敗を確認 |

## 開発・テスト

MacではLinux/Lambda専用の3件（Chromium HOME、孤児ディレクトリ掃除、`/proc`の検証）を除外します。

```bash
venv311/bin/python -m pytest -q -k 'not uses_unique_chromium_home and not cleans_up_orphaned and not launches_chromium_with_core_dumps'
```

予約サイトの画面構成が変わった場合は `src/scraper.py`、対象日数は `src/main.py`、Macの監視時間帯は `src/schedule.py`、実行間隔は `scripts/mac_watch.py` の `StartInterval` を変更します。実行間隔を変えた場合はLaunchAgentを登録し直してください。タイムアウトとの整合性も確認します。
