# 功能模块地图

「某个能力在哪、改它要动哪些文件」的查表入口。**架构与约定**见 [`ARCHITECTURE.md`](ARCHITECTURE.md)，
**用户视角的功能说明**见 [`../README.md`](../README.md)。

## 1. 主窗口结构

页面由 `core/modules.py` 的模块开关动态构建，**左侧竖向导航**（`ui/nav.py::SideNav`）按固定分组与顺序排列
（括号为模块 key / 分组来源，`ui/main_window_layout.py::LayoutMixin._build()`）：

```
服务  总览(overview) │ PHP 版本管理(php,刚需) │ Nginx 管理(nginx,刚需) │ Redis 管理(redis) │ MySQL 管理(mysql)
站点  站点映射(vhost,刚需) │ 数据库(db) │ SQLite 数据库(sqlite,新装默认关/已并入数据库)
诊断  Nginx 日志(log) │ 邮件(mail) │ 运行日志(常驻，不受开关影响) │ 访问日志聚合(access_insights) │ 端口占用(port_scan) │ PHP 错误日志(php_errors) │ 证书到期(cert_watch) │ 弱网模拟(net_sim) │ 入侵检测(site_guard) │ 前端开发态(front_dev) │ PWA 就绪(pwa_ready) │ Laravel 队列(laravel_workers) │ SPA 接口配对(spa_pair)
其他  SSH 管理(ssh) │ 键鼠统计(keymouse) │ 项目启动器(project_launcher) │ 站点巡检(site_health) │ Git 工作区(git_status) │ 设置(settings) │ 关于(about)
```

- 顶部：菜单栏（外观 / 语言 / 帮助）、应用栏（`ui/widgets.py::AppBar` 自绘渐变底，产品名 / 根目录 /
  cmd php 状态与切换按钮）、状态栏（就绪消息 + 整机内存槽位 + 更新提示 + 崩溃告警）。
- 左侧导航是 `Canvas` 自绘的圆角浮动侧栏（`ui/nav.py::SideNav`：分组标题 + 矢量图标 + 选中胶囊 + 状态圆点），
  不再使用 `Treeview`；主题切换由 `refresh_theme()` 按调色板角色重绘。macOS + Tk 9 启用透明标题栏
  （`-stylemask` `fullsizecontent`，须在 `geometry()` 前设置），Windows / Linux 保留原生标题栏。
- 页面壳：各功能页与诊断类插件页优先用 `ui/widgets.py`（`page_header` / `toolbar` / `empty_state` / `metric_card`）；
  总览顶部为 `hero_banner`（欢迎标题 + 矢量显示器插画 + 带光晕的圆形「全部启动」按钮）。
  全局快捷键 `Cmd/Ctrl+R` 刷新当前页，`Cmd/Ctrl+1/2/3` 跳转总览 / PHP / 站点（输入框聚焦时不抢键）。
- 分组定义在 `core/modules.py::GROUPS`（服务 / 站点 / 诊断 / 其他）；内置模块的归属写在 `_BUILTIN` 的
  `group` 字段，插件用 `PluginSpec.nav_group` 声明（默认 `other`）。页面按分组归位、组内保持登记顺序。
- 插件页在 `_build()` 末尾按 `plugins.enabled_specs(config)` 动态追加，面板经 `importlib` 从 `ui/plugins/`
  延迟导入；单个插件导入失败只记 warn 并跳过该导航项。
- 切页只 `pack` 当前页、其余 `pack_forget()`：`_panel_visible()` 依赖的 `winfo_ismapped()` 语义与旧页签一致，
  不可见页的自动刷新照旧暂停。
- 当前页面记在 `settings.last_page`，重启回到上次停留页；该页已停用（模块/插件被关）时回落第一页。
- 服务状态圆点（PHP / Nginx / Redis / MySQL）：`MainWindow._refresh_nav_states()` 在 worker 线程探测、主线程
  写 UI，复用 `_tick()` 的 4 轮降频（≈32s）；状态未变化不重绘。
- 托盘（Windows）：动态菜单 —— 一键启停整套服务、Nginx 子菜单、各 PHP 版本、Redis 子菜单、显示/隐藏/退出。
- 导航构建在 `ui/main_window_layout.py::LayoutMixin._build()`；「设置」页独立为 `ui/settings_panel.py::SettingsPanel`（Notebook：「功能模块」两列勾选 / 「常规」左右两列：自启·主题·更新·服务编排·备份·Adminer），「关于」页独立为 `ui/about_panel.py::AboutPanel`（产品说明与环境信息），托盘动态菜单构建独立为 `ui/tray_menu.py::build_tray_menu`。设置紧挨关于之前，页内用页签拆开以避免整页纵向滚动。

## 2. 能力 → 落点对照表

| 能力 | UI 入口 | core 落点 | 持久化 / 副作用 | 关键约束 |
|---|---|---|---|---|
| 讯脉 · RSS（`rss`） | `ui/plugins/rss_panel.py` | `core/plugins/rss/service.py`、`store.py`、`engine.py`、`context.py`、`assist.py`、`ai.py`、`fetcher.py`、`parser.py`、`opml.py` | `plugins/rss/rss.db`、用户选择的新 OPML / JSON 归档或专题包文件 | 仅刷新联网；事件归组、增量快照、条件追踪、时间预算、反馈排序、FTS5 搜索、收藏、本地简报、静音规则、专题与只读项目依赖关联均在本地计算；归档只写新 JSON 且只导入空库，专题包按 URL/UID/事件键合并；可选 AI 默认关闭，仅显式调用时联网；无守护进程，不自动修改环境 |
| PHP 版本扫描与启停 | `ui/php_panel.py` | `php_manager.py`、`process_utils.py` | `config.json → ports` | 按端口 + PID + 命令行三重校验，不误杀其它版本；posix 下按 `settings.php_workers`（默认 4）注入 `PHP_FCGI_CHILDREN` fork 多个 worker、同端口并发处理，停止时按轮清理被补 fork 的进程（ADR 41）；Windows 版 php-cgi 不能 fork，恒为单进程 |
| php.ini 查看 / 编辑 / 初始化 | `ui/php_panel.py`、`ui/dialogs.py` | `ini_editor.py`、`php_manager.ini_target/init_ini` | `<版本目录>/php.ini` + `.bak` | CLI 与 FastCGI 共用同一份 `php.ini`（`php-web.ini` 已废弃） |
| PHP 扩展启停 / 在线安装 | `ui/extension_dialog.py` | `php_extension.py`、`php_downloader.py` | ini 写回 + `.bak` | PECL / xdebug.org 按「主版本 + NTS/TS + 编译器 + 架构」匹配；下载复用 `php_downloader`（并行分块 / 断点续传 / 有界重试），对话框有进度条 + 速度，关闭窗口即中断下载。Debian/Ubuntu 列出 `mods-available` 与 `conf.d` 启用状态，不改发行版 mods（ADR 54） |
| PHP 更新内容（官方 ChangeLog） | `ui/download_dialog.py`（列表下方「更新内容」区）· CLI `php changelog` | `php_changelog.py`（复用 `php_downloader.http_get`） | 只读联网，主版本页进程内缓存 1 小时，不落盘 | 解析 php.net `ChangeLog-<主版本>.php`：「可更新」显示 本机版本（不含）→ 最新版（含）的累计变更，其它显示该版本说明；统计含 CVE/GHSA 的安全修复数；页面改版解析出 0 个版本时报错而不是显示「无更新」，并保留「官方完整日志」浏览器入口 |
| 下载安装新版 PHP | `ui/download_dialog.py` | `php_installer.py`、`php_downloader.py` | 新版本目录 + `config.ports` | SHA-256 校验、防穿越解压、端口按 `9000+版本号` 推导；下载走多连接分块并行（服务器支持 Range 时自动启用，单流兜底），分片与单流均断点续传；目标已是 PHP 版本目录时**版本内升级**：整体替换文件、保留用户 `php.ini`、运行中拒绝；落盘失败或新版运行验证失败（`php -v` 失败 / 启动期扩展加载失败）**自动回滚**到旧版本，旧版模块清单缺失只给警告（`php_installer.probe_runtime`） |
| 终端 `php` 版本切换 | 主窗口顶部下拉 / 对话框 | `path_manager.py` | Win 用户 PATH / posix shell rc | 仅影响新开的终端窗口 |
| 版本自检 | `ui/dialogs.py` | `health_monitor.py` | — | 3 项：版本解析 / 关键扩展 / 配置加载。发行版 PHP-FPM 的配置加载走同系列 CLI `php -c`，不用 `php-fpm -r`（ADR 54） |
| Nginx 启停 / 重载 / 配置检查 | `ui/nginx_panel.py` | `nginx_manager.py`、`nginx_conf.py` | nginx 进程；改 `nginx.conf` 前 `.bak` | 改配置后必须 `nginx -t` 通过才 reload，失败回滚。非 root 跑发行版 nginx 时，若语法已通过且 emerg 全是权限不足，视为检查通过（ADR 53） |
| 站点映射 / 端口同步 / include 检测 | `ui/vhost_panel.py` | `vhost_manager.py` | `vhost/*.conf` + `.bak` | 只改目标 `server` 块；端口与 `config.ports` 强耦合 |
| 站点搜索过滤 / 行操作扩展 | `ui/vhost_panel.py` | — | 只读（终端 / 复制 / 体检均不改配置） | 顶部搜索框实时过滤（域名 / root / 文件 / PHP / 端口 / 说明）；右键补「在终端打开、复制域名 / URL、体检此站点」 |
| 既有站点一键 HTTPS | `ui/vhost_panel.py` 右键 / `site secure`（`unsecure`） | `site_service.secure_site/unsecure_site`、`site_templates.apply_https`、`cert_manager.py` | vhost（`.bak`）+ `<nginx>/SSL/` 证书 | 追加 / 移除 443 server 块，保留原站点规则；`nginx -t` 失败回滚 |
| 一键体检 / 502 诊断 | `ui/vhost_panel.py` 的「一键体检」按钮 / `diag` | `diag.py` | 只读（必要时调用 start / ensure_include，均自带备份 + nginx -t 回滚） | 串联 vhost/php/nginx/hosts 只读检查；修复动作复用既有 manager |
| 站点与应用日志聚合 | `ui/nginx_log_panel.py`（升级为「日志」页）/ `logs` | `log_sources.py` | 只读（不改任何文件；`settings.log_last_source` 记忆上次来源） | 按「来源」（Nginx / PHP / 站点）推导候选日志，复用既有增量读 + 着色 + 过滤 |
| 首页总览仪表盘 | `ui/overview_panel.py` / `overview` | `overview.build_dashboard`（`build_overview` 仍供 CLI） | 只读（聚合各 manager 状态，不新增轮询/进程；模块可停用） | 服务状态卡（内嵌每服务内存/CPU 占用，F12）+ 站点告警（未映射 hosts / 端口未映射）+ 最近崩溃/运行日志；一键全部启动/停止/体检全部；8s 心跳里状态探测与资源画像共用一轮 `resolve`/`get_status` |
| 轻量资源监控（CPU / 内存） | `monitor` / 总览面板「服务状态」行内 | `resource_monitor.py` | 只读（不引 psutil；posix 走 `ps` 一次快照 + TTL 缓存，Windows 走 ctypes 取 RSS/CPU 时间） | 按服务聚合 phpvm 管理的 nginx / 各 PHP 版本 / Redis / MySQL 进程的 RSS 与 CPU%；CLI `monitor snapshot` 输出机器可读快照，GUI 在总览行内展示并合计；**Windows 服务进程**（mysqld 等以 SYSTEM 运行、非提权 `OpenProcess` 一律拒绝）自动改用 `NtQuerySystemInformation` 系统级快照补 RSS/CPU，不再恒显示「— / 未知」 |
| 环境备份与迁移 | `ui/main_window.py` 设置页 / `backup` | `backup_bundle.py` | 导出 zip；恢复时改前 `.bak` | 只打包配置（config.json / vhost / nginx.conf / php.ini）；恢复后 `nginx -t` 失败整体回滚；不含数据库数据 |
| 邮件捕获（.eml） | `ui/mail_panel.py` / `mail` | `mail_catcher.py`、`mail_sink.py` | php.ini（`.bak`）+ `<数据目录>/mail/*.eml` | 两种落地方式同一目录：Unix 用 `sendmail_path` POSIX 垫片；Windows 把 `SMTP`/`smtp_port`/`sendmail_from` 指向内置 sink（`mail_sink.py`，127.0.0.1:1025，随 phpvm 运行）；关闭时还原用户原值 |
| 项目级配置 `.phpvm.json` | `ui/vhost_panel.py` 右键 / `project` | `project_config.py` | vhost（`.bak`）+ hosts + 服务进程 | `apply` 按配置对齐：切站点 PHP 端口 / 写 hosts / 启服务；不改项目业务代码；用 JSON 避免 YAML 依赖 |
| Adminer 数据库 GUI | `ui/main_window.py` 设置页 / `adminer` | `adminer.py` | `<数据目录>/adminer/index.php` + 站点配置 | 下载单文件 Adminer 并托管为 `adminer.test`；离线可「用户自备」；写库能力仅限本地开发 |
| 新建站点向导 / HTTPS 证书 | `ui/site_wizard.py` | `site_service.py`、`site_templates.py`、`cert_manager.py` | vhost + hosts + 证书文件 | 5 步编排，任一步失败可整体回滚 |
| hosts 写入 / 移除 / 还原 | `ui/vhost_panel.py` 按钮、向导 | `hosts_manager.py` | 系统 hosts + `hosts.phpvm.bak` | 只动 `# >>> phpvm-managed >>>` 块；写入需提权 |
| Redis 多实例管理 | `ui/redis_panel.py` | `redis_manager.py` | redis 进程 / 日志 | 发现范围：WNRP `Redis*`、Homebrew keg，以及 posix 上 PATH / 常见路径的发行版 `redis-server`（ADR 53）；危险命令需二次确认 |
| MySQL 实例管理 | `ui/mysql_panel.py` | `mysql_manager.py` | Windows 服务 / 进程 | 实例发现：环境根 `mysql*` + 自动探测（Windows 服务 bin 路径 / PATH / 常见安装位置）+ `settings.mysql_dirs` 显式指定，`bin` 目录自动上溯；服务模式启停需管理员，非管理员时禁用并提示；「刷新状态」会重新发现实例 |
| 数据库连接与只读浏览 / 读写（MySQL / SQLite） | `ui/db_panel.py`（行编辑、写确认）、`ui/db_editor.py`（读写徽标）/ `db` 命令组（`write sql`、`row update/delete`） | `core/db/`（`store`、`audit`、`mysql_cli`、`sqlite_file`、`sql_guard`、`writes`、`facade`） | `db_connections.json`（凭据，0600）+ `<数据目录>/db_audit/*.jsonl` | 连接 CRUD（面板对话框 / CLI `--password-stdin`）；只读：库 / 表 / 列 / 筛选分页 / 受控自由 SQL / 审计浏览；读写模式按连接开启（`access_mode`，默认 `readonly`，ADR 47）：写入只经 `facade._run_write`，先写审计再执行，DML only、无 DDL；凭据与审计不进备份包（ADR 28）；模块 key=`db`，站点组 |
| SQLite 只读查询 | `ui/sqlite_panel.py` | `sqlite_manager.py` | `settings.sqlite_last_db` | 只读（mode=ro + query_only + 关键字白名单）；统一浏览亦可走 `db` 面板 / 命令组（ADR 28） |
| Nginx 日志查看 | `ui/nginx_log_panel.py` | `nginx_manager.py`（日志目录推导） | — | 增量 tail + 自动跟随 |
| 运行日志 | `ui/run_log_panel.py` | `run_log.py` | `run_log.log(.1)` | 内存 2000 条 / 单文件 1MB 轮转 |
| 整套服务一键启停 | 设置页按钮、托盘菜单、总览 | `service_group.py` | 各服务进程 | 顺序：启动 PHP→Redis→MySQL→Nginx，停止反向 |
| 自动启动的 PHP 范围 | 设置页「自动启动服务的 PHP 版本」 | `service_group.php_targets()` | `settings.autostart_php_scope` | `newest`(默认)/`used`/`active`/`custom`/`all`；手动「全部启动」与停止始终覆盖全部 |
| 逐个版本的开机自启勾选 | PHP 页「开机自启」列（点击切换） | `php_panel._toggle_autostart()` → `service_group.set_autostart_versions()` | `settings.autostart_php_versions` | 仅 `custom` 策略下生效；勾选/取消会自动把策略切到 `custom` |
| 开机自启 phpvm / 服务 | 设置页 | `autostart.py`、`main.py --start-all` | Win Run 项 + 启动目录 vbs / mac LaunchAgent | 服务启动范围同上；日志 `autostart_services.log` |
| 崩溃检测与自愈 | 状态栏告警 + 崩溃详情对话框 | `health_monitor.py`、`crash_watchdog.py`、`recover_history.py` | `recover_history.json`、`crash_watchdog.*` | 自愈默认关闭；防抖 + 每小时限次 + 手动停止宽限期；守护启动首轮按开机自启范围裁剪看护列表（见 `_prune_watch_for_boot`） |
| 开发环境配置推荐 | `ui/tuning_dialog.py` | `tuning.py`、`nginx_conf.py` | php.ini / nginx.conf + `.bak` | 按硬件分档出建议，逐条勾选后写入，`nginx -t` 失败回滚 |
| 外部工具（Composer） | `ui/php_panel.py` | `tool_manager.py` | — | 以所选 PHP 版本运行（临时前置 PATH） |
| 软件更新 | `ui/update_dialog.py` + 状态栏 | `updater.py`、`version.py`、`app_paths.py` | `updates/` 缓存 | 检查 GitHub Releases → SHA-256 校验 → 替换后重启 |
| 模块开关 | 设置页「功能模块」 | `modules.py` | `settings.disabled_modules` | 刚需：PHP / Nginx / 站点映射；停用后**重启**才不加载 |
| 界面语言 / 外观主题 | 菜单栏 + 设置页 | `i18n.py`、`core/theme.py`、`ui/theme.py` | `settings.lang` / `settings.theme` | 语言重启生效；主题立即生效（走各面板 `refresh_theme()`） |
| 托盘 | `ui/tray.py`（Windows） | `icon.py` | `phpvm.ico`（生成） | 最小化即隐藏到托盘；关闭框提供「重启」 |
| CLI（AI / 脚本通道） | `cli.py` | 全部 `core/*` | 同 GUI（共用 config.json） | 不 import tkinter；写操作支持 `--dry-run` |
| MCP 服务（只读工具） | `cli.py mcp serve` | `core/mcp.py`（JSON-RPC 协议与工具注册）、`cli_app/cmd_ai.py`（工具表与 argv 翻译） | 无（stdio，不落盘） | 只暴露只读查询（env / sites / site / diagnose / health / access logs / config get）；工具 = 一条 argv 复用 CLI 处理器，输出与 `--json` 一致；stdout 仅协议消息、日志只写 stderr；无后台进程（ADR 42） |
| 打包与发布 | `packaging/build.py`、`packaging/phpvm.iss` | `.github/workflows/release.yml` | `dist/` | 打 tag 自动构建双平台并发布 Release |
| 状态栏整机内存槽位 | 主窗口底部状态栏（`ui/main_window_monitor.py::MonitorMixin._refresh_memory()`） | `core/system_memory.py` | 只读（不写文件、不缓存进程状态） | Windows `GlobalMemoryStatusEx` / Linux `/proc/meminfo` / macOS `sysctl`+`vm_stat`；每 8s 由 worker 采集、只经 `_post()` 回主线程写 `StringVar`；取不到显示「内存 —」而非报错；与 `core/resource_monitor.py` 的「phpvm 管理进程 RSS/CPU」不是一回事 |
| 插件框架（发现 / 开关 / 设置 / 后台拉起） | 设置页「功能模块」（自动并入） | `core/plugins/__init__.py`、`base.py`、`settings.py`、`core/modules.py` | `settings.disabled_modules`、`settings.plugin_settings` | 内置目录只声明 `MANIFEST: PluginSpec`，`pkgutil` + `importlib` 发现；单插件导入失败只 warn、不阻断启动；设置页与启动快照无需各写一遍枚举 |
| 键鼠统计（今日 / 本周 / 本月 / 本年 / 全部） | `ui/plugins/keymouse_panel.py` / `plugin`、`keymouse` 命令组 | `core/plugins/keymouse/`（`collector`、`store`、`stats`、`daemon`、`keymap`） | `<数据目录>/plugins/keymouse/stats.db` + `daemon.*` / `paused` | 独立守护进程写库，GUI / CLI 只读 `mode=ro`；Windows / macOS 采集（macOS 需「输入监控」授权）；只落 vkCode + 时间戳；单例靠 `daemon.lock` 排他文件锁，停止时清掉同库孤儿进程；插件停用后守护进程 ≤60s 自行退出 |
| 项目启动器（本地项目 → 站点 / 命令 / 编辑器 → 浏览器、终端或 IDE） | `ui/plugins/project_launcher_panel.py` / `launcher` 命令组 | `core/plugins/project_launcher/`（`projects`、`commands`、`editor`）、`core/process_utils.py::open_terminal()` | `settings.plugin_settings.project_launcher.www_dir` / `custom_commands` / `editor` / `recent` / `recent_first` | 只读扫描 `www_dir`（默认 `<WNRP_ROOT>/www`，可在面板或 `launcher set-www` 改）+ vhost root 并去重；站点 URL 只由 vhost 的 `server_name` 生成（`launcher browse` / 面板按钮、双击、右键），命令只来自内置白名单或用户手动添加，编辑器只来自内置探测或用户模板且按 argv 启动（不拼 shell），**绝不读 `.phpvm.json` 当命令或 URL 来源**（ADR 16 / ADR 19）；无后台进程、无自动执行 |
| 访问日志聚合（access.log → 状态码 / 热门路径 / 错误请求） | `ui/plugins/access_insights_panel.py` / `insights` 命令组 | `core/plugins/access_insights/aggregate.py` | 无（不落库、不写任何文件） | 只读 nginx 自身日志目录里的 `*access*.log`（含轮转），文件名只能从候选列表里选、`realpath` 前缀校验；解析失败的行计入 `skipped`；**不读项目内任何文件**；无后台进程、无自动执行（ADR 17） |
| 站点巡检（vhost 域名 → 状态码 / 耗时 / 证书剩余天数） | `ui/plugins/site_health_panel.py` / `health` 命令组 | `core/plugins/site_health/probe.py` | 无（不落库、不写任何文件） | 待探测地址只由 nginx vhost 的 `server_name` 生成（泛解析 / `_` / 非法域名 / 禁用站点跳过），只发 `GET /`、**不跟随重定向**、不带 Cookie、**不经系统代理**（`http.client` 直连），响应体最多读 64 KB；HTTPS 证书校验失败（本地自签）降级不校验并标 `insecure`；无后台进程；面板自动刷新按 60s 节流（ADR 20） |
| Git 工作区（本地项目 → 分支 / 未提交 / 领先落后 / 最近提交） | `ui/plugins/git_status_panel.py` / `repos` 命令组 | `core/plugins/git_status/repos.py` | 无（不 fetch / pull / commit，不写任何文件） | 只跑 `git status --porcelain=v2 --branch` 与 `git log -1`，argv 调用不经 shell，`--no-optional-locks` + `GIT_TERMINAL_PROMPT=0` 保证不写 index、不等凭据；仓库来源复用项目启动器的发现口径（www 一层 + vhost root）并补环境根下含 `.git` 的目录，不递归磁盘；`ThreadPoolExecutor` 4 线程、单仓库 6s 超时；无后台进程；面板自动刷新按 60s 节流（ADR 22） |
| 站点资源配额（软限制：带宽 / 请求速率 / 并发 / 上传 / PHP 参数） | `cli.py site quota-set/get/clear/list`（建站 `--rate-limit` 等参数） | `core/site_quotas.py`（字段校验与持久化）、`core/site_templates.py::inject_quota`（就地注入 vhost）、`core/nginx_conf.py::ensure_directive_line`（http zone 多值共存）、`core/site_service.py::apply_quota`（备份 → 写入 → `nginx -t` → 回滚 / 重载） | `config.json → settings.site_quotas`（须在 `DEFAULT_SETTINGS` 登记，否则重启丢失） | 只做 nginx 侧软限制：vhost 带起止标记注入（幂等、保留手改），`limit_req_zone` / `limit_conn_zone` 一站点一行，PHP 参数走 `fastcgi_param PHP_VALUE`；**不是** cgroup / 磁盘硬配额，不装 agent、不提权（ADR 29） |
| 磁盘配额 P2a（只读探测 / 用量） | `cli.py site quota-disk-probe` / `quota-disk-status` | `core/disk_quota.py`（默认 off / `sudo -n` 调 helper 的只读子命令）、`tools/phpvm_quota_helper.py` 的 `disk-probe`（`findmnt` 单调用取 FSTYPE/TARGET/OPTIONS）/ `disk-show`（`xfs_quota report` 或 `repquota`），docroot 白名单校验 | `settings.disk_quota_backend`（off/project）、`settings.disk_quota_root`（默认 /www） | **只读**：不 chattr、不 setquota、不改 `/etc/projid`、不碰 fstab；不支持时明确给原因；P2b 的实际设置未做（ADR 32） |
| cgroup v2 硬限制（可选，CPUQuota / MemoryMax） | `cli.py site quota-set --cpu-quota/--memory-max`、`site quota-hard-status`（只读） | `core/quota_hard.py`（默认 soft / 检测 cgroup v2 / `sudo -n` 调 helper）、`tools/phpvm_quota_helper.py`（极窄独立脚本：白名单 unit + 固定子命令，只调 `systemctl set-property`） | `settings.quota_backend`（soft/hard）、`settings.quota_helper`、`settings.quota_units`（站点 → unit 显式映射）；字段并入 `settings.site_quotas` | **默认 soft**；切 hard 需运维自装 helper + sudoers 放行（见 helper 头部说明），phpvm 不创建 unit、不 sudo 交互、不改 sudoers；硬限制失败只报告不回滚软限制；磁盘 / 带宽硬限制不做（ADR 31） |
| Linux systemd 服务后端（发行版已装 nginx/php-fpm/redis/mysql 单元） | `cli.py services systemd-status`（只读）；`config set settings.service_backend\|service_units` | `core/systemd_service.py`（探测 / 单元解析 / systemctl 生命周期 / 不提权）、四个 manager 生命周期方法首部委托（`nginx_manager` / `php_manager` / `redis_manager` / `mysql_manager`） | `settings.service_backend`（auto/native/systemd）与 `settings.service_units`（单元名覆盖）；须在 `DEFAULT_SETTINGS` 登记 | 只在 Linux + systemd + 探测到单元时生效，Windows / 开发机走原进程直管；不打包 unit、不 sudo，权限不足如实报错并提示 root/polkit；PHP 按版本短名推导 `php8.2-fpm.service` 再回退通用单元；系统包 nginx 从 PATH + `nginx -V` 定位（ADR 30 / 43） |
| Linux 发行版站点布局 + 系统 PHP-FPM | `env --json`（`nginx.layout` / `php[].backend` / `socket`）；`site create` / `site php`；`config set settings.nginx_site_layout` | `core/nginx_layout.py`（sites-enabled / conf.d / vhost 探测与 symlink 启停）、`nginx_manager.layout`、`access_hint.py` 读写权限说明、`vhost_manager` 写站点与 include 判定、`php_manager` 扫 `/usr/sbin/php-fpm*`、`site_templates.fastcgi_pass` 支持 `unix:` | `settings.nginx_site_layout`（auto / vhost / sites-enabled / conf.d） | 仅 system 模式自动探测；Debian 写 sites-available + symlink 启用；**不改发行版 nginx.conf**；FPM 建站走 unix socket；无 systemd 时按 php-fpm 进程判断是否在跑；写站点目录前检查当前用户可写性，缺权限时说明用户、路径与所需写权限，不静默提权（ADR 43 / 53 / 54）；不做防火墙/FTP/cron/宝塔式面板 |
| 每站点 PHP-FPM pool 文件 | `cli.py site pool-status/get/set/clear` | `core/fpm_pool.py`（渲染 / 写 pool.d / 切 fastcgi / 登记表） | `settings.fpm_pool_backend`（off/file）、`fpm_pool_dir`、`fpm_pool_socket_dir`、`fpm_pool_user`/`group`、`site_fpm_pools` | 默认 off；**不创建 unit、不 sudo**；写前检查 pool 目录可写性并 `.bak`，成功后尽量 reload php-fpm；写操作先 `--dry-run`，目录不可写时 dry-run 仍成功并警告（ADR 44 / 53） |
| 托管本地证书续签 | `cli.py certs renew <domain> --yes` | `core/cert_manager.renew_site_cert`（只允许 `ssl_dir()` 路径） | 无新设置项 | 不接 ACME；`certs list` 仍只读（ADR 27 / 44） |
| SSH 管理（主机清单 → 连接测试 / 交互式终端 / 命令片段远端执行 / SFTP 文件） | `ui/ssh_panel.py`（Notebook：命令片段 + 远端文件；子页 `ui/ssh_files_pane.py`）/ `ssh` 命令组 | `core/ssh_store.py`（主机与片段持久化）、`core/ssh_manager.py`（paramiko 传输 + `open_sftp`）、`core/ssh_files.py`（SFTP 浏览与受控写入）、`core/ssh_overview.py`（只读系统概览） | `ssh_hosts.json`（凭据，权限收紧）+ `ssh_known_hosts`（显式确认过的指纹）+ `config.json → settings.ssh_snippets`（片段） | 凭据不进 `config.json`、不进备份导出包与安装包；**保存只做本地字段校验、不要求连通**；首次连接须确认指纹；密码不进命令行；远端执行 / 文件写操作需确认；面板 `auto_refresh` 只重载本地清单、**不自动连 SFTP**；远端文件页共用主机与指纹 UX，调用同一套 `ssh_files`（ADR 23 / 24 / 45） |
| 端口占用（TCP 监听端口 → 归属 / PID / 地址） | `ui/plugins/port_scan_panel.py` / `ports` 命令组 | `core/plugins/port_scan/scan.py` | 无（不落库、不写任何文件） | 只跑 `netstat -ano -p TCP`（Windows，另加一次 `tasklist /FO CSV /NH` 取进程名）或 `lsof -nP -iTCP -sTCP:LISTEN -F pcn`；归属只按**可执行文件名**推断、不读进程路径；同端口多进程按 `(port, pid)` 合并地址，冲突只在**进程名不同**时判定（nginx / php-cgi 多 worker 不报冲突）；**不杀进程**，双击只复制端口号；命令缺失 / 超时归一为 `no_tool` / `timeout`；无后台进程、自动刷新按 60s 节流（ADR 25） |
| PHP 错误日志（error_log / 站点日志 → 级别与消息聚合） | `ui/plugins/php_errors_panel.py` / `errors` 命令组 | `core/plugins/php_errors/aggregate.py` | 无（不落库、不写任何文件） | 只读各版本 `php.ini` 的 `error_log` 与站点 `storage/logs`、`runtime/logs`、`logs` 下的 `*.log`；每文件只读尾部 256 KB、全局最多 40 个（按 mtime 倒序）、不递归子目录、不跟随符号链接；聚合键归一化数字与绝对路径（否则带行号的报错聚不起来）；**不写文件、不清理日志**，双击用系统默认程序打开；无后台进程、自动刷新按 60s 节流（ADR 26） |
| 入侵检测（可疑文件 / 日志特征 / 隔离与封禁） | `ui/plugins/site_guard_panel.py` / `guard` 命令组 | `core/site_guard.py` | 数据目录 `site_guard/`（隔离文件、最近命中地址、封禁列表） | 扫描根只来自 vhost `root`；扫描和日志检查只读。隔离、恢复、删除和封禁需确认，CLI 需 `--yes`，并支持 `--dry-run`。封禁写入受管 nginx 片段，`nginx -t` 失败则回滚（ADR 49） |
| 弱网模拟（低带宽 / 高延迟 / 丢包） | `ui/plugins/net_sim_panel.py` / `netsim` 命令组 | `core/net_sim.py`（站点模式 TCP 中继）、`core/net_sim_system.py`（系统模式整形与恢复） | 运行期 `net_sim.json`；上次选择写入 `settings.plugin_settings.net_sim` | 默认站点模式只监听 `127.0.0.1`，域名只来自 vhost；站点模式丢包为延迟近似。系统模式须确认（CLI `--yes`），默认 600 秒、最长 3600 秒，到期自动恢复；Windows 不支持系统模式。站点模式在 Windows 上用 `process_utils` 探测和结束中继进程（ADR 48） |
| 证书到期（vhost `ssl_certificate` → 剩余天数 / 分级） | `ui/plugins/cert_watch_panel.py` / `certs` 命令组 | `core/plugins/cert_watch/watch.py` | 无（不落库、不写任何文件） | 只读 vhost 的 `ssl_certificate`（`$变量`跳过、相对路径按配置文件目录解析），用**系统 `openssl x509`** 取 `enddate` / `subject` / `issuer`；不联网、不续期、不内置 OpenSSL、找不到 openssl 报 `no_tool`；时间判断用 UTC 时间戳 + `strptime('%b %d %Y %H:%M:%S')`（显式处理双空格日期），不受 locale 影响；分级「已过期 / 7 天内 / 30 天内 / 正常」；双击只打开证书所在目录；无后台进程、自动刷新按 300s 节流（ADR 27） |
| 前端开发态（Vite 热更新 / 已构建 / 产物缺失） | `ui/plugins/front_dev_panel.py` / `front` 命令组；表格壳 `ui/plugins/scan_table.py` | `core/plugins/front_dev/scan.py`、`core/plugins/vhost_sites.py` | 无（不落库、不写任何文件） | 只读 `public/hot`、Vite / Mix 清单和本机回环端口；`hot` 内容只用来解析端口，不把其中的 URL 交给浏览器；不启动 npm / Vite。面板首次刷新必须在 `self.shell` 赋值之后（ADR 55） |
| PWA 就绪（manifest / Service Worker / 缓存头） | `ui/plugins/pwa_ready_panel.py` / `pwa` 命令组；表格壳 `ui/plugins/scan_table.py` | `core/plugins/pwa_ready/scan.py`、`core/plugins/vhost_sites.py` | 无（不落库、不写任何文件） | 域名只来自 vhost；路径只来自文档根里实际存在的白名单文件名；只发 GET、不跟随重定向、不走系统代理（ADR 55） |
| Laravel 队列（queue / schedule / horizon 进程） | `ui/plugins/laravel_workers_panel.py` / `workers` 命令组；表格壳 `ui/plugins/scan_table.py` | `core/plugins/laravel_workers/scan.py`、`core/plugins/vhost_sites.py` | 无（不落库、不写任何文件） | 只读进程快照，按工作目录或命令行里的项目路径挂到带 `artisan` 的站点；不启动、不停止进程，不读 `.env`（ADR 55） |
| SPA 接口配对（静态前端 ↔ Laravel `/api`） | `ui/plugins/spa_pair_panel.py` / `spa` 命令组；表格壳 `ui/plugins/scan_table.py` | `core/plugins/spa_pair/scan.py`、`core/plugins/vhost_sites.py` | 无（不落库、不写任何文件） | 只读 vhost 文本与站点目录；同项目、路径包含或 `www.` / `api.` 域名才配对；不改 vhost（ADR 55） |

> 跨模块约定：`core/*` 的全部 HTTPS 请求（PHP 版本/扩展列表、PHP 与 Adminer 下载、软件更新）
> 统一经 `core/net_ssl.py::ssl_context()` 取 SSL 上下文 —— 系统默认根 + 仓库内置
> `core/cacert.pem`（Mozilla CA 集，certifi / MPL-2.0），用于规避 Windows 证书库里
> 已过期的交叉签名根（如 DST Root CA X3）；证书校验与主机名校验始终开启。
> 详见 [`ARCHITECTURE.md`](ARCHITECTURE.md)。

## 3. 模块开关实际影响

`core/modules.py` 是唯一注册表（`key / name / required`）：

| key | 名称 | 刚需 | 停用后的效果 |
|---|---|---|---|
| `php` | PHP 版本管理 | ✅ | 不可停用 |
| `nginx` | Nginx 管理 | ✅ | 不可停用 |
| `vhost` | 站点映射 | ✅ | 不可停用 |
| `redis` | Redis 管理 | ❌ | 不建导航项、不实例化 `RedisManager`、不导入该模块代码 |
| `mysql` | MySQL 管理 | ❌ | 同上 |
| `db` | 数据库 | ❌ | 不建导航项、不实例化 `DbPanel`；已保存连接与审计文件保留，`db` 命令组仍可用 |
| `sqlite` | SQLite 数据库（legacy） | ❌ | 自由 SQL 旧页；能力已并入 `db`，**新装默认写入 `disabled_modules`**；升级用户若配置里已有该键则保持原样。新装同时默认停用全部内置插件，已有该键的配置不会被覆盖 |
| `log` | Nginx 日志 | ❌ | 同上 |
| `keymouse` | 键鼠统计 | ❌ | 不建插件导航项、不拉起后台记录进程；已在运行的守护进程下一轮配置检查（≤60s）自行 flush 并退出 |
| `project_launcher` | 项目启动器 | ❌ | 不建插件导航项；无后台进程需停止，已添加的自定义命令保留在 `plugin_settings` 中 |
| `access_insights` | 访问日志聚合 | ❌ | 不建插件导航项；无后台进程与数据文件，停用不影响 nginx 日志本身 |
| `site_health` | 站点巡检 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响 nginx / 站点本身 |
| `git_status` | Git 工作区 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响任何仓库（本插件从不写仓库） |
| `port_scan` | 端口占用 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响任何进程（本插件从不杀进程） |
| `php_errors` | PHP 错误日志 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响日志文件本身（本插件从不清理日志） |
| `cert_watch` | 证书到期 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响证书与站点（本插件从不续期） |
| `net_sim` | 弱网模拟 | ❌ | 不建插件导航项；无后台守护进程。已写入的运行期 `net_sim.json` 与系统整形规则不因停用自动清除，恢复仍走 `netsim stop` / `restore` |
| `site_guard` | 入侵检测 | ❌ | 不建插件导航项；无后台进程。已有隔离文件与封禁列表保留在数据目录 |
| `front_dev` | 前端开发态 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响 Vite / 站点本身 |
| `pwa_ready` | PWA 就绪 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响站点本身 |
| `laravel_workers` | Laravel 队列 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不影响已在跑的 queue / schedule |
| `spa_pair` | SPA 接口配对 | ❌ | 不建插件导航项；无后台进程、无数据文件，停用不改 vhost |
| `ssh` | SSH 管理 | ❌ | 不建导航项、不实例化 `SshPanel`、不 import `core/ssh_manager`；已保存的主机与片段保留在 `ssh_hosts.json` / `settings.ssh_snippets`，`ssh` 命令组返回「模块已停用」错误 |

插件的 key / 名称来自各 `core/plugins/<name>/` 的 `MANIFEST`，由 `core/modules.py` 在启动期自动并入
`MODULES` —— 设置页勾选框、启动快照与 CLI `plugin enable/disable` 因此无需各写一遍。

停用是**启动期行为**（界面只在启动时构建），改完需重启 phpvm；`--start-all` 与 CLI 也遵守该开关
（停用的模块不加载其 manager，因此不会去启停对应服务）。

## 4. 服务与端口约定

- PHP 版本目录 `C:\wnrp\php*` → 端口见 `README.md`「端口映射」表；`php82 = 9000` 是多数 vhost 的默认目标，
  `php85 = 9085` 供 `localhost` / `gmlbm.conf` 使用。
- 端口 ↔ vhost 的 `fastcgi_pass` 必须手工或经「一键同步」保持一致，这是最常见的 502 来源。
- 本机（WNRP）特有：PHP 8.5 的 `opcache.jit` 必须关闭（tracing JIT 在 php-cgi 下会段错误），
  CLI 运行 artisan 等命令建议加 `-d opcache.enable_cli=0`。详见工作区根 `AGENTS.md`。
