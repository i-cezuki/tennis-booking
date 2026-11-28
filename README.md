# tennis-booking — 駒場庭球場の空き監視

目黒区施設予約システムの「駒場体育館 → 駒場庭球場」を定期的に確認し、新しい空きが出たらDiscordへ通知するPythonスクリプトです。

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
| 監視時間帯 | 毎日7:00〜23:59 JST。0〜6時台は空き取得を行わずログの掃除だけ実行 |
| 通知条件 | 前回「○」ではなかった枠が「○」になったとき。前回「－」だった枠は通知対象外 |
| 通知内容 | 日付・コート・時間帯・予約サイトのリンク |
| ブラウザ | PlaywrightのヘッドレスChromium |
| 状態の保存先 | `.local/state.json`（ローカルファイル） |
| 外部連携 | Discord Webhook。通常運用時にAWSへの接続は不要 |

サイトへのログインや自動予約は行いません。表示される空き状況を確認して通知します。

## 実行の仕組み

```text
macOS launchd（約90秒ごと）
  → src.local_watch
      → ファイルロックで重複実行を防止
      → ログのローテーション・古いバックアップの削除
      → 時間帯を確認（7〜23時台）
      → Chromiumで空き状況を取得
      → 前回の状態と比較して新しい空きだけDiscordへ通知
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

## ローカルダッシュボード

ブラウザで **http://127.0.0.1:8765** を開くと、CloudWatch風の監視画面を表示できます。このMac内だけでアクセス可能で、外部公開やクラウドへの履歴転送は行いません。追加のPythonパッケージは不要です。

- 最終成功時刻と、正常・失敗・停止・監視時間外・長時間成功なしの状態表示
- 過去1時間／6時間／24時間／7日間の成功率、実行回数、失敗・中断数、平均／95パーセンタイル実行時間
- 時系列の実行ステータスと、成功／失敗・中断／実行中による絞り込み
- 各実行の取得枠数、新しい空きの数、出力ログ、エラー詳細
- `watch.log`／`stderr.log`／`stdout.log` の末尾48KBを表示・コピー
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
| `last_success` が更新されない | 7〜23時台か、ログイン中か、本体がスリープしていないか、`status` とログを確認 |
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

予約サイトの画面構成が変わった場合は `src/scraper.py`、対象日数は `src/main.py`、Macの監視時間帯は `src/local_watch.py`、実行間隔は `scripts/mac_watch.py` の `StartInterval` を変更します。実行間隔を変えた場合はLaunchAgentを登録し直してください。タイムアウトとの整合性も確認します。
