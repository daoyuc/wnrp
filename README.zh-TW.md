# Gearbox · PHP 版本管理器

> 產品名 **Gearbox**；技術識別 / CLI / 安裝包檔名仍為 `phpvm`（如 `phpvm.bat`、`~/.phpvm`、`.phpvm.json`）。

[简体中文](README.md) · **繁體中文** · [English](README.en.md) · [日本語](README.ja.md) · [한국어](README.ko.md)

跨平台（Windows / macOS / Linux）桌面工具，把本機 PHP 開發環境集中到一個介面管理：
**多版本 PHP、Nginx、Redis、MySQL、SQLite、站點與 HTTPS**。依連接埠精確啟停各 PHP 版本，
互不干擾（不再像舊 `start_phpXX.bat` 那樣 `taskkill /IM php-cgi.exe` 一刀切）。

- 僅本機使用，無需登入；純 Python 標準庫（tkinter），核心**無第三方依賴**（僅 SSH 管理可選 `paramiko`）
- GUI 與命令列（`cli.py`）共用同一套 `core/*` 能力
- 內建 5 種語言（簡中 / 繁中 / English / 日本語 / 한국어）+ 可下載語言包（Español / Português (Brasil) / Deutsch / Français），淺色 / 深色 / 暗紫 / 跟隨系統
- 環境根目錄：Windows `C:\wnrp`，其它平台 `~/wnrp`（可用 `WNRP_ROOT` 覆寫）

> 本文只描述**已實作**的功能。開發路線見 [ROADMAP.md](ROADMAP.md)，架構與流程見 [docs/](docs/README.md)，
> 給 AI / 腳本的命令契約見 [AGENTS.md](AGENTS.md)。

## 主要功能

**體檢與可觀測性**

- **一鍵體檢 / 502 診斷**：逐站檢查 Nginx 執行、include、hosts、連接埠對應、PHP 執行、專案根、憑證、錯誤日誌，輸出可讀結論
- **首頁總覽儀表板**：健康橫幅 + 服務狀態卡（可點進對應頁）+ 站點告警 + 最近崩潰 / 執行日誌，一螢幕看懂「現在環境健康嗎」，支援一鍵全部啟停；`Cmd/Ctrl+R` 重新整理目前頁，`Cmd/Ctrl+1/2/3` 跳轉總覽 / PHP / 站點
- **日誌頁**：Nginx / PHP / 站點日誌統一檢視（增量跟隨、著色、過濾）；另有 phpvm 自身的「執行日誌」可查可匯出
- **狀態列系統記憶體槽位**：底部狀態列常駐顯示**整機**記憶體佔用率與「已用 / 總量」（每 8 秒重新整理；Windows / Linux / macOS 均可用，取不到時顯示「記憶體 —」）。與總覽頁的「服務狀態」不同，後者只統計 phpvm 管理的程序

**站點**

- **站台對應矩陣**：網域 / 設定檔 / 連接埠 / PHP 版本 / 專案根 / hosts 狀態一覽，異常條目高亮並說明原因
- **新建站點精靈**：15 套範本（Laravel / WordPress / ThinkPHP / Symfony / CodeIgniter / Yii / Drupal / Hyperf / Slim / 通用 PHP / 靜態 / SPA / Typecho / Z-BlogPHP / emlog），自動補 include、`nginx -t`、寫 hosts、平滑重載，失敗可一鍵回滾
- **一鍵 HTTPS**：新建與**既有**站點都能啟用 / 停用（mkcert 優先、openssl 自簽保底；改前備份，校驗失敗回滾）
- **磁碟配額探測（P2a，唯讀）**：`site quota-disk-probe --docroot /www/app.test` 唯讀報告 docroot 的檔案系統是否支援 project quota（XFS/ext4 + `prjquota` 掛載選項 + 工具是否齊備），`site quota-disk-status` 唯讀檢視用量報表。**不寫 fstab、不 chattr、不 setquota**；不支援時明確寫出原因，需維運自行改掛載（ADR 32）。P2b 實際設定尚未做
- **cgroup 硬限制（可選，預設關閉）**：給站點專屬 unit 設 CPU / 記憶體上限（`--cpu-quota 50% --memory-max 512M`）。**不打包 unit、不讓 phpvm 以 root 跑**：站點 unit 由維運配好並寫在 `settings.quota_units`，phpvm 透過 `sudo -n` 調極窄 helper `tools/phpvm_quota_helper.py`（只接受白名單 unit + 兩項屬性）。需顯式 `settings.quota_backend=hard` 且裝好 helper / sudoers；`site quota-hard-status` 唯讀檢視（ADR 31）
- **Linux 伺服器 systemd 適配**：偵測到 systemd 且發行版已裝 nginx / php-fpm / redis / mysql 單元時，服務啟停與狀態查詢自動走 `systemctl`（CLI / GUI / 一鍵編排全部一致）；單元名稱可用 `settings.service_units` 覆寫（如 MariaDB），`settings.service_backend` 可強制 `native` / `systemd`。發行版 `redis-server` 會進入 Redis 實例清單。**不打包 unit、不 sudo**——寫操作沒權限就如實報錯並提示 root/polkit；非 root 跑發行版 `nginx -t` 時，語法已通過但 pid / 日誌 / 特權連接埠權限不足，不視為設定錯誤（ADR 30 / 53）；`services systemd-status` 唯讀檢視目前後端與各單元狀態
- **Linux 發行版站點佈局 + 系統 PHP-FPM**：系統套件 nginx 自動認 Debian `sites-available`/`sites-enabled` 或 RHEL `conf.d`（可用 `settings.nginx_site_layout` 強制）；建站寫入對應目錄，Debian 用 symlink 啟用；**不改發行版 nginx.conf**。目前使用者寫不進站點目錄時，建站會先說明是誰、哪條路徑、需要該目錄寫入權限；`site create --dry-run` 仍給出將寫入的設定，並把同一說明放進警告。系統 `php-fpm` 會出現在版本清單，建站 / 切 PHP 走 `unix:` socket。`php check` 用 CLI 載入 FPM 的 php.ini；擴充清單讀取 Debian `conf.d`；沒有 systemd 時按 php-fpm 程序判斷是否在跑。非 root 啟動發行版 Nginx / 讀取 Redis 設定失敗時會說明目前使用者與路徑（ADR 43 / 53 / 54）。**不是寶塔克隆**：不做 FTP / 防火牆 / cron / 一鍵裝棧
- **每站點 FPM pool + 託管憑證續簽**：`settings.fpm_pool_backend=file` 後可為站點寫獨立 `pool.d` 設定與 unix socket（不建立 systemd unit）；`certs renew` 只續簽 phpvm 託管目錄裡的本地憑證（ADR 44）
- **站點資源配額（軟限制）**：給站點設定頻寬上限、請求速率、並行連線數、上傳大小、PHP 記憶體與執行逾時；建站時可直接帶 `--rate-limit 1m --req-limit 10r/s …`，既有站點用 `site quota-set` / `quota-get` / `quota-clear` / `quota-list`。指令就地注入 vhost（保留手寫設定），`limit_req_zone` / `limit_conn_zone` 寫進主設定，**改前備份 → `nginx -t` → 失敗回滾**；配額存在 `config.json → settings.site_quotas`，隨備份遷移（ADR 29）。這是 HTTP 側軟限制，**不是 CPU/記憶體/磁碟的硬隔離**（硬隔離見下條）
- **搜尋與右鍵操作**：即時過濾；右鍵可切換 PHP、啟用 / 停用站點、在終端開啟、複製網域 / URL、體檢此站點、清 hosts、套用專案設定
- **專案級設定 `.phpvm.json`**：專案根宣告 PHP 版本 / 網域 / 服務，`project apply` 一次對齊（切 fastcgi_pass、寫 hosts、啟服務）

**服務**

- **PHP**：多版本自動發現（含 Homebrew）、依連接埠啟停 / 重啟、編輯連接埠並一鍵同步 vhost、ini 表單編輯與推薦設定、擴充管理與線上安裝、線上下載新版本（下載前可看官方更新日誌：已裝版本 → 最新版之間的累計變更，並統計 CVE / GHSA 安全修復條數；CLI `php changelog`，唯讀連網）、版本自檢、Composer 探測、切換終端 `php`、**Xdebug 一鍵除錯開關**、**依版本勾選開機自啟**（點擊清單「開機自啟」欄切換，配合設定區「依 PHP 頁勾選」策略）、**macOS / Linux 多 worker 並行**（`settings.php_workers`，預設 4 個 php-cgi worker 共用同一連接埠；Windows 版 php-cgi 不支援 fork，仍為單程序）
- **Nginx**：啟停 / 平滑重載 / 設定檢查 / 推薦設定
- **Redis**：多實例發現與啟停、命令執行（危險命令二次確認）、DB 鍵空間圖表
- **MySQL**：實例發現與啟停（Windows 服務優先；除環境根 `mysql*` 外還會自動探測服務 / PATH / 常見安裝位置，可用 `settings.mysql_dirs` 顯式指定）、設定與錯誤日誌
- **SQLite**：唯讀瀏覽表結構與執行查詢
- **資料庫連線 / 瀏覽與讀寫**：統一管理 MySQL / SQLite 連線（憑證獨立 `db_connections.json`，0600）；庫 / 表 / 欄瀏覽、欄篩選分頁、受控唯讀 SQL、稽核瀏覽（ADR 28）。**預設唯讀**，可在「編輯連線」中把某條連線切換為讀寫模式（清單帶 ⚠ 與「讀寫」標識，SQL 編輯器頂欄顯示徽標）；讀寫模式下可編輯 / 刪除所選列、執行單條 INSERT / UPDATE / DELETE；每次寫入先記錄稽核，無 WHERE 的整表操作需二次確認；不支援 DDL（ADR 47）。CLI `db` 分組（`write sql`、`row update/delete`）+ 「資料庫」面板（模組可關）

**資料與維運**

- **環境備份與遷移**：config.json / vhost / nginx.conf / php.ini 一鍵匯出為 zip、一鍵還原（改前備份，`nginx -t` 失敗整體回滾；不含資料庫資料）
- **Adminer 資料庫 GUI**：下載單檔並託管為 `adminer.test`（零驅動依賴，僅供本機開發）
- **郵件擷取**：PHP `mail()` 郵件落盤為 `.eml` 並在「郵件」頁檢視 —— Unix 用 `sendmail_path` 墊片腳本（零外部依賴），Windows 用內建 SMTP sink（`127.0.0.1:1025`，隨 phpvm 執行，見「郵件」頁）
- **崩潰偵測與自癒**：識別 php-cgi 崩潰並告警，可選獨立守護程序自動拉起（防抖 + 限次）；看護清單跨重啟按開機自啟範圍裁剪 —— 上一輪執行過的其它版本不會被「失聯復活」；手動或一鍵停止會同步解除看護，停止後不會被守護程序拉回
- **自動升級**（安裝版）、**開機自啟**、**系統匣**（Windows）

**外掛**

- **內建外掛框架**：外掛隨版本分發，在「設定 → 功能模組」統一啟用 / 停用；停用後不建導覽項、不載入其程式碼，也不再拉起背景記錄程序。**新裝預設停用全部內建外掛**，可在設定頁再打開；已有 `config.json` 且其中已有 `disabled_modules` 的升級使用者保持原開關，不會被預設值覆寫
- **鍵鼠統計**（Windows / macOS）：獨立背景程序記錄按鍵次數與時間點，按今日 / 本週 / 本月 / 本年 / 全部彙總 —— 大數字卡（按鍵總數與日均、打字速度與峰值 / 均值）、鍵位 Top 10 橫條榜、24 小時活動柱狀圖；支援暫停 / 繼續、顯示報告、匯出 CSV、清空記錄與登入後自動執行。**只記錄按了哪個鍵，不記錄輸入內容、視窗標題或剪貼簿**；關閉 phpvm 主視窗後仍繼續記錄。macOS 首次使用需在「系統設定 → 隱私權與安全性 → 輸入監控」中授權（面板會引導），授權後重啟背景記錄即可
- **專案啟動器**：自動彙總本地專案（`<WNRP_ROOT>/www/*` + 站點 root 去重，讀取 `.phpvm.json` 裡的 PHP 版本 / 網域等中繼資訊），從站台對應（vhost）的 `server_name` 生成存取位址：選中專案後點「在瀏覽器開啟」、雙擊專案列，或右鍵選擇具體網域 / 複製 URL；也可按 `composer.json` / `artisan` / `package.json` 等標誌檔推薦常用命令，一鍵在終端開啟並前置對應 PHP 版本的 PATH。命令只來自內建白名單或你自己新增的設定項，**不會自動執行，也絕不讀取專案裡的設定當命令執行**；URL 同樣不採信 `.phpvm.json` 的網域。支援新增 / 刪除自訂命令（可限定單一專案）；沒有建站點的專案只能開啟目錄 / 終端，瀏覽器按鈕會反灰
- **存取日誌聚合**：唯讀解析 nginx `access.log`（含 `.log.N` 輪轉檔），彙總狀態碼分佈、Top 路徑 / IP / UA、按小時請求量與最近 4xx/5xx 明細，支援「只看錯誤請求」快速排查。日誌只能從候選檔名裡選，不讀專案內任何檔案，結果不落庫、不上傳（ADR 17）
- **入侵檢測**：掃描站點目錄中的可疑腳本，檢查存取日誌中的攻擊特徵；隔離檔案和封禁來源位址都需要確認，nginx 校驗失敗會回滾（ADR 49）
- **弱網模擬**：站點模式在本機模擬連接埠上轉發到 nginx，施加低頻寬、延遲與封包遺失近似，不改系統網路；系統模式在確認後限制整機出口，到期自動還原。CLI 為 `netsim`（ADR 48）
- **站點巡檢**：從 nginx vhost 的 `server_name` 生成待探測網域，只發 `GET /` 做一次可用性探測，給出狀態碼、耗時、頁面大小與憑證剩餘天數（本地自簽站點降級探測並標註「自簽」）；自動重新整理按 60 秒節流。位址只來自 vhost、不跟隨重定向、不帶 Cookie、不經系統代理，結果不落庫（ADR 20）
- **連接埠佔用**：唯讀列出本機 TCP 監聽連接埠、程序名與 PID，不殺程序。CLI 為 `ports list`（ADR 25）
- **PHP 錯誤日誌**：唯讀聚合各版本 `error_log` 與站點日誌尾部，不清理日誌。CLI 為 `errors report`（ADR 26）
- **憑證到期**：唯讀解析 vhost 的 `ssl_certificate`，給出剩餘天數。不連網、不續期。CLI 為 `certs list`（ADR 27）
- **前端開發態**：按站點檢查目前是 Vite 熱更新、已建置產物，還是 `public/hot` 殘留 / 缺少前端產物；順帶標出專案是否依賴 Livewire。唯讀 `hot`、建置清單和本機回環連接埠，不啟動 npm / Vite。CLI 為 `front report`（ADR 55）
- **PWA 就緒**：只檢查文件根裡已有的 manifest 與 Service Worker，並對 vhost 網域發 GET，看安全上下文和快取標頭。不跟隨重定向、不走系統代理、不改 nginx。CLI 為 `pwa report`（ADR 55）
- **Laravel 佇列**：唯讀列出 `queue:work` / `schedule:work` / `horizon` 程序，並按工作目錄掛到帶 `artisan` 的站點。不啟動、不停止程序，不讀 `.env`。CLI 為 `workers list`（ADR 55）
- **SPA 介面配對**：找出無 PHP 的靜態前端，看它是否和同專案 Laravel 配對，以及 vhost 有沒有把 `/api` 反向代理出去。只報告，不改設定。CLI 為 `spa report`（ADR 55）
- **Git 工作區**：把本地專案的 Git 狀態彙總到一螢幕 —— 目前分支、未提交檔案數（暫存 / 修改 / 未追蹤 / 衝突）、與上游的領先 / 落後、最後提交時間與標題，雙擊直接在該目錄開啟終端。倉庫來源是「專案啟動器」的掃描目錄加上環境根下的倉庫，**只跑 `git status` / `git log` 兩條唯讀命令**：不 fetch、不 pull、不提交，也不寫 index；自動重新整理按 60 秒節流（ADR 22）
- **SSH 管理**：主機清單（名稱 / 位址 / 連接埠 / 使用者 / 密碼或私鑰 + 口令 / 標籤 / 備註）與命令片段庫（可關聯多台主機或設為通用，按主機與標籤篩選、複製）。「測試連線」真實握手並回顯耗時、伺服器標識與指紋 —— **首次必須手動確認指紋**後才記為可信，不做靜默信任；「開啟終端」用系統終端建會話，密碼在終端視窗內輸入；選中片段可在遠端執行並回顯 stdout / stderr 與結束碼（預設 30 秒逾時、每個流 256 KB 上限並標註截斷）。憑證單獨存 `ssh_hosts.json`（POSIX 0600，不進 `config.json`、不進備份匯出包），片段存設定隨備份遷移；片段**永不自動執行**。**儲存與連線性無關**：主機資訊填完點「確定」就存下來，即便當時連不上、密碼或私鑰還沒拿到 —— 這類主機在詳情裡標「憑證未設定」，等真有憑證時再編輯補上。私鑰認證沒選檔案時，自動從 `~/.ssh` 按 `id_ed25519` → `id_ecdsa` → `id_rsa` → `id_dsa` 的順序挑一個現成的填進表單（只是預設值，路徑可見可改，仍不啟用 ssh-agent）。片段庫開箱自帶 20 條常用維運命令（負載 / 記憶體 / 磁碟 / 連接埠 / Nginx / PHP-FPM / Redis / MySQL / Docker 等，全是唯讀探測，不綁主機），首次進入時寫入、可改可刪，刪掉不會自動回來（ADR 23 / 24）；點擊主機可在詳情區按需拉取一次唯讀系統概覽（執行時長 / 負載 / 記憶體 / 交換 / 各分割區磁碟 / 網路累計收發），不裝 agent、不存歷史，想看最新點「重新整理狀態」（ADR 23 / 24 ⑦）。SSH 面板 Notebook 有「遠端檔案」頁（選主機 → 重新整理瀏覽 / 預覽 / 下載上傳 / 建目錄 / 刪空目錄或檔案，覆寫與刪除需確認）；CLI 對稱提供 `ssh file ls|stat|cat|get|put|mkdir|rm`（ADR 45）
- **訊脈 · RSS**：「其他 → 訊脈 · RSS」中的本機優先、事件驅動 RSS / Atom 閱讀器。可訂閱公開訂閱網址、網站首頁（自動發現 `link rel="alternate"` 真實訂閱位址）或匯入 OPML；僅限公開 HTTP(S)、每個來源上限 4 MiB，無帳號、無雲端、無常駐服務。跨來源報導會歸併為事件，以使用者確認的「已了解」快照為基準只顯示實質變化，並支援條件追蹤（正式版、指定版本、官方確認、原文修訂、定時提醒）、依閱讀時間預算挑選的「今日精選」與可回溯的推薦原因、本機 PHP 版本與授權專案依賴關聯。另含 FTS5 / 子串搜尋、回饋、收藏、靜音規則、專題與共享專題包、完整歸檔 / 合併匯入、定時刷新、面板「發現訂閱」及 `rss` 命令組；可選 AI 預設關閉（API 金鑰只讀 `PHPVM_RSS_AI_KEY`），未裝 `feedparser` 時仍可閱讀已快取文章

## 啟動方式

**安裝包（推薦）**

- macOS：下載 `phpvm-<版本>-macos.dmg`，把 `phpvm.app` 拖入「應用程式」（首次開啟若提示來源不明，右鍵「開啟」）。同一份安裝包用於 Apple Silicon 與 Intel
- Windows：下載 `phpvm-<版本>-windows-setup.exe` 雙擊安裝
- 安裝版啟動後會靜默檢查新版本，可在「關於」頁一鍵升級

**原始碼 / 綠色版**

```bash
python3 main.py                # macOS / Linux（也可雙擊 phpvm.command）
phpvm.bat                      # Windows（pythonw 背景執行，無主控台視窗）
python3 main.py --start-all    # 無介面啟動整套服務（供開機自啟腳本呼叫）
```

依賴 Python 3.10+ 與 tkinter（macOS 可 `brew install python-tk@3.13`），**核心無需第三方套件**。
可選依賴是 SSH 管理用的 `paramiko` 與訊脈 RSS 重新整理用的 `feedparser`：原始碼執行 `pip install -r requirements.txt`，安裝包已自帶 `vendor/`（macOS 另含 `vendor-arm64` 與 `vendor-x86_64`）；
未安裝時「SSH 管理」頁籤與 `ssh` 命令組、以及 RSS 重新整理會提示安裝；已快取的 RSS 文章仍可閱讀，其餘功能不受影響。

## 命令列入口（`cli.py`）

GUI 之外提供**無介面、完全非互動**的命令列入口，供 AI 工具 / 維運腳本使用（不 import tkinter，可在 SSH / CI 下執行）：

```bash
python3 cli.py env --json       # 環境與全部服務快照
python3 cli.py schema --json    # 全部命令 / 參數 / 預設值的自描述契約
```

- 任意命令加 `--json`：stdout 只有一個 `{"ok", "command", "data", "warnings"}` 文件（欄位名英文，穩定契約）
- 結束碼：`0` 成功 / `1` 業務失敗（見 `data.error`）/ `2` 參數用法錯誤
- 安全預設：寫操作支援 `--dry-run`；刪除需 `--yes`；Redis 危險命令需 `--force`；改動前自動備份 `.bak`
- 涵蓋 PHP / Nginx / 站點 / hosts / Redis / MySQL / SQLite / 資料庫連線（`db`）/ 服務編排 / 體檢 / 日誌 / 備份 / 專案設定 / Adminer / 外掛（`plugin`）/ 鍵鼠統計（`keymouse`）/ 專案啟動器（`launcher`）/ 存取日誌聚合（`insights`）/ 站點巡檢（`health`）/ Git 工作區（`repos`）/ 連接埠佔用（`ports`）/ PHP 錯誤日誌（`errors`）/ 憑證（`certs`）/ 弱網模擬（`netsim`）/ 入侵檢測（`guard`）/ 前端開發態（`front`）/ PWA 就緒（`pwa`）/ Laravel 佇列（`workers`）/ SPA 配對（`spa`）/ SSH 管理（`ssh`）/ 語言包（`langpack`）/ 訊脈 RSS（`rss`）等分組

SSH 管理常用命令（密碼只從 stdin 讀，絕不進命令列）：

```bash
python3 cli.py ssh host add --name demo --host 10.0.0.8 --user deploy \
    --auth key --key-path ~/.ssh/id_ed25519 --tags prod --dry-run --json
python3 cli.py ssh host test demo --json              # 首次會被指紋校驗拒絕
python3 cli.py ssh host test demo --trust-host --json # 確認指紋無誤後再信任
python3 cli.py ssh host connect demo --dry-run --json # 只看將執行的 ssh 命令列
python3 cli.py ssh snippet add --name "磁碟佔用" --command-text "df -h" --host demo
python3 cli.py ssh snippet run snip-xxxx --host demo --dry-run --json
python3 cli.py ssh snippet run snip-xxxx --host demo --yes --json
python3 cli.py ssh file ls --host demo /var/www --json
python3 cli.py ssh file cat --host demo /etc/hosts --json
python3 cli.py ssh file get --host demo /etc/hosts ./hosts.copy --dry-run --json
python3 cli.py ssh file rm --host demo /tmp/old --yes --dry-run --json
```

完整命令參考見 [docs/CLI.md](docs/CLI.md)（由 `cli.py` 自動生成，不會漂移）。

### AI 用戶端（MCP）

```bash
python3 cli.py mcp serve      # stdio + JSON-RPC 2.0
```

把唯讀能力（環境快照 / 站點清單與詳情 / 502 診斷 / 站點巡檢 / 存取日誌聚合 / 讀取設定）暴露給支援 MCP 的用戶端（Claude Desktop、Cursor 等）。建立、刪除、啟停、寫設定**不在 MCP 暴露**，仍需人顯式執行 CLI。

## 連接埠對應（預設）

| 版本目錄 | 預設連接埠 | 說明 |
|---|---|---|
| php | 9001 | 相容 `fund.conf` / `type_test.conf` |
| php56 | 9056 | |
| php72 | 9072 | |
| php73 | 9073 | |
| php74 | 9074 | |
| php8 | 9080 | |
| php81 | 9081 | |
| php82 | 9000 | 主版本，vhost 預設指向 |
| php85 | 9085 | |
| php83 / php84 | — | 線上安裝的新版本按 `9000 + 版本號` 推導並寫入 `config.json` |

vhost 裡的 `fastcgi_pass 127.0.0.1:<連接埠>` 決定站點由哪個 PHP 版本處理；改連接埠後用「一鍵同步」替換 vhost 並平滑重載即可生效。

## 設定與資料目錄

- **config.json** 儲存連接埠對應與設定（自癒開關、語言、主題、自動啟動範圍與各版本勾選名單等）。程式目錄可寫時放在程式目錄；唯讀安裝目錄（`.app` / `Program Files`）下自動改用 `~/.phpvm`，因此升級替換程式檔**不會遺失設定**；`PHPVM_HOME` 可強制指定資料目錄
- 設定損毀或 JSON 解析失敗時回退內建預設值並覆寫儲存
- **外掛設定與資料**：外掛設定統一落 `settings.plugin_settings.<外掛 key>`——鍵鼠統計的保留天數在 `retention_days`，專案啟動器的自訂命令在 `project_launcher.custom_commands`；鍵鼠統計的資料在 `<資料目錄>/plugins/keymouse/` —— `stats.db`（SQLite / WAL 聚合表）與 `daemon.lock` / `daemon.heartbeat` / `daemon.stop` / `paused` / `daemon.log`。均為執行期檔案，不入庫，也不上傳
- CLI 亦可讀寫：`cli.py config get settings.theme` / `cli.py config set settings.theme dark`
- **語言包**：內建 5 種語言隨安裝包分發；es / pt_BR / de / fr 以可下載語言包提供，在設定頁「下載語言包…」或 `cli.py langpack install <code>` 安裝（SHA-256 校驗後存到 `<資料目錄>/langpacks/installed/`），切換後需重新啟動 Gearbox 生效

## 文件

| 文件 | 內容 |
|---|---|
| [AGENTS.md](AGENTS.md) | 給 AI / 自動化腳本的命令契約（唯一入口 `cli.py`） |
| [docs/CLI.md](docs/CLI.md) | 完整命令參考（自動生成） |
| [docs/MODULES.md](docs/MODULES.md) | 能力 → UI 入口 → core 落點對照表 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分層、並行模型、資料落點、寫操作鐵律 |
| [docs/FLOWS.md](docs/FLOWS.md) | 啟動 / 建站 / 同步連接埠 / 自動啟動 / 自癒 / 升級流程 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 關鍵取捨記錄 |
| [docs/GOVERNANCE.md](docs/GOVERNANCE.md) | 架構治理台帳：基線測繪、分批進度、已收口事項與剩餘待確認項 |
| [ROADMAP.md](ROADMAP.md) | 功能缺口調研與開發路線 |

## 常見問題

- **改了連接埠後站點 502 / 404**：儲存連接埠後在「一鍵同步」對話框執行替換並重載 Nginx；或到「站台對應」頁看異常高亮條目
- **php-cgi 反覆崩潰（站點 502）**：狀態列會彈告警，點開可看故障模組 / 例外碼 / 偏移；`0xc0000005` 常見於 opcache JIT，可在「PHP 版本管理 → 編輯設定」關閉 `opcache.jit`
- **FastCGI 用哪份 ini**：一律用版本目錄內的 `php.ini`，**CLI 與 FastCGI 共用同一份設定**
- **連接埠被佔用啟動失敗**：介面會提示佔用程序（名稱 + PID），停掉它或換連接埠後同步 vhost

## macOS / Linux 支援

- 環境根目錄預設 `~/wnrp`；PHP 掃描 Homebrew keg（Apple Silicon 為 `/opt/homebrew`，Intel 為 `/usr/local`），Nginx / Redis 識別 brew 安裝，終端 `php` 切換維護 `~/.zshrc` 與 `~/.bash_profile` 的託管區塊
- hosts 寫入經 `osascript` 請求系統授權；崩潰偵測解析 `~/Library/Logs/DiagnosticReports` 下的 `php-cgi-*.ips`
- 安裝包：`python3 packaging/build.py macos` 產出 `.dmg`，同一份同時帶兩種 Mac CPU 的 SSH 依賴；使用者資料落 `~/.phpvm`，升級不遺失設定
- 尚未支援：macOS 選單列系統匣；線上安裝 PHP / 擴充在 mac 改為 brew / pecl 引導

## 開源授權

本專案以 [MIT 授權](LICENSE) 發布：可自由使用、修改、再散布，也可閉源商用；唯一要求是保留著作權與授權聲明。選型背景見 [ADR 50](docs/DECISIONS.md)。
