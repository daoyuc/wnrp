# 架构总览

phpvm 是一个**本机开发环境管理器**（PHP 多版本 + Nginx + Redis + MySQL 的启停与配置编排），
提供三条使用通道：Tk 图形界面、无界面命令行、开机静默脚本。
本文件说明「代码怎么分层、进程/线程怎么跑、状态存在哪、改代码要守哪些铁律」。

## 1. 设计原则

| 原则 | 具体含义 |
|---|---|
| 按端口精确启停 | PHP 版本以 FastCGI 监听端口为唯一身份，绝不 `taskkill php-cgi` 一刀切（`core/php_manager.py`）；posix 下同一端口可有多个 `php-cgi` worker（`PHP_FCGI_CHILDREN`，ADR 41），停止要按轮清理被 master 补 fork 的进程 |
| 核心层无界面 | `core/*` 不 import tkinter，CLI / 守护进程 / 测试都能直接复用（`cli.py` 的硬约束） |
| 单一实现 | 同一件事只有一份实现：建站走 `core/site_service.py`，备份走 `core/file_backup.py`，否则 CLI 与 GUI 必然漂移 |
| 写前必备份、失败必回滚 | 改 ini / vhost / nginx.conf / hosts 前先备份，改完跑校验（`nginx -t`），失败自动还原（见 §5） |
| 模块可停用 | 可选功能可在配置里停用，停用后**不建导航项（左侧导航）、不实例化 manager、不加载其代码**（`core/modules.py`） |
| 文案全 i18n | 界面与日志文案统一 `t("中文原文")`，词条表在 `i18n/<lang>/*.json`（5 语言） |
| 跨平台收敛 | 平台差异集中在少数模块，其余代码平台无关（见 §6） |
| 插件声明式注册 | 内置插件只导出 `MANIFEST: PluginSpec`（面板路径 + 后台脚本 + 默认设置 + 平台），框架用 `pkgutil` + `importlib` 发现；发现阶段只读声明，扫描 / 聚合实现等面板或 CLI 真正用到再导入。单插件导入失败只 warn、不阻断启动（`core/plugins/__init__.py`） |
| 第三方依赖最小化 | SSH 管理使用 `paramiko`，RSS 解析使用 `feedparser`（`requirements.txt` 是唯一清单），**全部在函数内延迟导入**：未安装时 GUI、RSS 缓存阅读与其余命令照常运行；打包时按平台装进安装包 `vendor/`，macOS 另备 `vendor-arm64` 与 `vendor-x86_64`，由 `main.py` 和 `cli.py` 按 CPU 注入 `sys.path`（[ADR 23](DECISIONS.md)） |

## 2. 分层与依赖方向

```
┌── 入口层 ─────────────────────────────────────────────────────────────┐
│ main.py            GUI 入口：单实例锁 → 语言 → --start-all 分支 → 建窗口 │
│ cli.py + cli_app/  命令行入口与领域命令包：argparse → core.*（不 import tkinter）；schema 装配时不预加载各 manager │
│ core/crash_watchdog.py  自愈守护进程入口（可直接被 spawn 成独立进程）    │
│ core/plugins/keymouse/daemon.py  插件后台记录进程（独立 pythonw 进程）   │
│ phpvm.bat / phpvm.command  双击启动（Windows 用 pythonw，无控制台）      │
│ packaging/build.py + phpvm.iss  构建 .dmg / 安装包                     │
└───────────────────────────────┬───────────────────────────────────────┘
                                │ 单向依赖
┌── 界面层 ui/ ─────────────────┴───────────────────────────────────────┐
│ main_window.py  主窗口壳层（渐变应用栏 + 左侧自绘导航 + 状态栏 + 8s 轮询）│
│ nav.py          左侧竖向分组导航（Canvas 自绘侧栏 / 状态圆点 / 记忆页面）│
│ *_panel.py      各功能页（php / nginx / vhost / redis / mysql / sqlite │
│                 / nginx 日志 / 运行日志 / SSH 管理 / 设置 / 关于）      │
│ dialogs.py · site_wizard.py · download_dialog.py · extension_dialog.py │
│ update_dialog.py · tuning_dialog.py   各类对话框与向导                  │
│ theme.py · tray.py · tray_menu.py · window_utils.py  主题/托盘/窗口原语 │
│ layout.py                             可滚动内容区 / 长文本自动换行     │
│ widgets.py        页面壳原语（app_bar / page_header / toolbar /           │
│                   empty_state / metric_card / hero_banner / status_pill）；│
│                   新面板优先复用，勿硬拼                                   │
│ plugins/*_panel.py  插件面板（由 main_window 按 MANIFEST 延迟导入）      │
└───────────────────────────────┬───────────────────────────────────────┘
                                │ 单向依赖（ui → core，core 绝不反向）
┌── 服务层 core/ ───────────────┴───────────────────────────────────────┐
│ 基础设施：version · app_paths · config · i18n · theme(数据) · run_log   │
│           file_backup · modules · process_utils · net_ssl              │
│ 领域服务：php_manager · php_installer · php_downloader · php_extension │
│           ini_editor · path_manager · nginx_manager · nginx_conf       │
│           vhost_manager · site_service · site_templates · hosts_manager│
│           cert_manager · redis_manager · mysql_manager · sqlite_manager│
│           service_group · autostart · tuning · tool_manager · icon     │
│           health_monitor · crash_watchdog · recover_history · updater  │
│           ssh_store · ssh_manager（paramiko）· ssh_files（SFTP）       │
│ 插件注册表：plugins/（base · settings · <name>/MANIFEST · store · stats）│
└───────────────────────────────┬───────────────────────────────────────┘
                                │ 通过子进程 / 系统 API 操作
┌── 系统层 ─────────────────────┴───────────────────────────────────────┐
│ C:\wnrp\{php*,nginx,Redis*,mysql}  被管理的真实程序（php-cgi / nginx…） │
│ 进程与端口 · Windows 注册表/PATH/事件日志 · hosts 文件 · PATH(PATH 切换)│
└───────────────────────────────────────────────────────────────────────┘
```

**依赖规则（评审时的硬标准）**

- `ui/` 可以 import `core/`；`core/` **不得** import `ui/`，也不得 import `tkinter`。
- `cli.py` 只依赖标准库与 `core/*`；测试（`tests/`）同样只碰 `core/*` + 临时目录。
- 第三方包只允许在 `core/ssh_manager.py`（`paramiko`）和 `core/plugins/rss/parser.py`（`feedparser`）的**函数内**导入，顶层 import 会破坏「缺依赖也能启动」的承诺；打包后的 `vendor/` 由 `main.py` 和 `cli.py` 注入 `sys.path`，macOS 安装包按 CPU 选用 `vendor-arm64` 或 `vendor-x86_64`，源码运行时无需该目录。
- 新增跨平台分支时，优先放进 `process_utils.py` / `path_manager.py` / `autostart.py` /
  `nginx_manager.py` / `app_paths.py` / `theme.py`，不要散落到业务模块。

## 3. 运行时与并发模型

| 角色 | 载体 | 职责 | 约束 |
|---|---|---|---|
| 界面主线程 | Tk 主循环（`ui/main_window.py`） | 绘制与事件分发；每 **8 秒** `_tick()` 触发一轮状态刷新（面板内部自己排队异步执行），崩溃告警约 8 个 tick 查一次；启动后关闭循环 GC，由主线程每 2 秒 `gc.collect()` | 主线程里禁止做阻塞 IO（启停服务、扫描端口一律下沉到 worker）；Tk 对象不得在 worker 线程析构 |
| 面板 worker 线程 | 各 `*_panel.py` / `main_window` 中的 `threading.Thread(daemon=True)` | 启停服务、扫描版本、写配置等耗时动作 | 只允许 `queue.put()`：**worker 里连 `after()` 都不能调**（启动期主线程还没进 `mainloop()`，会抛 `RuntimeError: main thread is not in main loop` 并丢掉首屏结果）；渲染一律由主线程 drain 从队列取 —— 各面板用 `_drain()`，主窗口用 `_post(fn)` + `_drain_ui()`（通用回调队列，见 `main_window.py`） |
| 日志写盘线程 | `core/run_log.py` 单写线程 + `atexit` 冲刷 | 调用方只入内存/队列（零磁盘 IO），批量落盘、超 1MB 轮转 | 队列满即丢弃，日志系统不阻塞业务 |
| 自愈守护进程 | `core/crash_watchdog.py`（被 `spawn()` 以 `pythonw` 拉起） | 与 GUI 生命周期解耦地轮询崩溃事件与进程失联，按防抖/限次策略重启 php-cgi | 用 `crash_watchdog.lock` 单例；关闭自愈开关后守护进程自行退出，不杀进程 |
| 单实例保护 | `main.py` | Windows 命名互斥体 `Global\wnrp_phpvm_singleton_mutex`；posix `/tmp/phpvm_singleton.sock` | 第二实例提示后退出并写一条 warn 日志；「重启」功能用 `PHPVM_RESTART=1` 抢锁 |
| 无界面服务启动 | `main.py --start-all` → `core/service_group.py` | 登录/启动时静默拉起 Nginx / Redis / MySQL / 按范围挑选的 PHP | 不创建窗口、不占单例锁；结果追加到 `autostart_services.log` |
| 插件后台记录进程 | `core/plugins/keymouse/daemon.py`（`pythonw` + `CREATE_NO_WINDOW` 拉起） | Win32 `WH_KEYBOARD_LL` 钩子 → 内存聚合 → 每 2s / 600 事件批量写 SQLite；主窗口退出后继续运行 | 钩子回调零 I/O（只 `deque.append` + `CallNextHookEx`）；`daemon.lock` 排他文件锁 + PID，兼容旧进程的 PID + `daemon.heartbeat` 新鲜度；`stop` 会清掉仍挂在本数据目录 `stats.db` 上的孤儿进程；插件停用后 ≤60s 自行退出；日志写自己的 `daemon.log`，不写共享 `run_log.log` |

> 记日志的接口只有 `run_log.info/ok/warn/error(scope, message)`，`scope` 取值见 `README.md`「运行日志页」。

**drain 契约（评审硬标准）**

worker 只 `queue.put()`，主窗口的 `_post()` 也**只入队、不碰 `after()`**（启动期主循环未进，worker 调 `after()` 会抛 `RuntimeError` 且让队列投递永久失效）。各面板的 drain 循环必须同时满足：

1. **统一使用 `ui/window_utils.py::QueueDrainer`**：面板与对话框不再各自手写 `_start_drain()` / `_drain()`，由 `QueueDrainer` 统一保证幂等启动、逐条异常隔离（写 `run_log.error` 或走 `on_error`，不打断续排）、不可见降频，以及 `<Destroy>` 事件自动 `after_cancel` 防止销毁竞态与 Tcl 回调残留（见 [ADR 36](DECISIONS.md)）。
2. **销毁竞态兜底**：按需一次性轮询（`_poll`）统一用 `window_utils.rearm_poll()` 续排（窗口已销毁时安静返回 `False`）。
3. **挂起幂等**：`QueueDrainer.start()` 内置 `active` 守卫，防止两个常驻循环抢同一队列、互相吞消息。

主窗口的通用回调队列（`_post` + `_drain_ui`）是**常驻自循环**：启动时由主线程挂一次，空闲时 400ms 一趟、忙时 80ms 排空。`tests/test_ui_stability.py` 守护以上契约。

状态栏的整机内存槽位同样遵守该契约：`_tick()` 起 worker 读 `core/system_memory.py`，结果只经 `_post()` 回主线程写 `StringVar`，不新建常驻轮询；`core/resource_monitor.py` 统计的是 phpvm 管理进程的 RSS/CPU，与整机内存是两回事。

**首屏构建契约（评审硬标准，见 [ADR 33](DECISIONS.md)）**

1. **只构造当前页**：主窗口把页面登记为 `ui/nav.py::LazyPage` 容器，真实面板在首次被选中时经 `ensure()` 构造；插件面板同理。遍历页面（`_refresh_panels`、托盘菜单、主题刷新）时先看 `LazyPage.built`，**不要**直接 `getattr(panel, ...)` —— 那会触发 `__getattr__` 转发，把未访问的页面全部建出来。
2. **`__init__` 不碰重活**：`php -v`、读 ini、扫站点、聚合日志、git / HTTP 探测一律 worker + queue。版本列表的 ini 指标先渲染占位（…），再由 `("metrics", …)` 消息回主线程刷行。
3. **启动期预览要等扫描**：`format_php_boot_preview()` 在 `php_mgr.versions` 为空时会同步扫一遍 PHP，所以设置页 / PHP 页在构造阶段只能显示占位文案；`after(1200ms)` 的 `_refresh_nav_states()` 扫完版本后，`_apply_nav_states()` 再补真实名单与导航圆点。

键鼠插件的 `WH_KEYBOARD_LL` 守护进程还有一条专属铁律：钩子回调由系统向**安装钩子的线程**投递消息触发，该线程必须用 `MsgWaitForMultipleObjects` 等待消息，不能用 `time.sleep` 轮询 —— 后者实测给每次按键加约 30ms 排队延迟（输入法组合输入尤其明显），详见 [ADR 15](DECISIONS.md)。

插件不一定要有后台进程：项目启动器的 `MANIFEST` 里 `daemon_script` / `ensure_background`
都是 None，`ensure_backgrounds()` 会跳过它；扫描同样走 worker + queue，不新建常驻进程，
浏览器打开与命令都只经用户点击才执行一次。站点 URL 也只由 vhost 的 `server_name`
生成，不采信 `.phpvm.json` 的 `domains`（安全边界见 [ADR 16](DECISIONS.md)）。

访问日志聚合插件同样没有后台进程：worker 只读 nginx 日志目录里的 access 日志，
结果不进数据库、不写文件；日志只能按**候选文件名**选择，从不接受任意路径
（边界见 [ADR 17](DECISIONS.md)）。

站点巡检插件同样不起后台进程：面板的 `auto_refresh()` 由主窗口 tick 调用，但内部按
**60 秒节流**（探测是真实请求，不能跟 8 秒 tick 同频）。待探测地址只由 vhost 的
`server_name` 生成，只发 `GET /`，不跟随重定向、不带 Cookie、不经系统代理，响应体
最多读 64 KB；HTTPS 证书校验失败（本地自签）降级为不校验并标 `insecure`
（边界见 [ADR 20](DECISIONS.md)）。

Git 工作区插件同样不起后台进程，但会**起子进程**：每个仓库两次
`git` 调用（`status --porcelain=v2 --branch` + `log -1`），4 线程并发、单仓库 6s 超时，
面板同样 60s 节流。命令一律 argv 直传、`--no-optional-locks`、`GIT_TERMINAL_PROMPT=0`，
只读不写、不 fetch（边界见 [ADR 22](DECISIONS.md)）。端口占用、Laravel 队列同样只在刷新时
起只读探测子进程（`lsof` / `ps`），不常驻。

TALL / SPA 四个只读插件（`front_dev` / `pwa_ready` / `laravel_workers` / `spa_pair`）
也不起后台进程。站点清单共用 `core/plugins/vhost_sites.py`：域名仍只来自 vhost
`server_name`，项目根只看文档根及其上一级标志文件，不采信 `.phpvm.json`。
`pwa_ready` 的 GET 路径只能是文档根里实际存在的白名单文件名；`laravel_workers`
只读进程快照；四个面板共用 `ui/plugins/scan_table.py`，首次 `refresh()` 必须在
面板把 `self.shell` 赋完之后调用（边界见 [ADR 55](DECISIONS.md)）。

SSH 管理面板（`ui/ssh_panel.py`）是唯一做**外向网络连接**的页面，同样不起后台进程、
不在刷新路径上探测：`auto_refresh()` 只重读本地数据（`ssh_hosts.json` 与片段），
连接 / 执行由用户显式点击后起一个 daemon 线程，结果经 `queue.Queue` + `rearm_poll()`
回主线程；同一时刻只允许一个动作（`_busy` 期间按钮禁用），避免重复点击堆出并发连接。
`paramiko` 在 `core/ssh_manager.py` 的函数内延迟导入，未安装时面板顶部给安装提示、
CLI 返回 `data.error`，不影响其余页面（边界见 [ADR 23](DECISIONS.md)、[ADR 24](DECISIONS.md)）。

## 4. 运行期状态与落点

| 文件 / 位置 | 内容 | 谁写 | 备注 |
|---|---|---|---|
| `plugins/rss/rss.db` | 订阅、条件请求标记、错误、文章与修订、事件、快照、已了解状态、追踪规则、反馈、收藏、静音规则、专题及可选 FTS5 索引 | `core/plugins/rss/service.py`、`store.py`、`engine.py`、`context.py`、`assist.py`、`ai.py` | 仅实际写入建库；旧版库打开时自动迁移（v5 增加专题，v4 增加静音规则，v3 增加反馈/收藏/FTS5），FTS5 不可用时回退 LIKE；面板可见时按 `interval_minutes` 节流，最多 4 个并发采集任务，逐源事务提交，版本号拦截过期响应；事件归组、简报、自然语言条件和推荐为本地规则，项目依赖仅读授权目录的 `composer.json`，归档仅导出到新 JSON，默认只允许恢复到空库，`--merge` 按 URL/UID/事件键合并用于多端同步，专题包导入按 URL/UID/事件键合并；无守护进程、不自动修改环境；可选 AI 仅在显式调用且配置后联网，密钥只读 `PHPVM_RSS_AI_KEY` |
| `config.json` | 端口映射 `ports` + 设置 `settings`（语言、主题、模块开关、自启动范围…） | `core/config.py` | 包目录可写时就在仓库根；只读安装态自动改用 `~/.phpvm`（`core/app_paths.py`） |
| `php_version_cache.json` | `php -v` 解析结果，按可执行文件 mtime 失效 | `core/php_manager.py` | 运行期缓存，不入库；损坏时忽略并重新探测 |
| `run_log.log` / `.1` | phpvm 自身运行轨迹（启停结果、异常、环境快照） | `core/run_log.py` | 内存保留最近 2000 条；`PHPVM_RUN_LOG=0` 可整体关闭 |
| `recover_history.json` | 自愈决策历史（判定与结果） | `core/recover_history.py` | GUI「崩溃详情 → 自愈历史」可查 |
| `crash_watchdog.json` / `.lock` / `.log` | 守护进程看护清单、单例锁、守护自身日志 | `core/crash_watchdog.py` | 均为运行期文件，不入库 |
| `net_sim.json` / `net_sim.stop` / `net_sim_pf_*.txt` | 弱网模拟的进程、到期时间与系统模式规则快照 | `core/net_sim.py`、`core/net_sim_system.py` | 运行期文件，不入库（ADR 48） |
| `site_guard/` | 隔离文件、隔离索引、最近日志命中地址与封禁列表 | `core/site_guard.py` | 运行期目录，不入库（ADR 49） |
| `autostart_services.log` | 每次 `--start-all` 的逐项结果（含 `php_scope=`） | `main.py` | 排查「登录后服务没起来」的第一现场 |
| `updates/` | 升级包下载缓存（`.part` 原子改名 + SHA-256 校验） | `core/updater.py` | 可从设置页直达 |
| `ssh_hosts.json` / `.bak` | SSH 主机清单（含密码 / 私钥口令） | `core/ssh_store.py` | POSIX `0600`、Windows `icacls` 仅当前用户；**不进 `config.json`、不进备份导出包**（ADR 24） |
| `db_connections.json` / `.bak` | 数据库连接清单（含 MySQL 密码） | `core/db/store.py` | POSIX `0600`；**不进 `config.json`、不进备份导出包与安装包**（ADR 28） |
| `<数据目录>/db_audit/*.jsonl` | 数据库写操作审计（按月追加） | `core/db/audit.py` | POSIX `0600`；写路径必须先追加成功才允许执行；不存密码（ADR 28；读写模式见 ADR 47） |
| `ssh_known_hosts` | 已显式确认的主机指纹（OpenSSH known_hosts 格式） | `core/ssh_manager.py` | 首次连接一律拒绝，用户确认指纹后才写入；`PHPVM_SSH_HOSTS` 可把主机清单指向别处（测试用） |
| `<数据目录>/plugins/keymouse/` | `stats.db`（WAL，日桶 + 分钟桶，守护进程定期 checkpoint）+ `daemon.lock`（排他锁 + PID）/ `daemon.heartbeat` / `daemon.stop` / `paused` / `daemon.log(.1)` | 键鼠统计后台守护进程；面板与 CLI 只读 | 运行期文件，不入库；只落 vkCode 与时间戳，不记录输入内容 / 窗口标题；保留期默认 730 天 |
| `C:\wnrp\{php*,nginx,Redis*,mysql}` | 被管理的真实程序本体 | 用户 / 安装器 | 环境的默认事实来源；根路径可用 `WNRP_ROOT` 覆盖。MySQL 例外：除环境根 `mysql*` 外还会自动探测环境根之外的安装（Windows 服务 bin 路径 / PATH / 常见位置），并可用 `settings.mysql_dirs` 显式指定 |

**强耦合提醒**：`config.json` 的端口 ↔ 各 vhost 的 `fastcgi_pass 127.0.0.1:<端口>` 必须一致，
改端口后要走「一键同步 vhost」（`site sync-port` / 界面自动弹窗），否则站点 502。

## 5. 横切铁律：任何「写外部文件」都必须这样写

```
校验入参 → core/file_backup.backup() 生成 .bak（hosts 用 .phpvm.bak）
        → 最小范围替换（只改目标 server 块 / 目标 ini 行）
        → 校验（nginx -t / php -v 自检 / JSON 解析）
        → 失败：自动还原全部备份并向调用方返回错误（绝不半途而废）
        → 成功：必要时 reload（nginx）或提示重启该版本（php.ini）
```

配套约定：

- **CLI 写操作先 `--dry-run`**，删除类操作要 `--yes`，危险 Redis 命令要 `--force`。
- **提权只用于 hosts**：Windows PowerShell RunAs / macOS osascript，失败即中止并提示。例外：macOS 系统级弱网模拟在用户确认后，用同一授权方式执行本功能生成的整形与恢复命令（ADR 48）。
- **只操作自己的托管块/文件**：hosts 只动 `# >>> phpvm-managed >>>` 块；站点禁用用改名
  `.conf.disabled`，不删文件。
- **界面与日志文案一律 `t()`**；新增文案后跑 `python _i18n_scan.py --report` 补词条。

## 6. 平台差异集中点

| 模块 | 差异内容 |
|---|---|
| `core/process_utils.py` | 进程/端口快照（Win `GetExtendedTcpTable` + `EnumProcesses`；posix `lsof` / `ps`）、开终端、打开路径。posix `ps` 命令行快照兼容 pid 前导空格（ADR 54） |
| `core/net_sim.py` | 站点模式中继的存活探测与结束进程：Windows 走 `process_utils`，不用 `os.kill(pid, 0)` / `os.waitpid` |
| `core/path_manager.py` | 终端 `php` 切换（Win 改用户 PATH 置顶；posix 写 shell rc 的 phpvm 块） |
| `core/autostart.py` | Win 写 `HKCU\...\Run` 与「启动」目录 vbs；mac 写 LaunchAgent plist |
| `core/nginx_manager.py` | Win `-p` 前缀模式 vs brew / 发行版 system 布局；vhost / 日志目录由生效配置推导。非 root 的发行版 `nginx -t` 若仅权限失败且语法已通过，视为通过；非 root 启动因权限失败时说明原因且不提权（ADR 53 / 54） |
| `core/access_hint.py` | 当前用户对路径的读写检查与说明；独立模块，避免 nginx_manager 与 vhost_manager 互相引用（ADR 53 / 54） |
| `core/vhost_manager.py` | 写站点 / 启用目录前检查当前用户可写性；不可写时说明用户、路径与所需写权限，不静默提权（ADR 53） |
| `core/app_paths.py` | 数据目录可写性判定（包目录 → `~/.phpvm`） |
| `core/theme.py` | 系统深浅色探测（注册表 / `defaults` / `gsettings`） |
| `ui/tray.py` | 托盘仅 Windows 实现（macOS/Linux 以 Dock 驻留代替，`_init_tray` 直接返回） |
| `core/plugins/keymouse/collector.py` | 键盘采集：Windows 用 `WH_KEYBOARD_LL`，macOS 用 `CGEventTap`（`listen-only` + `CFRunLoop`，见 [ADR 18](DECISIONS.md)）；Linux 上 `supported()` 返回 False，页面显示「当前平台不支持采集」而非报错 |

## 7. 新增一个功能，落点在哪

| 要做的事 | 落点 |
|---|---|
| 新增一个服务管理器（如 Memcached） | `core/<name>_manager.py`（纯逻辑）+ `ui/<name>_panel.py`（导航页）+ 在 `core/modules.py` 注册可选模块 + `main.py` 按开关实例化 |
| 新增一个 CLI 命令 | `cli_app/cmd_*.py` 内加处理器与 argparse 注册（`cli.py` 只装配）；随后跑 `python3 _docs_cli.py` 重新生成 `docs/CLI.md`（`tests/test_docs.py` 会校验一致性），契约以 `schema --json` 为准 |
| 新增一个设置项 | `core/config.py` 的 `DEFAULT_SETTINGS`（否则 `config set` 会拒绝）+ 界面/自启路径读取 |
| 新增一个桌面集成/写系统文件的能力 | 守 §5 铁律；备份走 `core/file_backup.py` |
| 新增界面文案 | `t()` 包裹 → `python _i18n_scan.py --report` → 补 4 语言词条 |
| 新增第三方依赖 | 写进根目录 `requirements.txt`（构建时 `packaging/build.py::_install_vendor()` 装进安装包 `vendor/`，macOS 再补 `vendor-arm64` / `vendor-x86_64`）→ 只在函数内 import → 缺失时给出 `install_hint()` 文案而不是抛栈；任何涉及凭据的依赖都要重新审 `EXCLUDE_NAMES` |
| 新增单元测试 | `tests/test_<模块>.py`（标准库 unittest，用 `tests/fakes.py` 的临时目录 + 假 nginx，禁止碰真实配置与 hosts） |
| 新增一个内置插件 | `core/plugins/<name>/`（`MANIFEST: PluginSpec` + 逻辑 + 可选 `daemon.py`）+ `ui/plugins/<name>_panel.py`（实现 `auto_refresh()` / `refresh_theme()`）+ `cli_app/cmd_plugins.py` 命令组；`MANIFEST.key` 由 `core/modules.py` 自动并入模块开关，`ui/main_window.py` 自动把插件面板收进 `_refresh_panels()`；新装把新 key 写入 `DEFAULT_SETTINGS["disabled_modules"]`，已有该键的配置不覆盖；后台脚本经 `ensure_backgrounds()` 幂等拉起，改完命令跑 `python3 _docs_cli.py` |

> 架构层的新增/变更（新层、新进程、新运行期文件、新横切约定）必须同步更新本文件；
> 功能落点变化同步更新 [`MODULES.md`](MODULES.md)；流程变化同步更新 [`FLOWS.md`](FLOWS.md)。
