# Gearbox · PHP バージョンマネージャー

> 製品名 **Gearbox**。技術識別子 / CLI / インストーラーのファイル名は引き続き `phpvm`（例：`phpvm.bat`、`~/.phpvm`、`.phpvm.json`）。

[简体中文](README.md) · [繁體中文](README.zh-TW.md) · [English](README.en.md) · **日本語** · [한국어](README.ko.md)

クロスプラットフォーム（Windows / macOS / Linux）のデスクトップツール。ローカルの PHP 開発環境を
**複数バージョンの PHP、Nginx、Redis、MySQL、SQLite、サイト、HTTPS** として 1 つの画面でまとめて管理します。
各 PHP バージョンをポート単位で正確に起動・停止するため互いに干渉しません
（旧 `start_phpXX.bat` のように `taskkill /IM php-cgi.exe` で一括終了することはありません）。

- ローカル専用、ログイン不要。純粋な Python 標準ライブラリ（tkinter）のみで、コアに**サードパーティ依存なし**（SSH 管理のみ任意で `paramiko`）
- GUI とコマンドライン（`cli.py`）が同じ `core/*` 機能を共有
- 5 つの組み込み言語（簡体中国語 / 繁体中国語 / English / 日本語 / 한국어）とダウンロード可能な言語パック（Español / Português (Brasil) / Deutsch / Français）、ライト / ダーク / オーロラ / システム連動テーマ
- 環境ルート：Windows は `C:\wnrp`、その他は `~/wnrp`（`WNRP_ROOT` で上書き可能）

> 本ドキュメントは**実装済み**の機能のみを記載します。開発ロードマップは [ROADMAP.md](ROADMAP.md)、
> アーキテクチャとフローは [docs/](docs/README.md)、AI / スクリプト向けの CLI 契約は [AGENTS.md](AGENTS.md) を参照してください。

## 主な機能

**診断と可視化**

- **ワンクリック診断 / 502 診断**：サイトごとに Nginx の稼働、include、hosts、ポート対応、PHP の稼働、プロジェクトルート、証明書、エラーログを確認し、読める結論を出力
- **概要ダッシュボード**：ヘルスバナー + サービス状態カード（対応ページへ遷移可能）+ サイトアラート + 最近のクラッシュ / 実行ログを 1 画面に集約。ワンクリックですべて起動・停止可能。`Cmd/Ctrl+R` で現在のページを更新、`Cmd/Ctrl+1/2/3` で概要 / PHP / サイトへ移動
- **ログページ**：Nginx / PHP / サイトのログを統合表示（增量追従、色付け、フィルタ）。phpvm 自身の「実行ログ」も閲覧・エクスポート可能
- **ステータスバーのシステムメモリスロット**：画面下部に**マシン全体**のメモリ使用率と「使用中 / 合計」を常時表示（8 秒ごとに更新。Windows / Linux / macOS 対応、取得できない場合は「メモリ —」）。概要ページの「サービス状態」は phpvm が管理するプロセスのみを対象とする点が異なります

**サイト**

- **サイトマッピングマトリクス**：ドメイン / 設定ファイル / ポート / PHP バージョン / プロジェクトルート / hosts 状態を一覧表示し、異常項目をハイライトして理由を説明
- **新規サイトウィザード**：15 テンプレート（Laravel / WordPress / ThinkPHP / Symfony / CodeIgniter / Yii / Drupal / Hyperf / Slim / 汎用 PHP / 静的 / SPA / Typecho / Z-BlogPHP / emlog）。include の自動補完、`nginx -t`、hosts 書き込み、グレースフルリロードまで実行し、失敗時はワンクリックでロールバック
- **ワンクリック HTTPS**：新規サイトと**既存**サイトの両方で有効化 / 無効化（mkcert 優先、openssl の自己署名にフォールバック。変更前にバックアップし、検証失敗時はロールバック）
- **ディスククォータの検出（P2a、読み取り専用）**：`site quota-disk-probe --docroot /www/app.test` は docroot のファイルシステムが project quota に対応しているか（XFS/ext4 + `prjquota` マウントオプション + ツールの有無）を読み取り専用で報告し、`site quota-disk-status` は使用量レポートを読み取り専用で表示。**fstab の書き込み、chattr、setquota は行いません**。非対応の場合は理由を明示し、マウント変更は運用者が行います（ADR 32）。P2b の実際の設定は未実装
- **cgroup ハードリミット（任意、デフォルト無効）**：サイト専用 unit に CPU / メモリ上限を設定（`--cpu-quota 50% --memory-max 512M`）。**unit の同梱や phpvm を root で実行することはありません**：サイトの unit は運用者が用意して `settings.quota_units` に記述し、phpvm は `sudo -n` で極めて狭い helper `tools/phpvm_quota_helper.py` を呼び出します（ホワイトリストの unit と 2 つのプロパティのみ許可）。`settings.quota_backend=hard` の明示設定と helper / sudoers の準備が必要です。`site quota-hard-status` で読み取り専用の確認が可能（ADR 31）
- **Linux サーバーの systemd 対応**：systemd があり、ディストリビューションの nginx / php-fpm / redis / mysql ユニットが存在する場合、サービスの起動停止と状態取得は自動的に `systemctl` を使用（CLI / GUI / 一括オーケストレーションすべて統一）。ユニット名は `settings.service_units` で上書きでき（例：MariaDB）、`settings.service_backend` で `native` / `systemd` を強制可能。ディストリビューションの `redis-server` は Redis インスタンス一覧に表示されます。**unit の同梱も sudo も行いません**——権限がない書き込み操作は事実どおりにエラーを返し、root / polkit を案内します。非 root でディストリビューションの `nginx -t` を実行した場合、構文は通っても pid / ログ / 特権ポートの権限不足は設定エラーとみなしません（ADR 30 / 53）。`services systemd-status` で現在のバックエンドと各ユニットの状態を読み取り専用で確認できます
- **Linux ディストリビューションのサイト配置 + システム PHP-FPM**：システムパッケージの nginx は Debian の `sites-available`/`sites-enabled` または RHEL の `conf.d` を自動認識（`settings.nginx_site_layout` で強制可能）。サイト作成時は対応するディレクトリに書き込み、Debian では symlink で有効化します。**ディストリビューションの nginx.conf は変更しません**。現在のユーザーがサイトディレクトリに書き込めない場合、サイト作成時に「誰が」「どのパスに」「そのディレクトリへの書き込み権限が必要」であるかを先に説明します。`site create --dry-run` は書き込む予定の設定を示し、同じ説明を警告に含めます。システムの `php-fpm` はバージョン一覧に表示され、サイト作成 / PHP 切替は `unix:` socket を使用します。`php check` は CLI で FPM の php.ini を読み込み、拡張一覧は Debian の `conf.d` を読み取ります。systemd がない場合は php-fpm プロセスで稼働を判定します。非 root でディストリビューションの Nginx 起動や Redis 設定の読み取りに失敗した場合、現在のユーザーとパスを説明します（ADR 43 / 53 / 54）。**宝塔のクローンではありません**：FTP / ファイアウォール / cron / ワンクリック環境構築は行いません
- **サイトごとの FPM pool + 管理証明書の更新**：`settings.fpm_pool_backend=file` にすると、サイト専用の `pool.d` 設定と unix socket を書き込めます（systemd unit は作成しません）。`certs renew` は phpvm 管理ディレクトリ内のローカル証明書のみを更新します（ADR 44）
- **サイトリソースクォータ（ソフトリミット）**：帯域上限、リクエストレート、同時接続数、アップロードサイズ、PHP メモリ、実行タイムアウトを設定可能。サイト作成時に `--rate-limit 1m --req-limit 10r/s …` を直接指定でき、既存サイトは `site quota-set` / `quota-get` / `quota-clear` / `quota-list` で操作。既存の記述を保ったまま vhost にインライン注入し、`limit_req_zone` / `limit_conn_zone` はメイン設定へ書き込みます。**変更前にバックアップ → `nginx -t` → 失敗時ロールバック**。クォータは `config.json → settings.site_quotas` に保存され、バックアップと共に移行されます（ADR 29）。これは HTTP 側のソフトリミットであり、**CPU / メモリ / ディスクのハード分離ではありません**（ハード分離は上記の cgroup を参照）
- **検索と右クリック操作**：リアルタイム絞り込み。右クリックで PHP 切替、サイトの有効化 / 無効化、ターミナルで開く、ドメイン / URL のコピー、サイト診断、hosts の整理、プロジェクト設定の適用
- **プロジェクト設定 `.phpvm.json`**：プロジェクトルートで PHP バージョン / ドメイン / サービスを宣言し、`project apply` で一括整合（fastcgi_pass 切替、hosts 書き込み、サービス起動）

**サービス**

- **PHP**：複数バージョンの自動検出（Homebrew 含む）、ポート単位の起動 / 停止 / 再起動、ポート編集とワンクリック vhost 同期、ini のフォーム編集と推奨設定、拡張機能の管理とオンラインインストール、新バージョンのオンラインダウンロード（ダウンロード前に公式更新履歴を確認可能：導入済みバージョン → 最新版の累積変更と、CVE / GHSA セキュリティ修正件数の集計。CLI `php changelog`、読み取り専用のネットワークアクセス）、バージョン自己診断、Composer 検出、ターミナル `php` の切替、**Xdebug のワンクリック切替**、**バージョン別のログイン時自動起動**（一覧の「ログイン時自動起動」列をクリック。設定画面の「PHP ページの選択に従う」ポリシーと連携）、**macOS / Linux でのマルチ worker 並列処理**（`settings.php_workers`、デフォルト 4 つの php-cgi worker が同じポートを共有。Windows 版 php-cgi は fork 非対応のため単一プロセスのまま）
- **Nginx**：起動 / 停止 / グレースフルリロード / 設定チェック / 推奨設定
- **Redis**：複数インスタンスの検出と起動停止、コマンド実行（危険なコマンドは再確認）、DB キースペースのグラフ
- **MySQL**：インスタンスの検出と起動停止（Windows はサービス優先。環境ルートの `mysql*` 以外にサービス / PATH / 一般的なインストール先も自動探索し、`settings.mysql_dirs` で明示指定可能）、設定とエラーログ
- **SQLite**：テーブル構造の読み取り専用閲覧とクエリ実行
- **データベース接続 / 閲覧と読み書き**：MySQL / SQLite 接続を一元管理（認証情報は `db_connections.json`、0600）。データベース / テーブル / カラムの閲覧、カラムフィルタ付きページネーション、制御された読み取り専用 SQL、監査ログ閲覧（ADR 28）。**デフォルトは読み取り専用**で、「接続を編集」から任意の接続を読み書きモードに切替可能（一覧に ⚠ と「読み書き」表示、SQL エディタ上部にバッジ）。読み書きモードでは選択行の編集 / 削除と単一の INSERT / UPDATE / DELETE を実行可能。書き込みごとに先に監査ログを記録し、WHERE のないテーブル全体の操作には追加確認が必要。DDL は非対応（ADR 47）。CLI `db` グループ（`write sql`、`row update/delete`）+「データベース」パネル（モジュールとして無効化可能）

**データと運用**

- **環境バックアップと移行**：config.json / vhost / nginx.conf / php.ini を zip にワンクリックエクスポートし、ワンクリック復元（変更前にバックアップ、`nginx -t` 失敗時は全体をロールバック。データベースのデータは含まない）
- **Adminer データベース GUI**：単一ファイルをダウンロードして `adminer.test` としてホスト（ゼロドライバ依存、ローカル開発専用）
- **メールキャプチャ**：PHP の `mail()` メールを `.eml` として保存し「メール」ページで閲覧 —— Unix は `sendmail_path` シムスクリプト（外部依存なし）、Windows は内蔵 SMTP sink（`127.0.0.1:1025`、phpvm と共に動作。「メール」ページを参照）
- **クラッシュ検出と自動復旧**：php-cgi のクラッシュを検出して警告し、任意の独立ウォッチドッグで自動再起動（デバウンス + 回数制限）。監視リストは再起動をまたいでログイン時自動起動の範囲にトリムされ、前回起動していた他のバージョンが「復活」することはありません。手動または一括停止で監視も解除され、停止後にウォッチドッグが引き戻すことはありません
- **自動アップデート**（インストーラー版）、**ログイン時自動起動**、**システムトレイ**（Windows）

**プラグイン**

- **内蔵プラグインフレームワーク**：プラグインはバージョンと共に配布され、「設定 → 機能モジュール」で一括有効化 / 無効化。無効化するとナビゲーション項目を作成せず、コードも読み込まず、バックグラウンド記録プロセスも起動しません。**新規インストールでは内蔵プラグインはすべてデフォルト無効**で、設定ページから有効にできます。既存の `config.json` に `disabled_modules` があるアップグレードユーザーは元のスイッチを維持し、デフォルト値で上書きされません
- **キーボード・マウス統計**（Windows / macOS）：独立したバックグラウンドプロセスがキー押下回数と時刻を記録し、今日 / 今週 / 今月 / 今年 / 全期間で集計 —— 大きな数値カード（総キー数と 1 日平均、タイピング速度とピーク / 平均）、キー別 Top 10 横棒、24 時間アクティビティ棒グラフ。一時停止 / 再開、レポート表示、CSV エクスポート、記録のクリア、ログイン時の自動実行に対応。**どのキーが押されたかのみを記録し、入力内容、ウィンドウタイトル、クリップボードは記録しません**。phpvm のメインウィンドウを閉じても記録を継続します。macOS は初回に「システム設定 → プライバシーとセキュリティ → 入力監視」での許可が必要（パネルで案内）で、許可後にバックグラウンド記録を再起動してください
- **プロジェクトランチャー**：ローカルプロジェクトを自動で集約（`<WNRP_ROOT>/www/*` とサイト root を重複排除。`.phpvm.json` の PHP バージョン / ドメインなどメタ情報を読み取り）、サイトマッピング（vhost）の `server_name` からアクセス URL を生成。プロジェクトを選択して「ブラウザで開く」、行のダブルクリック、または右クリックで具体的なドメイン選択 / URL コピーが可能。`composer.json` / `artisan` / `package.json` などの目印ファイルからよく使うコマンドも提案し、ワンクリックでプロジェクト用の PHP PATH を前置したターミナルを開きます。コマンドは内蔵ホワイトリストまたは利用者が追加した設定項目のみに由来し、**自動実行されず、プロジェクト内の設定をコマンドとして実行することも絶対にありません**。URL も `.phpvm.json` のドメインを信用しません。カスタムコマンドの追加 / 削除に対応（単一プロジェクトに限定可能）。サイト未作成のプロジェクトはディレクトリ / ターミナルのみ開け、ブラウザボタンは無効になります
- **アクセスログ集計**：nginx の `access.log`（`.log.N` ローテートファイル含む）を読み取り専用で解析し、ステータスコード分布、Top パス / IP / UA、時間別リクエスト数、直近の 4xx/5xx 明細を集計。「エラーのみ表示」で素早く切り分け可能。ログは候補ファイル名からのみ選択でき、プロジェクト内のファイルは一切読みません。結果は保存もアップロードもされません（ADR 17）
- **侵入検知**：サイトディレクトリ内の不審なスクリプトをスキャンし、アクセスログから攻撃パターンを検査。ファイルの隔離と送信元 IP のブロックには確認が必要で、nginx の検証に失敗した場合はロールバックされます（ADR 49）
- **低速回線シミュレーション**：サイトモードはローカルポートで nginx へ転送し、低帯域・遅延・パケット損失を近似（システムネットワークは変更しない）。システムモードは確認後にマシン全体の外向き通信を制限し、タイマー終了で自動復元。CLI は `netsim`（ADR 48）
- **サイト巡回チェック**：nginx vhost の `server_name` から対象ドメインを生成し、`GET /` を 1 回だけ送って状態コード、応答時間、ページサイズ、証明書の残日数を算出（ローカル自己署名サイトは検証を缓めて再試行し「自己署名」と表示）。自動更新は 60 秒にスロットリング。対象は vhost のみから取得し、リダイレクト追従・Cookie 送信・システムプロキシ使用は行わず、結果も保存しません（ADR 20）
- **ポート使用状況**：ローカル TCP リスンポート、プロセス名、PID を読み取り専用で一覧表示し、プロセスは終了しません。CLI は `ports list`（ADR 25）
- **PHP エラーログ**：各バージョンの `error_log` とサイトログの末尾を読み取り専用で集計し、ログを削除しません。CLI は `errors report`（ADR 26）
- **証明書の有効期限**：vhost の `ssl_certificate` を読み取り専用で解析し、残日数を表示。ネットワーク接続も更新も行いません。CLI は `certs list`（ADR 27）
- **フロントエンド開発状態**：サイトごとに Vite のホットリロード、ビルド済み成果物、`public/hot` の残留、フロントエンド成果物の欠落を確認し、プロジェクトが Livewire に依存しているかも表示。`hot`、ビルドマニフェスト、ローカルループバックポートのみを読み取り、npm / Vite は起動しません。CLI は `front report`（ADR 55）
- **PWA レディネス**：ドキュメントルート内の既存 manifest と Service Worker を確認し、vhost ドメインへ GET してセキュアコンテキストとキャッシュヘッダーを確認。リダイレクト追従なし、システムプロキシ不使用、nginx 変更なし。CLI は `pwa report`（ADR 55）
- **Laravel ワーカー**：`queue:work` / `schedule:work` / `horizon` プロセスを読み取り専用で一覧表示し、作業ディレクトリから `artisan` を持つサイトに紐付け。プロセスの起動停止も `.env` の読み取りもしません。CLI は `workers list`（ADR 55）
- **SPA API ペアリング**：PHP を持たない静的フロントエンドを見つけ、同じプロジェクトの Laravel とペアになっているか、vhost が `/api` をリバースプロキシしているかを報告。報告のみで設定は変更しません。CLI は `spa report`（ADR 55）
- **Git ワークスペース**：ローカルプロジェクトの Git 状態を 1 画面に集約 —— 現在のブランチ、未コミットファイル数（ステージ済み / 変更 / 未追跡 / コンフリクト）、上流との先行 / 遅延、最終コミット時刻と件名。ダブルクリックでそのディレクトリのターミナルを開きます。リポジトリは「プロジェクトランチャー」のスキャン対象ディレクトリと環境ルート配下のリポジトリで、**`git status` / `git log` の 2 つの読み取り専用コマンドのみ実行**：fetch、pull、commit、index の書き込みは行いません。自動更新は 60 秒にスロットリング（ADR 22）
- **SSH 管理**：ホスト一覧（名前 / アドレス / ポート / ユーザー / パスワードまたは秘密鍵 + パスフレーズ / タグ / 備考）とコマンドスニペットライブラリ（複数ホストに関連付けまたは共通化、ホストやタグで絞り込み・コピー可能）。「接続テスト」は実際にハンドシェイクし、所要時間、サーバー識別子、フィンガープリントを表示 —— **初回はフィンガープリントを手動確認**した後にのみ信頼として記録し、黙って信頼することはしません。「ターミナルを開く」はシステムターミナルでセッションを開き、パスワードはターミナルウィンドウ内で入力します。選択したスニペットはリモートで実行でき、stdout / stderr と終了コードを表示（デフォルト 30 秒タイムアウト、各ストリーム 256 KB 上限で切り捨てを明示）。認証情報は `ssh_hosts.json` に別途保存（POSIX 0600、`config.json` にもバックアップエクスポートにも含まれない）、スニペットは設定に保存されバックアップと共に移行します。スニペットは**自動実行されません**。**保存は接続可否に依存しません**：ホスト情報を入力して「OK」を押すだけで保存され、その時点で接続できなくても、パスワードや秘密鍵がまだなくても構いません —— そのようなホストは詳細で「認証情報未設定」と表示され、実際に認証情報が揃ったときに編集して補います。秘密鍵認証でファイル未選択の場合、`~/.ssh` から `id_ed25519` → `id_ecdsa` → `id_rsa` → `id_dsa` の順で既存の鍵を選んでフォームに填入します（あくまで初期値で、パスは表示・変更可能、ssh-agent は有効にしません）。スニペットライブラリには定番の運用コマンド 20 件（負荷 / メモリ / ディスク / ポート / Nginx / PHP-FPM / Redis / MySQL / Docker など、すべて読み取り専用の調査でホストに紐付かない）が初回表示時に書き込まれ、変更・削除可能で、削除しても自動で復活しません（ADR 23 / 24）。ホストをクリックすると詳細エリアで必要時に 1 回だけ読み取り専用のシステム概要（稼働時間 / 負荷 / メモリ / スワップ / 各パーティションのディスク / ネットワーク累計送受信）を取得でき、エージェントのインストールも履歴保存も行いません。最新を見たい場合は「状態を更新」を押します（ADR 23 / 24 ⑦）。SSH パネルの Notebook には「リモートファイル」ページがあり（ホスト選択 → 更新・閲覧 / プレビュー / ダウンロード・アップロード / ディレクトリ作成 / 空ディレクトリやファイルの削除、上書きと削除は確認が必要）。CLI にも対称的に `ssh file ls|stat|cat|get|put|mkdir|rm` を用意（ADR 45）

## 起動方法

**インストーラー（推奨）**

- macOS：`phpvm-<バージョン>-macos.dmg` をダウンロードし、`phpvm.app` を「アプリケーション」へドラッグ（初回起動で開発元不明の警告が出たら右クリック →「開く」）。同一パッケージが Apple Silicon と Intel の両方に対応
- Windows：`phpvm-<バージョン>-windows-setup.exe` をダウンロードしてダブルクリックでインストール
- インストーラー版は起動後に静かに新バージョンを確認し、「About」ページからワンクリックでアップグレード可能

**ソースコード / ポータブル版**

```bash
python3 main.py                # macOS / Linux（phpvm.command のダブルクリックも可）
phpvm.bat                      # Windows（pythonw でバックグラウンド実行、コンソールウィンドウなし）
python3 main.py --start-all    # ログイン時自動起動スクリプト向けに全サービスをヘッドレス起動
```

Python 3.10+ と tkinter が必要です（macOS は `brew install python-tk@3.13`）。**コアにサードパーティパッケージは不要**。
唯一の任意依存は SSH 管理用の `paramiko`：ソースから実行する場合は `pip install -r requirements.txt`、インストーラーには `vendor/` が同梱（macOS はさらに `vendor-arm64` と `vendor-x86_64`）。
未インストールの場合、「SSH 管理」タブと `ssh` コマンドグループのみインストール案内を表示し、他の機能には影響しません。

## コマンドライン入口（`cli.py`）

GUI のほかに、AI ツール / 運用スクリプト向けの**ヘッドレスで完全非対話**なコマンドライン入口を提供（tkinter を import しないため SSH / CI でも実行可能）：

```bash
python3 cli.py env --json       # 環境と全サービスのスナップショット
python3 cli.py schema --json    # 全コマンド / 引数 / デフォルト値の自己記述契約
```

- 任意のコマンドに `--json` を付けると、stdout には `{"ok", "command", "data", "warnings"}` の 1 ドキュメントのみ出力（フィールド名は英語の安定契約）
- 終了コード：`0` 成功 / `1` 業務エラー（`data.error` を参照）/ `2` 引数使用法エラー
- 安全なデフォルト：書き込み操作は `--dry-run` 対応、削除は `--yes` 必須、Redis の危険コマンドは `--force` 必須、変更前に `.bak` を自動作成
- PHP / Nginx / サイト / hosts / Redis / MySQL / SQLite / データベース接続（`db`）/ サービスオーケストレーション / 診断 / ログ / バックアップ / プロジェクト設定 / Adminer / プラグイン（`plugin`）/ キーボード・マウス統計（`keymouse`）/ プロジェクトランチャー（`launcher`）/ アクセスログ集計（`insights`）/ サイト巡回（`health`）/ Git ワークスペース（`repos`）/ ポート使用状況（`ports`）/ PHP エラーログ（`errors`）/ 証明書（`certs`）/ 低速回線シミュレーション（`netsim`）/ 侵入検知（`guard`）/ フロントエンド状態（`front`）/ PWA レディネス（`pwa`）/ Laravel ワーカー（`workers`）/ SPA ペアリング（`spa`）/ SSH 管理（`ssh`）/ 言語パック（`langpack`）などのグループを網羅

SSH 管理のよく使うコマンド（パスワードは stdin からのみ読み込み、コマンドラインには絶対に入れません）：

```bash
python3 cli.py ssh host add --name demo --host 10.0.0.8 --user deploy \
    --auth key --key-path ~/.ssh/id_ed25519 --tags prod --dry-run --json
python3 cli.py ssh host test demo --json              # 初回はフィンガープリント検証で拒否される
python3 cli.py ssh host test demo --trust-host --json # フィンガープリントを確認してから信頼
python3 cli.py ssh host connect demo --dry-run --json # 実行される ssh コマンドラインのみ表示
python3 cli.py ssh snippet add --name "ディスク使用量" --command-text "df -h" --host demo
python3 cli.py ssh snippet run snip-xxxx --host demo --dry-run --json
python3 cli.py ssh snippet run snip-xxxx --host demo --yes --json
python3 cli.py ssh file ls --host demo /var/www --json
python3 cli.py ssh file cat --host demo /etc/hosts --json
python3 cli.py ssh file get --host demo /etc/hosts ./hosts.copy --dry-run --json
python3 cli.py ssh file rm --host demo /tmp/old --yes --dry-run --json
```

完全なコマンドリファレンスは [docs/CLI.md](docs/CLI.md)（`cli.py` から自動生成され、ずれません）。

### AI クライアント（MCP）

```bash
python3 cli.py mcp serve      # stdio + JSON-RPC 2.0
```

読み取り専用機能（環境スナップショット / サイト一覧と詳細 / 502 診断 / サイト巡回 / アクセスログ集計 / 設定読み取り）を MCP 対応クライアント（Claude Desktop、Cursor など）に公開します。作成、削除、起動停止、設定書き込みは **MCP には公開されず**、引き続き人が明示的に CLI を実行します。

## ポート対応（デフォルト）

| バージョンディレクトリ | デフォルトポート | 備考 |
|---|---|---|
| php | 9001 | `fund.conf` / `type_test.conf` と互換 |
| php56 | 9056 | |
| php72 | 9072 | |
| php73 | 9073 | |
| php74 | 9074 | |
| php8 | 9080 | |
| php81 | 9081 | |
| php82 | 9000 | メインバージョン、vhost のデフォルト参照先 |
| php85 | 9085 | |
| php83 / php84 | — | オンラインインストールした新バージョンは `9000 + バージョン番号` で導出し `config.json` に書き込み |

vhost の `fastcgi_pass 127.0.0.1:<ポート>` がサイトを処理する PHP バージョンを決めます。ポートを変更したら「ワンクリック同期」で vhost を置換しグレースフルリロードすれば反映されます。

## 設定とデータディレクトリ

- **config.json** はポート対応と設定（自動復旧スイッチ、言語、テーマ、自動起動範囲と各バージョンの選択リストなど）を保存します。プログラムディレクトリが書き込み可能ならそこに置き、読み取り専用のインストール先（`.app` / `Program Files`）では自動的に `~/.phpvm` に切り替わるため、プログラムファイルを更新しても**設定は失われません**。`PHPVM_HOME` でデータディレクトリを強制指定可能
- 設定が破損したり JSON 解析に失敗した場合は内蔵デフォルトに戻して上書き保存
- **プラグイン設定とデータ**：プラグイン設定は `settings.plugin_settings.<プラグイン key>` に統一保存 —— キーボード・マウス統計の保持日数は `retention_days`、プロジェクトランチャーのカスタムコマンドは `project_launcher.custom_commands`。キーボード・マウス統計のデータは `<データディレクトリ>/plugins/keymouse/` —— `stats.db`（SQLite / WAL 集計テーブル）と `daemon.lock` / `daemon.heartbeat` / `daemon.stop` / `paused` / `daemon.log`。いずれも実行時ファイルで、リポジトリにもアップロードにも含まれません
- CLI からも読み書き可能：`cli.py config get settings.theme` / `cli.py config set settings.theme dark`
- **言語パック**：5 つの組み込み言語はインストーラーに同梱されます。es / pt_BR / de / fr はダウンロード可能な言語パックとして提供され、設定ページの「言語パックをダウンロード…」または `cli.py langpack install <code>` でインストールできます（SHA-256 検証後に `<データディレクトリ>/langpacks/installed/` へ保存）。切り替え後は Gearbox の再起動で有効になります

## ドキュメント

| ドキュメント | 内容 |
|---|---|
| [AGENTS.md](AGENTS.md) | AI / 自動化スクリプト向け CLI 契約（唯一の入口 `cli.py`） |
| [docs/CLI.md](docs/CLI.md) | 完全なコマンドリファレンス（自動生成） |
| [docs/MODULES.md](docs/MODULES.md) | 機能 → UI 入口 → core の実装場所の対応表 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | レイヤー、並行モデル、データ配置、書き込み操作の鉄則 |
| [docs/FLOWS.md](docs/FLOWS.md) | 起動 / サイト作成 / ポート同期 / 自動起動 / 自動復旧 / アップデートの流れ |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 重要な設計判断の記録 |
| [docs/GOVERNANCE.md](docs/GOVERNANCE.md) | アーキテクチャガバナンス台帳：ベースライン調査、バッチ進捗、完了項目と残課題 |
| [ROADMAP.md](ROADMAP.md) | 機能ギャップの調査と開発ロードマップ |

## FAQ

- **ポート変更後にサイトが 502 / 404 になる**：ポート保存後に「ワンクリック同期」ダイアログで置換と Nginx のリロードを実行するか、「サイトマッピング」ページでハイライトされた異常項目を確認
- **php-cgi が繰り返しクラッシュする（サイト 502）**：ステータスバーに警告が表示され、開くと障害モジュール / 例外コード / オフセットを確認可能。`0xc0000005` は opcache JIT でよく起き、「PHP バージョン管理 → 設定を編集」で `opcache.jit` を無効化可能
- **FastCGI が使う ini はどれか**：常にバージョンディレクトリ内の `php.ini`、**CLI と FastCGI は同じ設定を共有**
- **ポートが使用中で起動に失敗する**：UI が占有プロセス（名前 + PID）を表示するので、停止するかポートを変更して vhost を同期

## macOS / Linux サポート

- 環境ルートはデフォルト `~/wnrp`。PHP は Homebrew keg をスキャン（Apple Silicon は `/opt/homebrew`、Intel は `/usr/local`）、Nginx / Redis は brew インストールを認識、ターミナルの `php` 切替は `~/.zshrc` と `~/.bash_profile` の管理ブロックを更新
- hosts の書き込みは `osascript` でシステム認可を要求、クラッシュ検出は `~/Library/Logs/DiagnosticReports` 配下の `php-cgi-*.ips` を解析
- インストーラー：`python3 packaging/build.py macos` で `.dmg` を生成し、同一パッケージに 2 種類の Mac CPU 向け SSH 依存を同梱。ユーザーデータは `~/.phpvm` に置かれ、アップグレードでも設定を保持
- 未対応：macOS のメニューバートレイ、Mac での PHP / 拡張のオンラインインストールは brew / pecl の案内に置き換え

## ライセンス

本プロジェクトは [MIT ライセンス](LICENSE) で公開されています：自由に使用、改変、再配布でき、クローズドソースの商用利用も可能です。唯一の条件は著作権とライセンス表示を保持することです。選定の背景は [ADR 50](docs/DECISIONS.md) を参照。
