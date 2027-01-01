# Gearbox · PHP 版本管理器

> 产品名 **Gearbox**；技术标识 / CLI / 安装包文件名仍为 `phpvm`（如 `phpvm.bat`、`~/.phpvm`、`.phpvm.json`）。

**简体中文** · [繁體中文](README.zh-TW.md) · [English](README.en.md) · [日本語](README.ja.md) · [한국어](README.ko.md)

跨平台（Windows / macOS / Linux）桌面工具，把本地 PHP 开发环境集中到一个界面管理：
**多版本 PHP、Nginx、Redis、MySQL、SQLite、站点与 HTTPS**。按端口精确启停各 PHP 版本，
互不干扰（不再像旧 `start_phpXX.bat` 那样 `taskkill /IM php-cgi.exe` 一刀切）。

- 仅本机使用，无需登录；Python 标准库（tkinter），核心**无第三方依赖**（SSH 和 RSS 解析按需安装）
- GUI 与命令行（`cli.py`）共用同一套 `core/*` 能力
- 内置 5 种语言（简中 / 繁中 / English / 日本語 / 한국어）+ 可下载语言包（Español / Português (Brasil) / Deutsch / Français），浅色 / 深色 / 暗紫 / 跟随系统
- 环境根目录：Windows `C:\wnrp`，其它平台 `~/wnrp`（可用 `WNRP_ROOT` 覆盖）

> 本文只描述**已实现**的功能。开发路线见 [ROADMAP.md](ROADMAP.md)，架构与流程见 [docs/](docs/README.md)，
> 给 AI / 脚本的命令契约见 [AGENTS.md](AGENTS.md)。

## 主要功能

**体检与可观测**

- **一键体检 / 502 诊断**：逐站检查 Nginx 运行、include、hosts、端口映射、PHP 运行、项目根、证书、错误日志，输出可读结论
- **首页总览仪表盘**：健康横幅 + 服务状态卡（可点进对应页）+ 站点告警 + 最近崩溃 / 运行日志，一屏看懂「现在环境健康吗」，支持一键全部启停；`Cmd/Ctrl+R` 刷新当前页，`Cmd/Ctrl+1/2/3` 跳转总览 / PHP / 站点
- **日志页**：Nginx / PHP / 站点日志统一查看（增量跟随、着色、过滤）；另有 phpvm 自身的「运行日志」可查可导出
- **状态栏系统内存槽位**：底部状态栏常驻显示**整机**内存占用率与「已用 / 总量」（每 8 秒刷新；Windows / Linux / macOS 均可用，取不到时显示「内存 —」）。与总览页的「服务状态」不同，后者只统计 phpvm 管理的进程

**站点**

- **站点映射矩阵**：域名 / 配置文件 / 端口 / PHP 版本 / 项目根 / hosts 状态一览，异常条目高亮并说明原因
- **新建站点向导**：15 套模板（Laravel / WordPress / ThinkPHP / Symfony / CodeIgniter / Yii / Drupal / Hyperf / Slim / 通用 PHP / 静态 / SPA / Typecho / Z-BlogPHP / emlog），自动补 include、`nginx -t`、写 hosts、平滑重载，失败可一键回滚
- **一键 HTTPS**：新建与**既有**站点都能启用 / 关闭（mkcert 优先、openssl 自签兜底；改前备份，校验失败回滚）
- **磁盘配额探测（P2a，只读）**：`site quota-disk-probe --docroot /www/app.test` 只读报告 docroot 的文件系统是否支持 project quota（XFS/ext4 + `prjquota` 挂载选项 + 工具是否齐备），`site quota-disk-status` 只读查看用量报表。**不写 fstab、不 chattr、不 setquota**；不支持时明确写出原因，需运维自行改挂载（ADR 32）。P2b 实际设置尚未做
- **cgroup 硬限制（可选，默认关闭）**：给站点专属 unit 设 CPU / 内存上限（`--cpu-quota 50% --memory-max 512M`）。**不打包 unit、不让 phpvm 以 root 跑**：站点 unit 由运维配好并写在 `settings.quota_units`，phpvm 通过 `sudo -n` 调极窄 helper `tools/phpvm_quota_helper.py`（只接受白名单 unit + 两项属性）。需显式 `settings.quota_backend=hard` 且装好 helper / sudoers；`site quota-hard-status` 只读查看（ADR 31）
- **Linux 服务器 systemd 适配**：检测到 systemd 且发行版已装 nginx / php-fpm / redis / mysql 单元时，服务启停与状态查询自动走 `systemctl`（CLI / GUI / 一键编排全部一致）；单元名可用 `settings.service_units` 覆盖（如 MariaDB），`settings.service_backend` 可强制 `native` / `systemd`。发行版 `redis-server` 会进入 Redis 实例列表。**不打包 unit、不 sudo**——写操作没权限就如实报错并提示 root/polkit；非 root 跑发行版 `nginx -t` 时，语法已通过但 pid / 日志 / 特权端口权限不足，不视为配置错误（ADR 30 / 53）；`services systemd-status` 只读查看当前后端与各单元状态
- **Linux 发行版站点布局 + 系统 PHP-FPM**：系统包 nginx 自动认 Debian `sites-available`/`sites-enabled` 或 RHEL `conf.d`（可用 `settings.nginx_site_layout` 强制）；建站写入对应目录，Debian 用 symlink 启用；**不改发行版 nginx.conf**。当前用户写不进站点目录时，建站会先说明是谁、哪条路径、需要该目录写权限；`site create --dry-run` 仍给出将写入的配置，并把同一说明放进警告。系统 `php-fpm` 会出现在版本列表，建站 / 切 PHP 走 `unix:` socket。`php check` 用 CLI 加载 FPM 的 php.ini；扩展列表读取 Debian `conf.d`；没有 systemd 时按 php-fpm 进程判断是否在跑。非 root 启动发行版 Nginx / 读取 Redis 配置失败时会说明当前用户与路径（ADR 43 / 53 / 54）。**不是宝塔克隆**：不做 FTP / 防火墙 / cron / 一键装栈
- **每站点 FPM pool + 托管证书续签**：`settings.fpm_pool_backend=file` 后可为站点写独立 `pool.d` 配置与 unix socket（不创建 systemd unit）；`certs renew` 只续签 phpvm 托管目录里的本地证书（ADR 44）
- **站点资源配额（软限制）**：给站点设置带宽上限、请求速率、并发连接数、上传大小、PHP 内存与执行超时；建站时可直接带 `--rate-limit 1m --req-limit 10r/s …`，既有站点用 `site quota-set` / `quota-get` / `quota-clear` / `quota-list`。指令就地注入 vhost（保留手写配置），`limit_req_zone` / `limit_conn_zone` 写进主配置，**改前备份 → `nginx -t` → 失败回滚**；配额存在 `config.json → settings.site_quotas`，随备份迁移（ADR 29）。这是 HTTP 侧软限制，**不是 CPU/内存/磁盘的硬隔离**（硬隔离见下条）
- **搜索与右键操作**：实时过滤；右键可切换 PHP、启用 / 禁用站点、在终端打开、复制域名 / URL、体检此站点、清 hosts、套用项目配置
- **项目级配置 `.phpvm.json`**：项目根声明 PHP 版本 / 域名 / 服务，`project apply` 一次对齐（切 fastcgi_pass、写 hosts、启服务）

**服务**

- **PHP**：多版本自动发现（含 Homebrew）、按端口启停 / 重启、编辑端口并一键同步 vhost、ini 表单编辑与推荐设置、扩展管理与在线安装、在线下载新版本（下载前可看官方更新日志：已装版本 → 最新版之间的累计变更，并统计 CVE / GHSA 安全修复条数；CLI `php changelog`，只读联网）、版本自检、Composer 探测、切换终端 `php`、**Xdebug 一键调试开关**、**按版本勾选开机自启**（点击列表「开机自启」列切换，配合设置区「按 PHP 页勾选」策略）、**macOS / Linux 多 worker 并发**（`settings.php_workers`，默认 4 个 php-cgi worker 共用同一端口；Windows 版 php-cgi 不支持 fork，仍为单进程）
- **Nginx**：启停 / 平滑重载 / 配置检查 / 推荐设置
- **Redis**：多实例发现与启停、命令执行（危险命令二次确认）、DB 键空间图表
- **MySQL**：实例发现与启停（Windows 服务优先；除环境根 `mysql*` 外还会自动探测服务 / PATH / 常见安装位置，可用 `settings.mysql_dirs` 显式指定）、配置与错误日志
- **SQLite**：只读浏览表结构与执行查询
- **数据库连接 / 浏览与读写**：统一管理 MySQL / SQLite 连接（凭据独立 `db_connections.json`，0600）；库 / 表 / 列浏览、列筛选分页、受控只读 SQL、审计浏览（ADR 28）。**默认只读**，可在「编辑连接」中把某条连接切换为读写模式（列表带 ⚠ 与「读写」标识，SQL 编辑器顶栏显示徽标）；读写模式下可编辑 / 删除所选行、执行单条 INSERT / UPDATE / DELETE；每次写入先记录审计，无 WHERE 的整表操作需二次确认；不支持 DDL（ADR 47）。CLI `db` 分组（`write sql`、`row update/delete`）+ 「数据库」面板（模块可关）

**数据与运维**

- **环境备份与迁移**：config.json / vhost / nginx.conf / php.ini 一键导出为 zip、一键恢复（改前备份，`nginx -t` 失败整体回滚；不含数据库数据）
- **Adminer 数据库 GUI**：下载单文件并托管为 `adminer.test`（零驱动依赖，仅供本地开发）
- **邮件捕获**：PHP `mail()` 邮件落盘为 `.eml` 并在「邮件」页查看 —— Unix 用 `sendmail_path` 垫片脚本（零外部依赖），Windows 用内置 SMTP sink（`127.0.0.1:1025`，随 phpvm 运行，见「邮件」页）
- **崩溃检测与自愈**：识别 php-cgi 崩溃并告警，可选独立守护进程自动拉起（防抖 + 限次）；看护列表跨重启按开机自启范围裁剪 —— 上一轮运行过的其它版本不会被「失联复活」；手动或一键停止会同步解除看护，停止后不会被守护进程拉回
- **自动升级**（安装版）、**开机自启**、**系统托盘**（Windows）

**插件**

- **内置插件框架**：插件随版本分发，在「设置 → 功能模块」统一启用 / 停用；停用后不建导航项、不加载其代码，也不再拉起后台记录进程。**新装默认停用全部内置插件**，可在设置页再打开；已有 `config.json` 且其中已有 `disabled_modules` 的升级用户保持原开关，不会被默认值覆盖
- **键鼠统计**（Windows / macOS）：独立后台进程记录按键次数与时间点，按今日 / 本周 / 本月 / 本年 / 全部汇总 —— 大数字卡（按键总数与日均、打字速度与峰值 / 均值）、键位 Top 10 横条榜、24 小时活动柱状图；支持暂停 / 继续、显示报告、导出 CSV、清空记录与登录后自动运行。**只记录按了哪个键，不记录输入内容、窗口标题或剪贴板**；关闭 phpvm 主窗口后仍继续记录。macOS 首次使用需在「系统设置 → 隐私与安全性 → 输入监控」中授权（面板会引导），授权后重启后台记录即可
- **项目启动器**：自动汇总本地项目（`<WNRP_ROOT>/www/*` + 站点 root 去重，读取 `.phpvm.json` 里的 PHP 版本 / 域名等元信息），从站点映射（vhost）的 `server_name` 生成访问地址：选中项目后点「在浏览器打开」、双击项目行，或右键选择具体域名 / 复制 URL；也可按 `composer.json` / `artisan` / `package.json` 等标志文件推荐常用命令，一键在终端打开并前置对应 PHP 版本的 PATH。命令只来自内置白名单或你自己添加的设置项，**不会自动执行，也绝不读取项目里的配置当命令运行**；URL 同样不采信 `.phpvm.json` 的域名。支持添加 / 删除自定义命令（可限定单个项目）；没有建站点的项目只能打开目录 / 终端，浏览器按钮会置灰
- **访问日志聚合**：只读解析 nginx `access.log`（含 `.log.N` 轮转文件），汇总状态码分布、Top 路径 / IP / UA、按小时请求量与最近 4xx/5xx 明细，支持「只看错误请求」快速排查。日志只能从候选文件名里选，不读项目内任何文件，结果不落库、不上传（ADR 17）
- **入侵检测**：扫描站点目录中的可疑脚本，检查访问日志中的攻击特征；隔离文件和封禁来源地址都需要确认，nginx 校验失败会回滚（ADR 49）
- **弱网模拟**：站点模式在本机模拟端口上转发到 nginx，施加低带宽、延迟与丢包近似，不改系统网络；系统模式在确认后限制整机出口，到期自动恢复。CLI 为 `netsim`（ADR 48）
- **站点巡检**：从 nginx vhost 的 `server_name` 生成待探测域名，只发 `GET /` 做一次可用性探测，给出状态码、耗时、页面大小与证书剩余天数（本地自签站点降级探测并标注「自签」）；自动刷新按 60 秒节流。地址只来自 vhost、不跟随重定向、不带 Cookie、不经系统代理，结果不落库（ADR 20）
- **端口占用**：只读列出本机 TCP 监听端口、进程名与 PID，不杀进程。CLI 为 `ports list`（ADR 25）
- **PHP 错误日志**：只读聚合各版本 `error_log` 与站点日志尾部，不清理日志。CLI 为 `errors report`（ADR 26）
- **证书到期**：只读解析 vhost 的 `ssl_certificate`，给出剩余天数。不联网、不续期。CLI 为 `certs list`（ADR 27）
- **前端开发态**：按站点检查当前是 Vite 热更新、已构建产物，还是 `public/hot` 残留 / 缺少前端产物；顺带标出项目是否依赖 Livewire。只读 `hot`、构建清单和本机回环端口，不启动 npm / Vite。CLI 为 `front report`（ADR 55）
- **PWA 就绪**：只检查文档根里已有的 manifest 与 Service Worker，并对 vhost 域名发 GET，看安全上下文和缓存头。不跟随重定向、不走系统代理、不改 nginx。CLI 为 `pwa report`（ADR 55）
- **Laravel 队列**：只读列出 `queue:work` / `schedule:work` / `horizon` 进程，并按工作目录挂到带 `artisan` 的站点。不启动、不停止进程，不读 `.env`。CLI 为 `workers list`（ADR 55）
- **SPA 接口配对**：找出无 PHP 的静态前端，看它是否和同项目 Laravel 配对，以及 vhost 有没有把 `/api` 反代出去。只报告，不改配置。CLI 为 `spa report`（ADR 55）
- **Git 工作区**：把本地项目的 Git 状态汇总到一屏 —— 当前分支、未提交文件数（暂存 / 修改 / 未跟踪 / 冲突）、与上游的领先 / 落后、最后提交时间与标题，双击直接在该目录打开终端。仓库来源是「项目启动器」的扫描目录加上环境根下的仓库，**只跑 `git status` / `git log` 两条只读命令**：不 fetch、不 pull、不提交，也不写 index；自动刷新按 60 秒节流（ADR 22）
- **SSH 管理**：主机清单（名称 / 地址 / 端口 / 用户名 / 密码或私钥 + 口令 / 标签 / 备注）与命令片段库（可关联多台主机或设为通用，按主机与标签筛选、复制）。「测试连接」真实握手并回显耗时、服务端标识与指纹 —— **首次必须手动确认指纹**后才记为可信，不做静默信任；「打开终端」用系统终端建会话，密码在终端窗口内输入；选中片段可在远端执行并回显 stdout / stderr 与退出码（默认 30 秒超时、每个流 256 KB 上限并标注截断）。凭据单独存 `ssh_hosts.json`（POSIX 0600，不进 `config.json`、不进备份导出包），片段存设置随备份迁移；片段**永不自动执行**。**保存与连通性无关**：主机信息填完点「确定」就存下来，即便当时连不上、密码或私钥还没拿到 —— 这类主机在详情里标「凭据未配置」，等真有凭据时再编辑补上。私钥认证没选文件时，自动从 `~/.ssh` 按 `id_ed25519` → `id_ecdsa` → `id_rsa` → `id_dsa` 的顺序挑一个现成的填进表单（只是默认值，路径可见可改，仍不启用 ssh-agent）。片段库开箱自带 20 条常用运维命令（负载 / 内存 / 磁盘 / 端口 / Nginx / PHP-FPM / Redis / MySQL / Docker 等，全是只读探测，不绑主机），首次进入时写入、可改可删，删掉不会自动回来（ADR 23 / 24）；点击主机可在详情区按需拉取一次只读系统概览（运行时长 / 负载 / 内存 / 交换 / 各分区磁盘 / 网络累计收发），不装 agent、不存历史，想看最新点「刷新状态」（ADR 23 / 24 ⑦）。SSH 面板 Notebook 有「远端文件」页（选主机 → 刷新浏览 / 预览 / 下载上传 / 建目录 / 删空目录或文件，覆盖与删除需确认）；CLI 对称提供 `ssh file ls|stat|cat|get|put|mkdir|rm`（ADR 45）

## 启动方式

**安装包（推荐）**

- macOS：下载 `phpvm-<版本>-macos.dmg`，把 `phpvm.app` 拖入「应用程序」（首次打开若提示来源不明，右键「打开」）。同一份安装包用于 Apple Silicon 与 Intel
- Windows：下载 `phpvm-<版本>-windows-setup.exe` 双击安装
- 安装版启动后会静默检查新版本，可在「关于」页一键升级

**源码 / 绿色版**

```bash
python3 main.py                # macOS / Linux（也可双击 phpvm.command）
phpvm.bat                      # Windows（pythonw 后台运行，无控制台窗口）
python3 main.py --start-all    # 无界面启动整套服务（供开机自启脚本调用）
```

依赖 Python 3.10+ 与 tkinter（macOS 可 `brew install python-tk@3.13`），**核心无需第三方包**。
SSH 管理使用 `paramiko`，讯脉刷新使用 `feedparser`。源码运行 `python -m pip install -r requirements.txt`，安装包通过 `vendor/` 提供依赖（macOS 另含 `vendor-arm64` 与 `vendor-x86_64`）。未安装时仍可阅读 RSS 已有缓存。

## 讯脉 · RSS

在「其他 → 讯脉 · RSS」添加公开 RSS / Atom 地址（例如 `https://www.php.net/feed.atom`），也可以直接填网站首页域名（刷新时会自动发现 `link rel="alternate"` 的真实订阅地址并把订阅 URL 更新为解析后的 feed），或导入本地 OPML，然后刷新。选择订阅或全部来源，可搜索标题和正文、切换已读状态、离线查看订阅源提供的正文或摘要。打开原文会在外部浏览器访问文章网站。面板可见时默认每 30 分钟按源刷新，可设为手动；不安装后台服务。

命令行示例：`python cli.py rss add --url https://www.php.net/feed.atom --dry-run --json` 预览，确认后去掉 `--dry-run` 登记。`python cli.py rss refresh --dry-run --json` 预览刷新范围，去掉 `--dry-run` 联网采集；`python cli.py rss articles --query PHP --json` 搜索缓存。更多参数见 [CLI 参考](docs/CLI.md)。

### 事件、增量与条件追踪

在面板顶部的「视图」切换：**今日精选** 按 1 / 5 / 15 分钟阅读预算挑选有新变化的事件；**事件追踪** 列出所有事件及已触发的追踪；**环境相关** 只保留与本机已安装 PHP 版本系列一致的事件；**全部文章** 保留原始阅读流。

同一软件、同一 `major.minor` 系列的跨来源发布归为一个事件（例如 PHP 8.6 RC 与正式版），只展示新增事实而不是重复报道。点击「已了解」保存当前事件快照；之后重复转载不会再次进入今日精选，只有版本、发布阶段、官方来源或原文修订等实质变化才重新出现。点击「设置追踪」可选择正式版发布、达到指定版本、指定来源确认、原文出现修订、事件有实质变化或到指定时间提醒，条件满足时事件会标记为「已触发」。

本地环境关联只读取已安装的 PHP 目录和 `config.json` 中的端口配置，不启动进程、不判断运行状态，也不会自动修改环境。推荐原因会显示在事件详情中，所有判断都可以回溯到原始来源与时间线。可在 `config.json` 的 `settings.plugin_settings.rss.interests` 配置关注主题列表（如 `["PHP", "Redis"]`），或在命令行使用 `rss today --interest PHP`。

对应命令：`python cli.py rss events --json`、`python cli.py rss today --minutes 5 --json`、`python cli.py rss changes --event 1 --json`、`python cli.py rss related --json`、`python cli.py rss watches --json`。写操作先预览：`rss watch --event 1 --when stable_release --dry-run --json`、`rss ack --event 1 --dry-run --json`；删除追踪规则需 `rss unwatch --id 1 --yes`。

### 深度追踪与个性化

- 标题/正文搜索优先使用 SQLite FTS5，中文或 FTS5 不可用时自动回退到本地子串搜索。
- 事件详情支持「多推荐 / 少推荐」反馈，反馈会影响今日精选排序并显示在推荐原因中；支持「收藏」并保存备注，顶部「收藏」视图集中查看。
- 原始文章内容变化会保留版本历史，可用 `python cli.py rss revisions --article 1 --json` 查看。
- 可在 `config.json` 的 `settings.plugin_settings.rss.projects` 配置授权项目目录（如 `["D:/www9/gml_bm"]`），插件只读解析其 `composer.json` 的 `require` / `require-dev` 包名，用于判断事件是否与项目依赖相关；不读取其他文件、不联网、不修改项目。
- 每周回顾：`python cli.py rss review --days 7 --json` 汇总期间事件、已了解数量、收藏和反馈；`rss feedback --event 1 --action more --dry-run --json`、`rss bookmark --event 1 --note "..." --dry-run --json`、`rss unbookmark --event 1 --yes`、`rss bookmarks --json`。

### 本地简报、自然语言追踪与可选 AI

- 事件详情自动显示本地简报（摘要、关键点、来源差异）；`python cli.py rss brief --event 1 --question "新增了什么？" --json` 只依据本地证据片段回答，找不到依据时明确说明，不编造。
- 自然语言追踪：`python cli.py rss watch-natural --event 1 --text "等正式版再告诉我" --dry-run --json`，支持正式版、指定版本、指定来源确认、原文修订、实质变化、若干天后或指定日期提醒。
- 可选 AI 默认关闭。可在插件面板右上角「AI 设置」中启用并填写 API 地址、模型名称与超时（保存到 `config.json` 的 `settings.plugin_settings.rss.ai`），也可手动配置 `{"enabled": true, "endpoint": "http://127.0.0.1:11434/v1/chat/completions", "model": "本地模型名", "timeout": 20}`。API 密钥只通过环境变量 `PHPVM_RSS_AI_KEY` 提供，不写入配置文件。
- 事件详情工具栏的「AI 简报」按钮会调用已配置的 AI 生成简报并显示在详情中（标注仅供参考）；也可执行 `rss brief --event 1 --ai`。仅显式点击/调用时联网；调用失败不会影响本地简报，插件其他功能完全不依赖 AI。

### 静音规则与完整归档

- 静音规则：点击面板右上角「静音规则」可在对话框中添加、删除规则并立即刷新视图。命令行 `rss filter-add --name "不看促销" --include "促销,优惠" --exclude "官方" --dry-run --json` 同样可用；包含关键词需全部命中、任一排除关键词命中则不静音，匹配的事件会从今日精选、事件列表和环境相关视图中隐藏（`rss events --include-muted` 仍可查看）。`rss filters --json` 查看，`rss filter-remove --id 1 --yes` 删除。
- 完整归档：`rss archive-export --file backup.json --json` 导出订阅、文章、事件、快照、追踪、反馈、收藏、规则与专题到新文件（不覆盖已有文件）；`rss archive-import --file backup.json --json` 仅允许恢复到空库，先 `--dry-run` 预览。`rss archive-import --file sync.json --merge --dry-run --json` 用于多端同步：按订阅地址、文章 UID、事件键合并内容，阅读状态取并集，较新的已了解快照、收藏、反馈和追踪状态优先，专题与静音规则按名称合并。归档包含阅读状态和私有订阅地址，请按敏感数据保管。

### 专题与共享专题包

- 专题：面板顶部「新建专题」可创建专题，「视图 → 专题」查看专题事件；事件详情点击「加入专题」即可归类。命令行同样支持 `rss topic-create --name "升级计划" --description "PHP 升级相关"`、`rss topic-add --topic 1 --event 2 --note "..."`、`rss topics --json`、`rss topic-events --topic 1 --json`；移除或删除专题分别使用 `rss topic-remove --topic 1 --event 2 --yes`、`rss topic-delete --id 1 --yes`。
- 共享专题包：`rss topic-export --topic 1 --file topic.json --json` 导出专题及其事件证据到新 JSON 文件；`rss topic-import --file topic.json --json` 导入到另一库时会按订阅地址、文章 UID 与事件键合并，不重复创建已有订阅、文章或事件，且不会覆盖已有阅读状态。可用 `--name` 指定导入后的专题名称。
- 定时刷新：`python cli.py rss refresh --due-minutes 30 --json` 只刷新距上次检查超过 30 分钟的启用源，可由系统计划任务按需调用，不需要常驻进程。
- 订阅发现：点击面板右上角「发现订阅」，输入网站域名后在后台查找候选订阅，选择即添加。命令行 `python cli.py rss discover --url https://example.org/blog/ --json` 只返回候选列表、不写库；两者都复用公网地址校验与响应大小限制。

- OPML 导入跳过重复和无效地址，嵌套分组以 ` / ` 连接；导出只新建 `.opml`，不包含文章或阅读进度。分享前检查订阅地址中的私有参数。
- 修改地址用于同一来源迁移，会保留旧文章并重置 HTTP 缓存标记。更换为无关来源请新增订阅。停用保留缓存，删除订阅会同时删除该源文章。
- 网络异常不会清空已有缓存。每个来源最多接收 4 MiB，需公网 HTTP(S) 地址，暂不支持登录、内网或必须压缩传输的订阅源。

## 命令行入口（`cli.py`）

GUI 之外提供**无界面、完全非交互**的命令行入口，供 AI 工具 / 运维脚本使用（不 import tkinter，可在 SSH / CI 下运行）：

```bash
python3 cli.py env --json       # 环境与全部服务快照
python3 cli.py schema --json    # 全部命令 / 参数 / 默认值的自描述契约
```

- 任意命令加 `--json`：stdout 只有一个 `{"ok", "command", "data", "warnings"}` 文档（字段名英文，稳定契约）
- 退出码：`0` 成功 / `1` 业务失败（见 `data.error`）/ `2` 参数用法错误
- 安全默认：写操作支持 `--dry-run`；删除需 `--yes`；Redis 危险命令需 `--force`；改动前自动备份 `.bak`
- 覆盖 PHP / Nginx / 站点 / hosts / Redis / MySQL / SQLite / 数据库连接（`db`）/ 服务编排 / 体检 / 日志 / 备份 / 项目配置 / Adminer / 插件（`plugin`）/ 键鼠统计（`keymouse`）/ 项目启动器（`launcher`）/ 访问日志聚合（`insights`）/ 站点巡检（`health`）/ Git 工作区（`repos`）/ 端口占用（`ports`）/ PHP 错误日志（`errors`）/ 证书（`certs`）/ 弱网模拟（`netsim`）/ 入侵检测（`guard`）/ 前端开发态（`front`）/ PWA 就绪（`pwa`）/ Laravel 队列（`workers`）/ SPA 配对（`spa`）/ SSH 管理（`ssh`）/ 语言包（`langpack`）等分组

SSH 管理常用命令（密码只从 stdin 读，绝不进命令行）：

```bash
python3 cli.py ssh host add --name demo --host 10.0.0.8 --user deploy \
    --auth key --key-path ~/.ssh/id_ed25519 --tags prod --dry-run --json
python3 cli.py ssh host test demo --json              # 首次会被指纹校验拒绝
python3 cli.py ssh host test demo --trust-host --json # 确认指纹无误后再信任
python3 cli.py ssh host connect demo --dry-run --json # 只看将执行的 ssh 命令行
python3 cli.py ssh snippet add --name "磁盘占用" --command-text "df -h" --host demo
python3 cli.py ssh snippet run snip-xxxx --host demo --dry-run --json
python3 cli.py ssh snippet run snip-xxxx --host demo --yes --json
python3 cli.py ssh file ls --host demo /var/www --json
python3 cli.py ssh file cat --host demo /etc/hosts --json
python3 cli.py ssh file get --host demo /etc/hosts ./hosts.copy --dry-run --json
python3 cli.py ssh file rm --host demo /tmp/old --yes --dry-run --json
```

完整命令参考见 [docs/CLI.md](docs/CLI.md)（由 `cli.py` 自动生成，不会漂移）。

### AI 客户端（MCP）

```bash
python3 cli.py mcp serve      # stdio + JSON-RPC 2.0
```

把只读能力（环境快照 / 站点列表与详情 / 502 诊断 / 站点巡检 / 访问日志聚合 / 读取配置）暴露给支持 MCP 的客户端（Claude Desktop、Cursor 等）。创建、删除、启停、写配置**不在 MCP 暴露**，仍需人显式执行 CLI。

## 端口映射（默认）

| 版本目录 | 默认端口 | 说明 |
|---|---|---|
| php | 9001 | 兼容 `fund.conf` / `type_test.conf` |
| php56 | 9056 | |
| php72 | 9072 | |
| php73 | 9073 | |
| php74 | 9074 | |
| php8 | 9080 | |
| php81 | 9081 | |
| php82 | 9000 | 主版本，vhost 默认指向 |
| php85 | 9085 | |
| php83 / php84 | — | 在线安装的新版本按 `9000 + 版本号` 推导并写入 `config.json` |

vhost 里的 `fastcgi_pass 127.0.0.1:<端口>` 决定站点由哪个 PHP 版本处理；改端口后用「一键同步」替换 vhost 并平滑重载即可生效。

## 配置与数据目录

- **config.json** 保存端口映射与设置（自愈开关、语言、主题、自动启动范围与各版本勾选名单等）。程序目录可写时放在程序目录；只读安装目录（`.app` / `Program Files`）下自动改用 `~/.phpvm`，因此升级替换程序文件**不会丢配置**；`PHPVM_HOME` 可强制指定数据目录
- 配置损坏或 JSON 解析失败时回退内置默认值并覆盖保存
- **插件设置与数据**：插件设置统一落 `settings.plugin_settings.<插件 key>`——键鼠统计的保留天数在 `retention_days`，项目启动器的自定义命令在 `project_launcher.custom_commands`；键鼠统计的数据在 `<数据目录>/plugins/keymouse/` —— `stats.db`（SQLite / WAL 聚合表）与 `daemon.lock` / `daemon.heartbeat` / `daemon.stop` / `paused` / `daemon.log`。均为运行期文件，不入库，也不上传
- CLI 亦可读写：`cli.py config get settings.theme` / `cli.py config set settings.theme dark`
- **语言包**：内置 5 种语言随安装包分发；es / pt_BR / de / fr 以可下载语言包提供，在设置页「下载语言包…」或 `cli.py langpack install <code>` 安装（SHA-256 校验后存到 `<数据目录>/langpacks/installed/`），切换后需重启 Gearbox 生效

## 文档

| 文档 | 内容 |
|---|---|
| [AGENTS.md](AGENTS.md) | 给 AI / 自动化脚本的命令契约（唯一入口 `cli.py`） |
| [docs/CLI.md](docs/CLI.md) | 完整命令参考（自动生成） |
| [docs/MODULES.md](docs/MODULES.md) | 能力 → UI 入口 → core 落点对照表 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层、并发模型、数据落点、写操作铁律 |
| [docs/FLOWS.md](docs/FLOWS.md) | 启动 / 建站 / 同步端口 / 自动启动 / 自愈 / 升级流程 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 关键取舍记录 |
| [docs/GOVERNANCE.md](docs/GOVERNANCE.md) | 架构治理台账：基线测绘、分批进度、已收口事项与剩余待确认项 |
| [ROADMAP.md](ROADMAP.md) | 功能缺口调研与开发路线 |

## 常见问题

- **改了端口后站点 502 / 404**：保存端口后在「一键同步」对话框执行替换并重载 Nginx；或到「站点映射」页看异常高亮条目
- **php-cgi 反复崩溃（站点 502）**：状态栏会弹告警，点开可看故障模块 / 异常码 / 偏移；`0xc0000005` 常见于 opcache JIT，可在「PHP 版本管理 → 编辑配置」关闭 `opcache.jit`
- **FastCGI 用哪份 ini**：一律用版本目录内的 `php.ini`，**CLI 与 FastCGI 共用同一份配置**
- **端口被占用启动失败**：界面会提示占用进程（名称 + PID），停掉它或换端口后同步 vhost

## macOS / Linux 支持

- 环境根目录默认 `~/wnrp`；PHP 扫描 Homebrew keg（Apple Silicon 为 `/opt/homebrew`，Intel 为 `/usr/local`），Nginx / Redis 识别 brew 安装，终端 `php` 切换维护 `~/.zshrc` 与 `~/.bash_profile` 的托管块
- hosts 写入经 `osascript` 请求系统授权；崩溃检测解析 `~/Library/Logs/DiagnosticReports` 下的 `php-cgi-*.ips`
- 安装包：`python3 packaging/build.py macos` 产出 `.dmg`，同一份同时带两种 Mac CPU 的 SSH 依赖；用户数据落 `~/.phpvm`，升级不丢配置
- 尚未支持：macOS 菜单栏托盘；在线安装 PHP / 扩展在 mac 改为 brew / pecl 引导

## 开源许可证

本项目以 [MIT 许可证](LICENSE) 发布：可自由使用、修改、再分发，也可闭源商用；唯一要求是保留版权与许可声明。选型背景见 [ADR 50](docs/DECISIONS.md)。
