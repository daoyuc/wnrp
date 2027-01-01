# 关键取舍记录（ADR）

记录**已经生效、且后续开发必须遵守**的设计取舍：为什么这么选、代价是什么。
适用场景：想推翻某条约定时先读这里；新增同类能力时照抄这里的取舍模式。

> 每条都对应代码中的既有事实。若代码与此处不符，先确认是代码退化还是决策已变更，
> 再当轮修正其中一方（维护规则见 [`README.md`](README.md)）。

---

## 01. PHP 版本以「FastCGI 端口」为唯一身份

- **背景**：环境里同时存在 php / php56 / php72 … php85 共 10+ 个 `php-cgi.exe`，早期脚本用
  `taskkill /IM php-cgi.exe` 一刀切，启停一个版本会误杀其它版本。
- **决策**：所有启停/状态判定都按端口定位进程（`端口监听 + PID 存活 + 命令行含本版本 cgi` 三重校验），
  绝不按进程名批量杀（`core/php_manager.py`）。
- **影响**：端口与版本强绑定 → 改端口必须同步 vhost 的 `fastcgi_pass`（提供「一键同步」）；
  同一版本不能同时跑两个端口实例。

## 02. `core/` 不依赖界面；CLI 与 GUI 共用同一实现

- **背景**：同一件事（建站、改 ini、写 hosts）早期在 CLI 与 GUI 各写一遍，失败策略与回滚范围开始漂移。
- **决策**：`core/*` 禁止 import tkinter / `ui/*`；界面只做参数收集与结果展示，
  跨步骤流程下沉为 core 模块（如 `core/site_service.py`）。
- **影响**：能无 GUI 运行（SSH / CI / 守护进程）；新增流程应先在 core 落地，再让两处调用。

## 03. 一个 PHP 版本只用一份 `php.ini`（CLI 与 FastCGI 共用）

- **背景**：曾为 php82 / php85 使用 `php-web.ini` 分离 CLI 与 Web 配置，导致「改了 php.ini 不生效」的困惑。
- **决策**：`_resolve_ini` 统一回版本目录内的 `php.ini`；新装版本也只生成一份（FastCGI 关键项追加到文件尾）。
- **影响**：历史 `php-web.ini` 仍留在部分版本目录里但**不再被读取**；改 Web 行为要改 `php.ini` 并重启该版本。

## 04. 自动启动服务默认只拉起「版本号最新」的 PHP

- **背景**：开机自启 / 启动 phpvm 时自动启动服务原先无条件遍历全部版本（本机 11 个），
  登录瞬间拉起一批用不到的 php-cgi，吃内存且拖慢启动。
- **决策**：引入 PHP 启动范围 `settings.autostart_php_scope`（默认 `newest`），
  另提供 `used`（站点实际引用 + 最新）/ `active`（跟随 cmd 生效版本）/ `all`；
  手动「全部启动」与 `stop_all()` 仍覆盖全部（用户显式意图优先）。
- **影响**：默认策略下**只有最新版在跑**，若某些 vhost 指向其它端口会 502 ——
  这类环境把范围设为 `used` 或手动启动对应版本；「跳过」清单会写进运行日志与汇总结果，
  避免被误判成启动失败。

## 05. 对外部文件的写入必须「备份 → 改 → 校验 → 失败回滚」

- **背景**：nginx 配置 / ini / hosts 改坏会导致站点全挂甚至系统解析异常。
- **决策**：写前统一经 `core/file_backup.py` 生成 `.bak`（hosts 为 `hosts.phpvm.bak`）；
  改完跑校验（`nginx -t`、`php -c` 自检、JSON 解析）；失败按记录自动还原，宁可放弃也不能半成品。
- **影响**：新增任何写文件能力都必须走这条链；CLI 侧额外提供 `--dry-run` 预览。

## 06. 运行期数据与程序文件分离（只读安装目录 → `~/.phpvm`）

- **背景**：安装到 `Program Files` / `.app` 时包目录只读，且升级会覆盖程序文件。
- **决策**：`core/app_paths.py` 判定可写性——包目录可写就用包目录（与历史行为一致），
  否则改用 `~/.phpvm`；`PHPVM_CONFIG` / `PHPVM_HOME` 可强制指定。
- **影响**：升级替换程序不会丢端口映射与设置；文档与测试要把「数据目录」当作变量而非固定路径。

## 07. 模块开关是「启动期」行为，不动态卸载

- **背景**：可选模块（Redis / MySQL / SQLite / Nginx 日志）的界面与 manager 都有可观启动开销。
- **决策**：开关持久化在 `settings.disabled_modules`，只在启动时决定「是否建页签、是否实例化 manager、
  是否 import 该模块代码」；改完需重启生效（`core/modules.py`）。
- **影响**：不能用开关做运行期热插拔；刚需模块（PHP / Nginx / 站点映射）不可停用。

## 08. 崩溃自愈用「独立守护进程」，不用 GUI 线程

- **背景**：自愈要覆盖 php-cgi 崩溃、进程被外部清理、GUI 未打开等多种情况。
- **决策**：`core/crash_watchdog.py` 作为独立进程常驻（锁文件单例），
  带防抖（60s）、限次（每小时 `auto_recover_limit` 次）、连续失败升级（5 次解除看护）、
  手动停止宽限（300s）；GUI 只负责告警与「确保守护进程存活」。
- **影响**：自愈生命周期与界面解耦；关开关靠守护进程自行退出而非杀进程；
  决策历史写 `recover_history.json`，可事后复盘。

## 09. CLI 是「一等公民」，不是附属脚本

- **背景**：AI/脚本需要无人值守地检查与改动环境。
- **决策**：`cli.py` 只依赖标准库 + `core/*`，永不弹窗、永不等待输入；
  `--json` 输出单一文档、字段英文、退出码分级；`schema --json` 自描述契约；
  写操作支持 `--dry-run`，删除 `--yes`，Redis 高危命令 `--force`。
- **影响**：命令与参数变更即契约变更 → 必须同步 `docs/CLI.md`（由 `_docs_cli.py` 生成，
  `tests/test_docs.py` 会校验一致性）。

## 10. 文案 i18n：源码中文原文即 msgid

- **背景**：界面需要 5 种语言，但开发与排障主要用中文。
- **决策**：源码直接写 `t("中文文案")`，zh_CN 无词条表（回落原文），
  其余语言在 `i18n/<lang>/*.json` 提供映射；新增文案跑 `python _i18n_scan.py --report` 检查覆盖度。
- **影响**：改中文文案等于改 msgid → 必须同步删除旧词条、补 4 语言新词条，否则出现漏译。

## 11. 只操作「自己托管的东西」

- **背景**：hosts、nginx 配置是用户既有资产，误删代价高。
- **决策**：hosts 只增删 `# >>> phpvm-managed >>>` 标记块；禁用站点用改名 `.conf.disabled` 而非删除；
  回滚只还原**被覆盖**的文件，本次新建的文件不删。
- **影响**：用户手工编辑的内容不会被覆盖；「站点被禁用」在文件系统里可见、可手动恢复。

## 12. 文档体系按读者意图分层，可生成的部分不手写

- **背景**：README 越来越长，功能说明与架构说明混在一起，CLI 参数靠手抄必然漂移。
- **决策**：`README`（怎么用）/ `docs/ARCHITECTURE`（怎么做）/ `docs/MODULES`（在哪）/ `docs/FLOWS`（链路）/
  `ROADMAP`（下一步）/ `AGENTS`（AI 契约）分工；`docs/CLI.md` 由 `_docs_cli.py` 从 argparse 生成；
  正确性用 `tests/test_docs.py` 守（链接可达、代码路径存在、CLI 参考同步、表格列数一致）。
- **影响**：改代码要连带改对应文档（规则见 `docs/README.md`）；手改 `docs/CLI.md` 会被测试打回。

## 13. 崩溃看护列表跨重启按「开机集合」裁剪

- **背景**：看护列表（`crash_watchdog.json` 的 `watch`）会持久化，而 `unwatch()` 只在用户**手动停止**
  版本时调用 —— 正常关机不会清空它。于是上一轮运行过的全部版本会在下次开机被逐条判定「进程失联」
  并拉起，绕过 04 号决策的 `settings.autostart_php_scope`：实测只勾了「开机自动启动 phpvm」，
  登录后 11 个 PHP 版本全被拉活。
- **决策**：守护进程启动首轮执行 `_prune_watch_for_boot()` —— 只丢弃「当前未运行 **且** 不属于本次
  开机集合」的看护项；开机集合由 `service_group.php_targets()` 按同一套策略算出（故 04 号决策的
  下拉与 PHP 页的勾选名单天然一致）。正在运行的版本一律保留，策略解析失败时也保守不动。
- **影响**：看护语义变为「会话内保持」——同一会话里手动启动的版本照旧受失联保护，跨重启则只按开机
  集合复活；勾选名单（`settings.autostart_php_versions`）因此成为真正生效的开关。

## 14. 插件用「声明式内置目录」，采集与展示靠独立守护进程 + 只读库

- **背景**：后续会持续增加插件，若每加一个都要改设置页枚举、启动快照、CLI 分组与刷新登记，
  接线必然遗漏（历史上已有「命令成功但界面没变」的教训）；键鼠统计还要求主窗口关闭后仍继续记录。
- **决策**：插件只在 `core/plugins/<name>/` 导出 `MANIFEST: PluginSpec`（key / 名称 / 面板路径 /
  后台脚本 / 默认设置 / 支持平台），框架用 `pkgutil` + `importlib` 发现并投影进 `core/modules.py` 的
  `MODULES`；面板实现放 `ui/plugins/`，由主窗口延迟导入（`core` 不反向依赖界面）。采集走独立
  `pythonw` 守护进程（`daemon.lock` 的 PID + `daemon.heartbeat` 新鲜度判单例，钩子回调零 I/O、
  批量 upsert 两层聚合表），GUI 与 CLI 只以 `mode=ro` 读 SQLite；插件停用后守护进程自行退出。
- **影响**：新增插件 = 加一个目录 + 一个面板 + 一组 CLI，设置页 / 启动快照 / 刷新登记无需改动；
  单个插件导入失败只 warn、不阻断启动；数据只落 vkCode 与时间戳、不上传；非 Windows 平台显示
  「当前平台不支持采集」而非报错；`settings.plugin_settings` 是插件设置的唯一落点。

## 15. 低层键盘钩子的消息泵必须「等消息」，不能 sleep 轮询

- **背景**：用户反馈开启键鼠统计后打字 / 输入法反应变慢。定量复现（向钩子线程投递线程消息做等价测量，不向系统注入按键）：`PeekMessageW + time.sleep(50ms)` 平均 **31.6ms**、最大 32.8ms 才处理一条消息；改成消息等待后平均 **0.7ms**。根因是 `WH_KEYBOARD_LL` 回调由系统向**安装钩子的线程**投递消息触发，只有该线程检索消息时才执行，休眠期间到达的按键会整批排队；持续延迟还可能逼近 `LowLevelHooksTimeout` 被系统静默摘钩。
- **决策**：`core/plugins/keymouse/collector.py::pump()` 先 `PeekMessageW(PM_REMOVE)` 排空；空闲时用 `MsgWaitForMultipleObjects(0, NULL, FALSE, 最长 50ms, QS_ALLINPUT)` 等待消息，返回后**立即再排空一次**；`idle_sleep` 从「每轮休眠」改为「最长维护周期」。钩子回调仍保持零 I/O。
- **影响**：按键响应延迟从约 31ms 降到约 1ms（真实 `KeyboardCollector.pump()` 实测 1.5ms）；空闲时线程照样阻塞，不忙等烧 CPU（20 次空闲泵约 1.25s）。任何新增的低层钩子 / 高优先级消息循环都不得在该线程用 `time.sleep` 轮询；`tests/test_keymouse_collector.py::PumpTest` 守住这条契约。

## 16. 项目启动器的命令只能来自白名单或用户设置，绝不从项目配置执行

- **背景**：第二个插件要把「本地项目 → 常用命令」做成一键终端。`.phpvm.json` 的模块注释明确写着「团队可直接放进项目仓库」（`core/project_config.py`），而 `process_utils.open_terminal(command=...)` 是**立即执行**语义。若把项目配置里的字段喂给它，克隆一个仓库就等于执行任意代码；即便只做「自动推荐」，命令来源也会变成不可信输入。
- **决策**：命令只有两类来源 —— `core/plugins/project_launcher/commands.py::BUILTIN` 固定模板（按 `composer.json` / `artisan` / `package.json` 等标志文件筛选）与用户在面板 / CLI 手动添加、只落 `settings.plugin_settings.project_launcher.custom_commands` 的自定义命令。`.phpvm.json` 只读 `php` / `domains` 作展示元信息，且**只读项目根自己的那一份**，不向上继承父目录配置。命令过元字符与长度校验；自定义命令运行前二次确认；插件无后台进程、无定时执行，只有用户点击 / 显式 CLI 调用才打开一次浏览器或终端；写操作先 `--dry-run`、删除需 `--yes`。
- **URL 也是不可信输入**：「在浏览器打开」的地址只由 nginx vhost 的 `server_name` 生成（`projects.valid_site_url()` 限定 http/https + 合法域名、无路径 / 端口 / 凭据），`.phpvm.json` 的 `domains` 只作展示；`launcher browse --url` 也必须命中该项目的候选列表，否则带 `available` 失败，避免把任意字符串交给 `webbrowser.open`。已禁用站点（`.conf.disabled`）不产出 URL。

## 17. 访问日志聚合只读 nginx 自己的日志目录，不接受任意路径

- **背景**：第三个插件要把「访问日志 → 状态码 / 热门路径 / 错误请求」做成概览。日志**内容**不可信（路径、UA 都能被请求方构造），而「读哪个文件」如果做成任意路径参数，就等于给 GUI / CLI 开了一个读任意文件的入口；把统计结果落库还会额外引入运行期数据与隐私面。
- **决策**：`core/plugins/access_insights/aggregate.py` 的 `access_logs()` 只枚举 `NginxManager().logs_dir` 下匹配 `*access*.log`（含 `.log.N` 轮转）的文件，并对每个候选做 `realpath` 前缀校验（符号链接逃逸同样被拒）；`report()` 只接受**候选列表里的文件名**，未知名字返回 `not_found` + `available`，不存在「传路径」的入口。逐行解析失败（含时间不可解析）计入 `skipped`，不抛异常；单次最多回溯 8MB / 20 万行，避免大日志打满内存。结果只存在于内存与响应体里，**不落库、不写文件、不上传**；插件无后台进程、无定时任务，刷新由主窗口 tick 或用户点击驱动。
- **影响**：`insights files` / `insights report --file` 与面板的文件下拉共享同一份候选来源；后续若要支持自定义日志路径，必须先在 `NginxManager` 侧声明受管日志目录，而不是把路径直接交给插件。`tests/test_access_insights.py` 守住「只列 access 日志」「未知文件列出候选」「畸形行计入 skipped」。
- **影响**：后续扩展插件不得引入「从项目仓库读取可执行内容」的路径；CLI 的 `--command` 参数必须使用独立 `dest`（`command_text`），否则覆盖 `Result.command` 的 `<group>.<action>` 契约；顺带修好 `open_terminal` Linux 分支忽略 `command` 的既有缺陷，并用 `shlex.quote` 引用路径。

## 18. macOS 键鼠采集用 CGEventTap(listen-only) + 输入监控授权

- **背景**：键鼠统计原本只有 Windows 实现（`WH_KEYBOARD_LL`），macOS 上插件直接显示「当前平台不支持采集」。移植时踩到的真实门槛是**授权类型**：listen-only 的 `CGEventTapCreate` 不要求「辅助功能」，而要求「输入监控」。实测本机 `AXIsProcessTrusted() = True` 但 `CGPreflightListenEventAccess() = False` 时，tap **能建出来**、`CGEventTapIsEnabled() = True`，却 **0 次回调**，且系统不报任何错——只按「辅助功能」判断会得出「已授权但收不到事件」的死胡同。
- **决策**：`core/plugins/keymouse/collector_mac.py` 用 `ctypes` 直调 CoreGraphics（零第三方依赖）：`CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap, kCGEventTapOptionListenOnly, …)` + `CFMachPortCreateRunLoopSource` + `CFRunLoopAddSource/CFRunLoopRun`。tap 与 `CFRunLoop` **必须同线程**（`keymouse-tap` 守护线程内建 tap 并跑 runloop，`pump()` 只休眠、不轮询），回调对象必须被实例持有防 GC，回调内**绝不抛异常**；`install()` 用 `_ready` 事件等 runloop 起来，再以 `CGEventTapIsEnabled()` 复核，未启用即判定被系统挂起并回滚。授权判定统一走 `CGPreflightListenEventAccess()`（旧系统回落 `AXIsProcessTrusted()`），申请走 `CGRequestListenEventAccess()`，设置页跳 `Privacy_ListenEvent`。事件侧沿用 Windows 口径：macOS 虚拟键码经 `MAC_KEYCODE_TO_VK` 映射成 VK 后入库（键名、聚合、导出完全复用）；`_down` 集合 + `CG_FIELD_AUTOREPEAT` 过滤长按自动重复；注入过滤按**两个字段**判（`CG_FIELD_SOURCE_STATE_ID < 0` 或 `kCGEventSourceUnixProcessID != 0`，可用 `filter_injected` 关闭）——只判前者会漏掉最常见的 `CGEventPost` 默认 source 路径：那种事件 state ID 为 0、只有 PID 字段非 0，实测会把合成按键当真实按键计数；修饰键按 `CG_EVENT_FLAGS_CHANGED` 做按下/抬起交替；暂停期仍维护键状态以免恢复时重复计数。
- **影响**：`MANIFEST.platforms` 扩为 `("win32", "darwin")`，`supported()` 与守护进程、CLI、面板的文案统一为「仅 Windows / macOS」；未授权时守护进程拒绝启动（退出码 6）并在状态里暴露 `permission` 三字段（`required` / `granted` / `settings_url`），面板状态点转 `WARN` 并给出「去授权」按钮。`tests/test_keymouse_collector.py` 的钩子相关用例加 `skipUnless(IS_WIN)`，纯逻辑（键码映射、自动重复、注入过滤、暂停、`take`）由 `tests/test_keymouse_collector_mac.py` 在任意平台覆盖。后续任何新增的低层事件源同样要回答「这次拿的是哪种系统权限」，不要凭「辅助功能」推断 tap 是否可用。

## 19. 项目启动器：编辑器命令按 argv 启动，扫描目录与最近使用落插件设置

- **背景**：项目启动器原来只有「浏览器 / 终端 / 目录」三个出口，扫描根目录被写死在 `<WNRP_ROOT>/www`（`www_dir` 有默认键但没有任何写入口），列表不能搜索路径、不能排序，也记不住刚用过哪个项目。补「在编辑器打开」时面临与自定义命令同一类问题：模板来自用户输入，若直接拼成 shell 字符串，目录名里的空格、括号、`$` 都会被解释。
- **决策**：新增 `core/plugins/project_launcher/editor.py`。模板来源只有两处——`EDITORS` 内置白名单（`shutil.which()` 探测，不解释参数）与 `plugin_settings.project_launcher.editor`；解析时 `shlex.split()` 成 **argv 列表**，`{path}` 做字面替换、缺省则把项目目录追加到末尾，再交给 `subprocess.Popen`（Windows 的 `.cmd` 垫片走 `cmd /c`，POSIX 用 `start_new_session`），**全程不经过 shell**。打开前先 `root_exists()` 拒绝已移动/删除的目录。扫描根目录改为 `resolve_www_dir()`（设置值优先、空串回落默认），由面板「选择目录」和 `launcher set-www` 写 `plugin_settings.project_launcher.www_dir`；排序、搜索（名称 / 路径 / PHP / 域名 / URL / 标志文件）与最近使用（最多 20 条，`recent` + `recent_first`）都放在 `projects.py` 里做纯函数，面板只负责渲染。
- **影响**：新增 CLI `launcher set-www` / `set-editor` / `editor`，`launcher list` 支持 `--sort` / `--limit` 并在 `--json` 里回 `www_dir` / `recent`；面板增加搜索框、列头排序、最近使用勾选、编辑器下拉与右键菜单，并修掉「非预期队列消息被当成扫描失败」「每次渲染重置命令选中」「`_busy` 泄漏导致自动刷新静默跳过」三个旧缺陷。`tests/test_project_launcher.py` 覆盖 `www_dir` 校验、搜索/排序/最近使用与编辑器 argv 构造（含不启动进程的 `dry_run` 与注入 `spawn`）。后续任何「把用户输入的模板变成进程」的新入口都按本 ADR 走 argv，不要退回字符串拼接。

## 20. 站点巡检只探测 vhost 域名，GET / 且不跟随重定向、不经系统代理

- **背景**：第四个插件要回答「站点到底通不通」。与日志聚合不同，这次要**主动发请求**：如果允许传任意 URL，面板 / CLI 就成了一个「对内网或公网发任意 GET」的入口；如果跟随重定向，探测会跑到 vhost 之外；如果走系统代理，本机 `.test` 站点的请求可能被打到外部代理上，既不准也泄露。HTTPS 本地站点普遍是自签证书，直接按系统根校验会全部失败，无法区分「证书不受信」与「站点挂了」。
- **决策**：`core/plugins/site_health/probe.py` 的站点来源只有 `VhostManager().scan()` 的 `server_name`：跳过 `*.x` 泛解析、`_` 默认 server、非法域名与已禁用站点，同一行多域名展开、去重后按域名排序；`probe()` 只接受由这些域名拼出的 URL，用 `http.client` **直连**（不走 `core/net_ssl.py` 的环境代理路径），只发 `GET /`，**不跟随重定向**（3xx 原样记录 `Location`），不带 Cookie / 认证头，响应体最多读 64 KB 用于计数后立即关闭；错误归一为 `bad_url` / `timeout` / `refused` / `dns` / `tls` / `network` 六个稳定码，文案在界面层翻译。HTTPS 先按系统根校验证书，`SSLCertVerificationError` 时降级为 `CERT_NONE` 重试并标 `insecure=True`（此时不读证书到期时间）；校验通过才从 `getpeercert()` 取 `cert_days`。批量探测用 `ThreadPoolExecutor`（默认 6 线程、单站点 2s 超时），结果只存在于内存与响应体里，**不落库、不写文件、无后台进程、无定时任务**。
- **影响**：面板 `auto_refresh()` 由主窗口 8s tick 驱动，但内部按 **60s 节流**，避免把本机站点持续打满；`health sites` 不发起任何请求，`health probe` 才探测。后续若要做「自定义 URL 巡检」，必须先在 vhost 侧声明受管域名或增加白名单，不能直接把 URL 交给 `probe()`；任何新增的主动探测同样要回答「地址从哪来、会不会跟随跳转、会不会走代理」三问。`tests/test_site_health.py` 守住目标展开过滤、200 / 404 / 拒绝 / 超时 / 非法 URL 与汇总口径。

## 21. 主界面导航改为左侧竖向分组，页面记忆与状态点都挂在稳定 key 上

- **背景**：主界面原来用横向 `ttk.Notebook` 排页签。模块与插件全开时页面有 14 个（总览 / PHP / Nginx / Redis / MySQL / 站点映射 / SQLite / 日志 / 邮件 / 运行日志 / 项目启动器 / 键鼠统计 / 访问日志聚合 / 关于），在 1080px 的默认窗口下页签条会溢出到窗口外，而 Tk 的页签**没有任何横向滚动或溢出菜单**——右侧那几页等于不可达。同时「每次启动都从第一页开始」与「服务是否在跑要去各自页面看」是两处反复被提到的日常摩擦。
- **决策**：新增 `ui/nav.py::SideNav` 取代 Notebook：左侧 184px 窄栏按 `core/modules.py::GROUPS`（服务 / 站点 / 诊断 / 其他）分组，分组是 `Treeview` 的父节点、页面是子节点；点分组行不切页（还原选中到当前页）。页面切换只做 `pack` / `pack_forget`，不销毁面板——这样 `_panel_visible()` 依赖的 `winfo_ismapped()` 语义与页签完全一致，不可见页的自动刷新照旧暂停，`_refresh_panels()` / `_tick()` 的 MySQL 降频查询都不用改。分组归属单一来源：内置模块写 `_BUILTIN.group`，插件写 `PluginSpec.nav_group`（默认 `other`），界面不再硬编码分组。当前页记 `settings.last_page`（稳定 key，不是控件引用或中文标题），重启 `restore()`，key 已失效（模块/插件被停用）时回落第一页；写盘用 `after(800)` 合并，避免连续切页反复重写 `config.json`。四个服务的圆点复用 `_tick()` 的 4 轮降频（≈32s）在 worker 线程探测、`_post()` 回主线程；状态未变不重绘。
- **影响**：`SideNav` 刻意保留 Notebook 的顺序 API 子集（`add` / `insert` / `tabs` / `index` / `select`），主窗口与冒烟测试平滑迁移；新增页面必须给它一个稳定 key（记忆页面依赖它）。`ttk.Notebook` 的样式保留在 `theme.py`（对话框仍在用），不要因为主窗口不再用页签就删掉。默认窗口加宽到 1180×720（`min_width` 1040），保证导航吃掉 184px 后内容区仍按原留白排布。后续若要加「分组折叠」「快捷键切页」，在同一控件内扩展，不要退回横向页签或另造第二套导航。
## 22. Git 工作区只跑只读 git 子命令，仓库来源不递归磁盘

- **背景**：第五个插件要回答「哪些项目还有没提交 / 没推送的东西」。这类需求很容易顺手写成「自动 fetch 看看落后多少」或「一键 commit」，但两者都会改变用户仓库状态：`fetch` 会联网并改写 `refs/remotes`，`status` 在极端情况下也会因为刷新 index 而写 `.git/index`；再加上「扫描整个磁盘找仓库」会让冷启动不可控。
- **决策**：`core/plugins/git_status/repos.py` 只调用两条只读命令 —— `git status --porcelain=v2 --branch` 与 `git log -1 --pretty=%h%x1f%ct%x1f%s`。所有命令以 argv 列表交给 `subprocess.run`（不经 shell），固定加 `--no-optional-locks` 并设 `GIT_OPTIONAL_LOCKS=0`（连 `status` 的 index 刷新也关掉）、`GIT_TERMINAL_PROMPT=0`（绝不等待凭据输入），同时剔除继承来的 `GIT_DIR` / `GIT_WORK_TREE`，避免把查询打到别的仓库上。仓库来源复用 `project_launcher.projects.scan()` 的发现口径（`www` 一层 + vhost root 去重），再补 `WNRP_ROOT` 下一层里**确实含 `.git`** 的目录（因此 phpvm 自身可见，`php82` 之类环境目录不会进来）；只看项目根自己的 `.git`（目录或 worktree 的 gitfile），目录不是仓库根时**回退上一级**再找一次 —— 站点 root 常指向 Laravel 的 `public` 等子目录，真正的 `.git` 在项目根；但**只回退一级、不无限向上**，否则整个 `www` 会被当成一个巨大仓库。领先 / 落后只读 `# branch.ab` 的本地记录，**不 fetch**：没有上游就显示「（无上游）」，不猜 `origin/HEAD`。
- **影响**：面板 `auto_refresh()` 由 8s tick 驱动但按 **60s 节流** —— 每个仓库要起 2 个 git 子进程，不能被 tick 放大；`repos list` 并发 4 线程、单仓库 6s 超时，超时只影响该行（`timeout`），其余照常。状态口径固定为 `dirty`（有改动）> `ahead`（有未推送）> `clean`，另有 `none` / `missing` / `error`；错误码 `no_git` / `timeout` / `not_repo` / `missing` / `failed` 由界面翻译。后续若要做「一键提交 / 推送」，必须是**新的、显式确认的写操作**，不能挂在本插件的刷新路径上；任何新增的 git 调用同样要回答「会不会写仓库、会不会联网、会不会等输入」三问。`tests/test_git_status.py` 用真实临时仓库守住 clean / untracked / staged / 非仓库 / 缺目录 / 无 git / 超时，并用纯字符串覆盖 porcelain=v2 解析（含重命名与 detached HEAD）。

## 23. SSH 传输用 paramiko，但保持「缺依赖也能启动」

- **背景**：SSH 管理需要真实握手、密码 / 私钥认证、远端执行与输出回显，标准库没有 SSH 客户端；调用系统 `ssh` 命令行无法拿到结构化的主机指纹与退出码，也无法在不把密码写进 argv 的前提下做认证。另一方面，`cli.py` 与 `AGENTS.md` 长期承诺「不依赖第三方库即可运行」，安装包也是「按平台构建、不带虚拟环境」。
- **决策**：引入 `paramiko>=3.4,<4.0`，作为**唯一**第三方依赖写进根目录 `requirements.txt`。三条配套约束：① `core/ssh_manager.py` 里 paramiko **只在函数内 import**，`available()` 先探测、缺依赖时抛 `ParamikoMissing`，上层转成带 `install_hint()` 的可读错误；② 面板与 CLI 顶层绝不 import paramiko，因此缺依赖时 GUI 照常启动、其余命令不受影响；③ 打包由 `packaging/build.py::_install_vendor()` 在**目标平台**执行 `pip install --target <包>/vendor -r requirements.txt`，`main.py` 启动时把 `vendor/` 插到 `sys.path` 最前，失败只告警不阻断构建（SSH 模块退化为提示安装）。macOS 再由 `_install_macos_arch_vendors()` 写入 `vendor-arm64` 与 `vendor-x86_64`，`main.py` 按 `platform.machine()` 选用对应目录。
- **影响**：安装包体积增加数 MB（cryptography / bcrypt / pynacl 的 wheel），且**必须按平台各自构建**——macOS 包里不能塞 Windows wheel。同一份 macOS dmg 同时带 Apple Silicon 与 Intel 的 SSH wheel，因为 `cffi` 等扩展按 CPU 分开，GitHub `macos-latest` 只产出构建机架构。启动器优先选择与本机 CPU 一致的 Python，并同时查找 `/opt/homebrew` 与 `/usr/local` 下的版本化解释器。`requirements.txt` 同时打进安装包，vendor 缺失时就地补装。升级 paramiko 主版本要重跑 `tests/test_ssh_manager.py`（尤其指纹策略与认证参数）以及 `tests/test_build_macos.py`。任何时候都不许把 import 提到模块顶层，否则「缺依赖也能启动」即刻失效。

## 24. SSH 凭据独立存放、指纹必须显式信任、片段永不自动执行

- **背景**：主机密码与私钥口令是本机最敏感的数据，而 `config.json` 会随现有备份 / 迁移流程被打包带走；首次连接若用 `AutoAddPolicy` 静默信任，等于给中间人开门；「命令片段」本质是待执行的 shell 命令，最容易被顺手做成「打开面板就跑一遍」。
- **决策**：① 主机（含密码 / 口令）存 `core/app_paths.data_file("ssh_hosts.json")`，写前经 `core/file_backup.backup()` 生成 `.bak`，两者都收紧权限（POSIX `0600`、Windows `icacls` 仅当前用户，失败只告警）；`config.json` 只放不含敏感信息的 `settings.ssh_snippets`（因此片段能随备份迁移，恢复后悬空 `host_ids` 直接忽略）。② 主机指纹走自定义拒绝策略（等价 `RejectPolicy`，另把算法与指纹带回上层）+ 数据目录下的 `ssh_known_hosts`：首次连接抛 `HostKeyNotTrusted`，GUI 二次确认、CLI 显式 `--trust-host` 后才由 `save_host_keys()` 写入；已存在的主机键发生变化时 paramiko 抛 `BadHostKeyException`，按失败处理，**不自动更新指纹**。③ 交互式终端只拼 `ssh -p 端口 -i 私钥 用户@主机` 交给 `process_utils.open_terminal()`，**密码永不进命令行**（会泄露到进程列表与终端回显），密码认证在终端内自行输入；字段过白名单正则、端口限 1–65535，私钥路径「填了就必须存在」（只拦笔误，不要求必须填）；**私钥认证留空时，表单自动填入本机 `~/.ssh` 里第一个存在的常用私钥**（`id_ed25519` → `id_ecdsa` → `id_rsa` → `id_dsa`，`default_key_path()`），填进去的是具体路径、界面可见可改，连接仍显式传 `key_filename`，**没有**因此启用 ssh-agent 或隐式尝试其它密钥。④ 片段只在用户显式点击 / `ssh snippet run --yes` 时执行一次，支持 `--dry-run` 预览，标准输出 / 错误各限 256 KB 并标 `truncated`，超时默认 30 秒。⑤ **保存与连通性解耦**：主机「确定」即落盘，不做任何连通性校验，密码 / 私钥允许暂缺（`missing_secret()` 标出「还差什么」，`public().credential_ready` 供界面与 CLI 展示）；连接时才由 `_connect()` 抛 `MissingCredential` → `error_kind=credential`。⑥ **预置片段**：首次用到片段（面板进入 SSH 页 / `ssh snippet list|run`）时由 `ensure_builtin_snippets()` 把 `builtin_snippets()` 的 20 条常用运维命令写进 `settings.ssh_snippets`，并用 `settings.ssh_snippets_builtin` 记版本号 —— 同一版本内用户删掉的不会再冒出来，升版本只补当时不存在的 id，同名片段以用户的为准。预置内容限定为只读探测（不提权、不带 `sudo`、不写远端、输出截断），名称与标签按播种时的界面语言落盘。
- **影响**：`ssh_hosts.json` 与 `ssh_known_hosts` 必须进 `.gitignore`、`packaging/build.py::EXCLUDE_NAMES` 与 `docs/README.md` 的运行期文件清单，`tests/test_ssh_cli.py` 断言备份导出包不含凭据文件。凭据迁移只能手工复制该文件；任何新增「自动执行片段」的钩子都属回退，需先改本 ADR。⑤ 的代价是清单里会出现「看着像配好了、其实连不上」的主机 —— 用「凭据未配置」标记与连接时的 `credential` 错误兜住，且**不能**为了少一次点击在保存时偷偷发起连接（那会让保存变慢并引入网络副作用）。⑥ 的代价是首次进入会看到 20 条与自己环境无关的片段：靠「全通用（不绑主机）+ 可编辑可删除 + 删后不复活」兜住，且预置内容**只能**是只读探测 —— 任何会改远端状态的命令都不许进 `builtin_snippets()`，想加就先改本 ADR。⑦ **系统概览走「拉」不走「推」**：点击主机（或 CLI `ssh host overview`）时一次性 SSH 执行一条只读采集脚本（`/proc/loadavg` / `/proc/meminfo` / `/proc/net/dev` + `df -Pk`），回本地解析成运行时长 / 负载 / 内存 / 交换 / 各分区磁盘 / 网络累计收发，**不装 agent、不开端口、不存历史、不在定时刷新里自动连**。理由：phpvm 定位是本地管理 + 按需 SSH，agent 常驻意味着远端放可执行、建信任关系、扩大攻击面，与零驻留纪律冲突；要实时刷新就再点一次「刷新状态」。采集脚本只用 `awk print` / `cut`，不依赖 `jq` `bc`，对 bash / busybox ash 通用；指标解析与展示单位换算都在本地，远端只负责吐原始 `/proc` 与 `df`（见 `core/ssh_overview.py`）。

## 25. 端口占用只读采集、归属按进程名推断、冲突按进程名而非 PID 判定

- **背景**：服务起不来最常见的原因是「端口被别的程序占了」，而 phpvm 之前只有 `process_utils.port_to_pid()` 这种「已知端口反查 PID」的单点能力，用户想知道「谁占着 80」还得开外部工具；另一方面 `netstat` / `lsof` 的输出有本地化表头、IPv4/IPv6 双栈、多 worker 共监听等形态，直接展示会给出误导性的「冲突」告警。
- **决策**：① 只读采集：Windows `netstat -ano -p TCP` + 一次 `tasklist /FO CSV /NH` 取进程名，macOS / Linux `lsof -nP -iTCP -sTCP:LISTEN -F pcn`；不杀进程、不改配置、不写文件、不起后台进程。② 「归属」只按**可执行文件名**推断（`nginx` / `php-cgi*` / `redis-server*` / `mysqld`），不读进程路径，因此它表示"看起来是谁"，不声称"phpvm 确认管辖"——文案与表头都用「归属」而不是「phpvm 服务」。③ 同端口多进程按 `(port, pid)` 去重并合并监听地址；**冲突只在同端口出现不同进程名时判定**，nginx / php-cgi 的多个 worker 经 `SO_REUSEPORT` 共监听同一端口是正常形态，不能报成冲突。④ 面板只读，双击仅复制端口号，**不提供杀进程入口**——误杀生产服务的代价远高于省一次任务管理器操作。
- **影响**：新增 `ports list` 命令组（`--only` / `--kind` / `--limit`）与 `ui/plugins/port_scan_panel.py`；面板自动刷新按 60s 节流（一次刷新要起 1–2 个子进程，不能跟 8s tick 同频）。命令缺失 / 超时归一为 `no_tool` / `timeout` 错误码，界面与 CLI 共用同一份 `scan.report()` 数据；`tests/test_port_scan.py` 用固定文本覆盖 netstat / lsof / tasklist 三种格式，并真实监听一个随机端口断言本进程出现在结果里。任何「顺手加个 kill 按钮」的改动都属回退，需先改本 ADR。

## 26. PHP 错误日志只读尾部、按归一化消息聚合、不清理日志

- **背景**：Nginx 的访问日志有专门面板与聚合插件，但 PHP 侧的错误完全不可见——`php.ini` 的 `error_log` 散落在各版本目录，Laravel 项目写在站点 `storage/logs`，ThinkPHP 写在 `runtime/logs`。用户排查 500 时只能逐个站点翻文件，而这些日志往往几十 MB。
- **决策**：① 来源只有两处静态可枚举的位置：各 PHP 版本 `php.ini` 的 `error_log`（相对路径按版本目录解析，`syslog` / 空值跳过）与站点 root 下 `storage/logs`、`runtime/logs`、`logs` 的 `*.log`。② 每个文件只读尾部 **256 KB**，全局最多 **40 个文件**（按 mtime 倒序），不递归子目录、不跟随符号链接。③ 聚合键做归一化：数字 → `N`、绝对路径 → `<path>`，否则每条带行号的报错都成独立条目，Top N 永远是一堆只出现一次的噪音；展示仍用原文（截断 200 字符）。④ **不写文件、不清理日志**，双击只用系统默认程序打开对应日志；日志轮转由 PHP / 框架自己负责。⑤ 解析兼容 Laravel（`[time] env.LEVEL: msg`）与 PHP 原生（`[time] PHP Warning: msg in ... on line N`）两种行，其余行计入 `skipped` 而不是放弃整份文件。
- **影响**：新增 `errors report` 命令组（`--level` / `--only` / `--top` / `--limit`）与 `ui/plugins/php_errors_panel.py`；没有 PHP 目录或站点日志属正常状态（纯静态站），CLI 只 `note` 不报失败。`tests/test_php_errors.py` 覆盖两种行格式、归一化合并、尾部截断与注入式聚合，不依赖真实站点。

## 27. 证书到期只读 vhost 的 ssl_certificate 路径，用系统 openssl 解析，不联网不续期

- **背景**：站点巡检（ADR 20）能顺带回报单站证书剩余天数，但只覆盖「在线且被探测成功」的站点——禁用站点、内网域名、自签证书拿不到，也没有「全部站点按到期天数排序」。证书过期是那种平时没人看、出事全站红的事故。
- **决策**：① 来源只有 vhost 配置里的 `ssl_certificate` 指令（相对路径按配置文件目录解析，`$变量` 跳过），不扫系统证书库、不联网、不做 OCSP。② 解析调用**系统已有**的 `openssl x509 -noout -enddate -subject -issuer -nameopt RFC2253`，不内置 OpenSSL、不下载二进制（守住「不下载第三方可执行」的边界）；找不到 openssl 时返回 `no_tool` 而不是猜日期。③ 时间判断全用 UTC 时间戳 + `datetime.strptime("%b %d %Y %H:%M:%S")`，显式处理 openssl 单数字日期的双空格，**不受系统 locale 影响**；分级固定为「已过期 / 7 天内 / 30 天内 / 正常」。④ 只读：不续期、不改配置、不写文件；双击只打开证书所在目录。⑤ 面板自动刷新按 300s 节流（证书到期变化极慢，没必要跟 60s 档一起扫）。
- **影响**：新增 `certs list` 命令组（`--within` / `--only`）与 `ui/plugins/cert_watch_panel.py`；结果里的 `ok` 是布尔（是否有错误），证书「正常」数量另用 `valid` 字段，避免与 `counts["ok"]` 撞名。`tests/test_cert_watch.py` 覆盖日期解析（含双空格）、vhost 扫描（相对路径 / 变量跳过 / 去重）、注入式分级与 `--within` 过滤；真实 openssl 用例用自签证书，缺 openssl 时 skip。

## 28. 数据库常规管理：结构化操作为主、凭据独立、写路径强制审计

- **背景**：现有 MySQL 面板只管进程 / 服务启停，SQLite 面板只读查询；日常「看表结构、筛几行数据、以后受控改表」没有统一入口。若做成自由 SQL 控制台或引入 ORM，会扩大攻击面并偏离「本机开发环境管理」定位；若把密码写进 `config.json`，又会随备份包泄露。
- **决策**：① 新增 `core/db/`（`store` / `audit` / Driver / `facade`），CLI 与未来 GUI 共用；第一期引擎只有 MySQL/MariaDB（本机 `mysql` 客户端 + 临时 `--defaults-extra-file`，密码不进 argv）与 SQLite（复用 `sqlite_manager` 只读打开）。② 连接凭据存 `app_paths.data_file("db_connections.json")`，写前 `.bak`、POSIX `0600`，**不进** `config.json` / 备份导出 / 安装包；`PHPVM_DB_CONNECTIONS` 可覆盖路径。保存只做本地字段校验，不要求连通（与 SSH ADR 24 ⑤ 同型）。③ 只读浏览：库 / 表 / 列、列筛选（eq/ne/like/isnull/notnull）+ 排序 + 分页（默认 200、硬顶 1000）；自由 SQL 默认非入口，若用则只允许单条 `SELECT/SHOW/DESCRIBE/EXPLAIN/WITH`。④ **一切写路径（未来 DML/DDL）必须先 `audit.append` 成功才允许执行**；审计落 `<数据目录>/db_audit/YYYY-MM.jsonl`（0600），不存密码；CLI 写操作先 `--dry-run`、破坏性要 `--yes`。⑤ DDL 不承诺跨引擎事务回滚，只承诺可审计 + dry-run + 补偿提示；系统库默认只读。
- **影响**：`db_connections.json*` 与 `db_audit/` 必须进 `.gitignore`、`packaging/build.py::EXCLUDE_NAMES` 与文档运行期清单；备份导出不得打包它们。第一期交付连接 CRUD + 只读查询 + 审计浏览（CLI `db …` + GUI `ui/db_panel.py`，模块 key=`db`）；受控写按 P1/P2 接入，不得绕过 facade 直调 Driver 写库。`tests/test_db_*.py` 守住凭据边界、筛选 SQL 构造、SQLite 只读、CLI `--dry-run`/`--yes` 与面板契约。写路径的 DML 部分已由 ADR 47 落地（读写模式按连接开启）；DDL 仍未开放。

## 29. 站点资源配额先做 nginx 软限制，不碰 cgroup / agent

- **背景**：phpvm 若部署到 Linux 服务器管理站点，需要给站点设可用资源。能想到的一道到位方案是「每站点一个 systemd scope + cgroup v2 硬限制 + 磁盘 quota + tc 带宽」，但那要求 root / sudo、确认 cgroup 版本与文件系统支持，而且一旦远端常驻进程 / 提权脚本进来，就打破 ADR 24 ⑦ 的零驻留纪律；而 nginx 自身已有 `limit_rate` / `limit_req` / `limit_conn` / `client_max_body_size` 与 PHP-FPM 的 `PHP_VALUE`，足以覆盖大部分「别让一个站点拖垮整台机器」的诉求。
- **决策**：① 配额存 `config.json → settings.site_quotas`（`{站点标识: 配额字典}`），**必须在 `DEFAULT_SETTINGS` 登记**——`Config._load()` 只加载已登记的键，漏登记就会「写进去、下次读没有」（真机踩过，已加守护测试）。② 第一阶段只做**软限制**：`core/site_quotas.py` 管字段与校验（带宽 / 请求速率 / 并发 / 上传 / PHP 内存与超时），`core/site_templates.py::inject_quota` 就地注入 vhost 的 server 块（带起止标记，重复调用幂等，保留用户手改的 location），`limit_req_zone` / `limit_conn_zone` 用 `nginx_conf.ensure_directive_line` 写进 http 块（同名多值共存，一个站点一行），PHP 参数走 `fastcgi_param PHP_VALUE` 不改 php.ini / pool。③ 应用走 `site_service.apply_quota()`：备份 → 写 vhost + 主配置 → `nginx -t` → 失败回滚 → 平滑重载；CLI `site quota-set/get/clear/list` 与 `site create --rate-limit …` 共用同一套校验。④ 配额归属键用 vhost 文件名（去 `.conf` / `.disabled`），域名变更不影响归属；记录只在 vhost 写入成功后落盘，失败回滚不留孤儿。
- **影响**：软限制**不是硬隔离**——nginx 的 limit 只约束 HTTP 请求侧，挡不住站点自己的后台进程，也不是 CPU / 内存 / 磁盘配额；要硬限制必须先改本 ADR 并单独做 systemd/cgroup 适配（且要回答提权模型。`limit_req_zone` 的共享内存在 `quota-clear` 后有意保留（每站点 10m，避免删行牵动整个 http 块），vhost 指令与配置记录会清掉。后续任何新增设置项都要在 `DEFAULT_SETTINGS` 登记。`tests/test_site_quotas.py` 与 `tests/test_site_quota_cli.py` 守住校验、就地注入幂等、http zone 共存、跨实例持久化、失败不落盘与 CLI 契约。

## 30. Linux 服务器服务管理走 systemd 后端，不打包 unit、不提权

- **背景**：phpvm 原本的 posix 服务管理只对「WNRP 布局 / brew 安装」负责（`kill` + `SIGQUIT`）；部署到 Linux 服务器时，nginx / php-fpm / redis / mysql 通常来自发行版包并由 systemd 管理，现有进程直管既看不到状态也启停不了。
- **决策**：① 新增 `core/systemd_service.py`：`available()` 检测 Linux + systemctl + PID 1 是 systemd（`running`/`degraded` 都算）；`settings.service_backend` 取 `auto`（默认：Linux + systemd + 至少探测到一个单元才切）/ `native` / `systemd`；`settings.service_units` 允许按发行版覆盖单元名（如 `{"mysql":"mariadb.service","php82":"php8.2-fpm.service"}`），默认候选覆盖 nginx / php-fpm / redis-server / mysql|mysqld|mariadb。② **不打包 unit 文件、不 sudo、不隐式提权**：`systemctl` 写操作若因权限失败，如实抛错并提示 root / polkit 授权。③ 统一接入点放在四个 manager 的生命周期方法首部（Nginx `get_status/start/stop/reload`、Php/Redis/MySQL 的 `get_status/start/stop`），这样 CLI、GUI、ServiceGroup 的全部调用点自动一致，不改组合根；`PhpManager` 按版本名查单元（如 `php82`）再回退通用 `php-fpm.service`。④ Linux 服务器常见「系统包 nginx」：`NginxManager` 在 WNRP/brew 都找不到时从 PATH 定位 `nginx` 并用 `nginx -V` 解析 `--conf-path=`，保证 `nginx -t` / vhost include 可用；`nginx -t` 仍由 nginx 自己校验，不替代。⑤ CLI `services systemd-status`（只读，可 `--refresh` 清缓存）查看后端、可用性、单元与状态；状态不缓存，PID 取 `systemctl show -p MainPID`。
- **影响**：Windows / 开发机 / 无 systemd 环境完全走原路径（新增分支只在 `unit_for()` 返回单元时生效）；`service_backend` / `service_units` 必须在 `DEFAULT_SETTINGS` 登记（ADR 29 的坑）。本阶段**未**引入 cgroup / 磁盘硬限制，也**未**打包自带 unit 文件 —— 那需要先回答提权与发行版支持矩阵（ADR 29 遗留）。`tests/test_systemd_service.py` 守探测 / 单元解析 / 无 sudo / 失败提示，`tests/test_systemd_managers.py` 守四个 manager 的委托与「无单元时保持原路径」。

## 31. cgroup 硬限制：极窄 helper + sudo -n，phpvm 不创建 unit、不提权运行

- **背景**：ADR 29 的 nginx 软限制挡不住站点自己的后台进程吃 CPU / 内存；但让 phpvm 整体以 root 运行不可接受（GUI、插件、自动更新、DB 管理都会跟着提权）。需要一条权限最小、可审计的硬限制通道。
- **决策**：① **不打包 unit、不创建 unit**：站点专属的 systemd unit（通常是单独的 FPM pool service 或 scope）由运维预先配好，unit 名写在 `settings.quota_units[站点标识]`；没配置就明确拒绝，**不猜、不降级、不自动建 unit**。② **唯一提权通道**是独立 helper `tools/phpvm_quota_helper.py`：纯标准库，只接受 `set <unit> [--cpu N%] [--mem SIZE]` / `clear <unit>` / `show <unit>` 三个子命令，unit 名白名单正则（`^[A-Za-z0-9@._-]+\.(service|scope)$`），数值范围校验，只调 `systemctl set-property` / `reset-property` / `show`，不读写文件、不执行任意命令、不接受路径参数。phpvm 以 `sudo -n <helper> …` 调用（**非交互，绝不弹密码、不用 `-S`/`--stdin`**）。③ **默认关闭**：`settings.quota_backend` 默认 `soft`；显式切 `hard` 时先检查 Linux + cgroup v2（`/sys/fs/cgroup/cgroup.controllers`）+ helper 可执行，缺一就报错。④ 字段落在既有 `site_quotas`：`cpu_quota`（百分比，1–1000，>100 表示多核）、`memory_max`（K/M/G/T）；CLI `site quota-set --cpu-quota 50% --memory-max 512M` 与建站共用校验。⑤ 应用顺序：**先写 nginx 软限制（含 `nginx -t` + 回滚），成功后才调 helper 设硬属性**；硬限制失败只报告（`r.note`），不回滚已经写好的 nginx 配置——两套机制独立，避免为了硬限制失败而撤销本来有效的软限制。⑥ CLI `site quota-hard-status [站点]` 只读查看后端 / cgroup / helper / unit 映射与当前属性；`quota-get` 在 hard 模式下附带 `hard_status`。
- **影响**：磁盘 quota 与 tc 带宽硬限制**本轮不做**（见 ADR 29 的分期）；helper 安装与 sudoers 放行由运维手工完成，phpvm 不自动化 —— 因此不会在软件里出现「自动 sudo」「自动改 sudoers」这类逻辑。`quota_backend` / `quota_helper` / `quota_units` 必须在 `DEFAULT_SETTINGS` 登记（ADR 29 的坑）。sudoers 用 `Cmnd_Alias` 只放行 helper 的 `set|clear|show *` 三个固定路径，`NOPASSWD` 仅限这条命令。测试分三层：`tests/test_quota_helper.py`（参数白名单、只调 systemctl 固定命令）、`tests/test_quota_hard.py`（默认 soft、unit 必须显式、sudo -n、无密码参数）、`tests/test_site_quota_cli.py`（hard 模式应用 / 失败只报告 / soft 模式不触碰 helper）。

## 32. 磁盘配额 P2a：先只读探测，不写 fstab / projid / chattr

- **背景**：磁盘配额（project quota）比 cgroup 硬限制的环境依赖强得多：要 XFS 或 ext4、要 `prjquota` 挂载选项、要 `xfs_quota`/`setquota` 工具，三者缺一不可。直接上「设置配额」会在不支持的环境里失败或悄悄降级，而且改 `/etc/fstab` + remount 属于系统级高风险操作，绝不能由 phpvm 自动化。
- **决策**：① P2a 只做**只读探测与诊断**：`core/disk_quota.py` 的 `probe()` / `status()` 经极窄 helper 的 `disk-probe` / `disk-show` 取 `findmnt -no FSTYPE,TARGET,OPTIONS` 与 `xfs_quota report` / `repquota`，回答「这个 docroot 支不支持 project quota、当前用量多少」。② **不写任何东西**：不 chattr、不 setquota、不改 `/etc/projid`、不碰 fstab；helper 的两个新子命令只调只读工具，docroot 仍走白名单校验（必须在 `settings.disk_quota_root` 之下）。③ 默认 `settings.disk_quota_backend=off`，显式切 `project` 才探测；`settings.disk_quota_root` 默认 `/www`。④ CLI `site quota-disk-probe --docroot PATH` 与 `site quota-disk-status --docroot PATH` 都是只读。⑤ 真正的 `disk-set`（`chattr +P -p` + `xfs_quota limit -p` / `setquota -P`）留到 P2b，等用户确认环境支持后再做；phpvm 不会自动生成 project ID、不会改挂载、不会 sudo 提权到任意路径。
- **影响**：两个设置项登记进 `DEFAULT_SETTINGS`（ADR 29 的坑）。不支持时的提示要明确写出原因（如「未启用 prjquota 挂载选项，需运维改 /etc/fstab 并 remount」），不静默跳过。`tests/test_quota_helper.py` 的 `DiskReadOnlyTest` 守住 docroot 白名单与「探测阶段绝不调用写命令」，`tests/test_disk_quota.py` 守住默认 off / 只读命令 / 前提检查，CLI 测试守住两个只读命令的参数契约。

## 33. 首屏只构造当前页：页面惰性构造 + 指标延后到 worker

- **背景**：主窗口 `_build()` 会按模块开关把所有页面构造一遍；而各面板的 `__init__` 又会立刻发起首次数据加载（PHP 版本扫描 / 各版本 ini 指标 / 站点映射 / Redis、MySQL 状态 / 访问日志聚合 / 插件里的 git、HTTP 探测）。实测在 Mac（Python 3.13 + Tk 9）上首屏要 4–6 秒，其中 PHP 面板同步算指标约 1–1.5 秒，设置页构造时 `format_php_boot_preview()` 还会因为版本列表为空而同步扫一遍 `php -v`。用户看到的现象是「双击后半天没窗口」。
- **决策**：① 新增 `ui/nav.py::LazyPage` 容器：导航登记的是容器（`ttk.Frame`），真实面板在页面首次被选中时经 `ensure()` 构造并 pack 进去；`SideNav` 的 `add/index/select/restore` 语义不变，冒烟测试依赖的「同一时刻只有一个页面被映射」也保持不变。② 主窗口内部遍历页面（`_refresh_panels`、托盘、主题刷新等）**必须先看 `LazyPage.built`**：直接 `getattr` 会触发 `__getattr__` 转发从而把页面建出来，惰性就失效了；只有当前页与测试的显式访问才允许触发构造。③ 面板 `__init__` 不再同步做重活：PHP 版本行的 ini 指标改为「先渲染占位（…）→ worker 计算 → `("metrics", …)` 回主线程刷行」，版本数与 xdebug 状态也走同一条队列；`format_php_boot_preview()` 在 `php_mgr.versions` 为空时会同步扫版本，因此设置页构造阶段只显示占位文案，等 `after(1200ms)` 的 `_refresh_nav_states()` 扫完版本、`_apply_nav_states()` 再补真实名单。④ 插件面板同样惰性构造：访问日志聚合面板另加 `<Map>` 首显才解析日志（启动时不读 `access.log`）。
- **影响**：切页时该页首次构造仍在主线程（一次一页，不再是全部），面板自身的加载仍是 worker；`_plugin_panels` 改为「已构造的插件面板列表」，未访问的插件页不在其中。新增页面若需要被外部代码在启动期直接访问（例如测试），要么显式 `nav.select_key()`，要么接受「访问即构造」。任何新增的启动期同步 IO 都会被 `tests/test_main_window_smoke.py` 的构建耗时与 `tests/test_ui_stability.py` 的 drain 契约放大暴露，评审时按本 ADR 拦回 worker。

## 34. 基础设施单一权威源：文件安全落盘、子进程隐藏窗口标志与配额 Helper 调用

- **背景**：代码演进过程中出现三处明显的平行实现与跨领域耦合：① `core/db/store.py`、`core/db/audit.py`、`core/db/mysql_cli.py` 直接从 `core/ssh_store.py` 导入 `set_secret_permissions`，且 `ssh_store` 与 `db/store` 各复制了一份 `_atomic_write*`（而 `db/store` 漏给 `.bak` 收紧权限），`config` / `crash_watchdog` / `recover_history` 也各自手写 JSON 落盘；② `CREATE_NO_WINDOW` 与魔数 `0x08000000` 散落 7 个模块；③ `core/disk_quota.py::_invoke` 与 `core/quota_hard.py::_invoke` 完全重复。
- **决策**：① 将 `set_secret_permissions()`、`atomic_write_json()` 与 `backup(..., secret=True)` 收敛到 `core/file_backup.py`（保持纯标准库叶子模块，零内部依赖），全部配置/凭据/状态 JSON 落盘迁移到该单一实现，彻底消除 `core.db -> core.ssh_store` 跨领域耦合。② 在 `core/process_utils.py` 提供 `no_window_flags()`，全部隐藏子进程窗口调用统一经此获取。③ 在 `core/quota_hard.py` 暴露 `invoke_helper()`，由 `core/disk_quota.py` 复用，不引入多余浅包装模块。
- **影响**：`core/file_backup.py` 成为写安全与私有权限的唯一落点，后续新增凭据存储或原子 JSON 状态文件禁止再手写 `mkstemp + os.replace` 或 `icacls`；`db_connections.json.bak` 同步获得与主文件一致的私有权限。`tests/test_file_backup.py` 覆盖跨平台权限收紧、秘密备份与原子 JSON 落盘。

## 35. `core/` 依赖收敛为严格无环 DAG（消除 4 处延迟导入循环）

- **背景**：静态依赖分析发现 `core/` 虽然没有顶层循环，但存在 4 处靠函数内延迟导入掩盖的双向依赖：`core.modules ↔ core.plugins`、`core.plugins.keymouse ↔ daemon`、`core.mail_catcher ↔ core.mail_sink`、`core.crash_watchdog ↔ core.service_group`（后者还迫使守护进程构造 `ServiceGroup(pm, None, None)` 假对象）。
- **决策**：按单一职责把共享低层逻辑下沉到被依赖方，消除全部 4 处循环：① 拆出 `core/plugins/discovery.py` 承载 `discover/reload/get`，`core/modules.py` 单向依赖 `discovery`，`core/plugins/__init__.py` 单向依赖 `modules` 与 `discovery`；② 将 `keymouse` 平台能力与权限判定迁至 `core/plugins/keymouse/collector.py`，`daemon.py` 不再反向 import 包根；③ 将 `mail_dir()` 收敛到 `core/mail_sink.py`，`mail_catcher` 单向依赖 `mail_sink`；④ 拆出 `core/php_scope.py` 承载 PHP 启动范围策略，`service_group` 与 `crash_watchdog` 均单向依赖 `php_scope`（不再需要 `ServiceGroup(pm, None, None)`）。
- **影响**：`core/` 全量依赖图（含函数内延迟导入）成为严格 DAG；所有既有公开函数名与行为保持向后兼容，后续新增跨模块调用禁止再以延迟导入掩盖循环依赖。

## 36. UI 主线程队列消费统一收敛为 `QueueDrainer` 并补齐面板主题刷新钩子

- **背景**：`ui/` 中 10 个常驻队列面板与对话框各自复制粘贴了 25 行 `_start_drain()`/`_drain()` 样板，且出现两类真实缺陷：① `ui/mysql_panel.py::_drain()` 未隔离单条异常、未做幂等守卫、未做销毁兜底，违反 drain 自愈契约；② 所有手写 `_drain()` 均未在 `<Destroy>` 时 `after_cancel`，关闭窗口或测试销毁时刷出大量 `invalid command name "..._drain"` 噪音；此外 `MysqlPanel`、`NginxPanel`、`LogPanel`、`SqlitePanel` 含 `tk.Text` 等原色控件却缺少 `refresh_theme()` 钩子，切换暗黑主题时不会即时重绘。
- **决策**：① 在 `ui/window_utils.py` 新增 `QueueDrainer` 作为常驻队列消费的单一权威原语：封装幂等 `start()`、单条/批量排空、单条异常隔离、不可见降频，以及监听目标控件自身 `<Destroy>`（过滤子控件冒泡）自动 `after_cancel` 与停摆。② 将全部 10 个 `_drain` 面板/对话框（`MailPanel` / `MysqlPanel` / `NginxPanel` / `OverviewPanel` / `PhpPanel` / `RedisPanel` / `RunLogPanel` / `VhostPanel` / `DiagDialog` / `ExtensionDialog`）迁移至 `QueueDrainer`，并将 `SiteWizardDialog._poll()` 迁至 `rearm_poll()`。③ 为 `MysqlPanel`、`NginxPanel`、`LogPanel`、`SqlitePanel` 补齐 `refresh_theme()`。
- **影响**：消除约 220 行重复 `_drain` 样板及全部面板级 `_drain` 销毁定时器残留；`MysqlPanel` 完整遵守 drain 自愈契约；暗黑/浅色主题切换覆盖全部含 `tk.Text` 面板。`tests/test_ui_stability.py` 新增 `QueueDrainer` 单元测试（子控件销毁不误停、批量模式与异常隔离）。

## 37. `cli.py` 巨石按领域解耦为 `cli_app/` 命令包（契约字节级稳定）

- **背景**：`cli.py` 累计增长至 4,847 行（145 个 `cmd_*` 处理器 + 737 行 `build_parser()` + 53 处顶层导入），命令处理器与其 argparse 参数定义相隔 3,000+ 行，任何领域增改命令都必须在同一大文件中多点跳转且极易产生合并冲突；同时存在死代码（`_set_path`）、重复体积格式化（`_fmt_size` vs `_human_size`）与 DB 命令借用 `_ssh_stdin_secret` 的跨领域纠缠。
- **决策**：① 将 CLI 拆分为 `cli_app/` 领域包：`common.py`（`Result` / `COMMON` / `_leaf` / `_describe_parser` / `read_stdin_secret` / `human_size` / 通用选择器）、`cmd_core.py`（系统/配置/总览/监控/服务/更新/模块）、`cmd_php.py`（PHP/调优）、`cmd_web.py`（Nginx/日志/备份/项目/站点/体检/hosts）、`cmd_data.py`（Adminer/邮件/Redis/MySQL/SQLite/DB）、`cmd_ssh.py`（SSH 主机与片段）、`cmd_plugins.py`（插件与只读诊断插件）及 `__init__.py`（按原注册顺序装配 `build_parser()` 与 `main()` 渲染）。每个领域内「处理器 + `register_*` 参数注册」就近共置。② `cli.py` 收敛为 38 行薄入口，保持 `Result` / `_describe_parser` / `build_parser` / `main` 对外门面。③ 删除死函数 `_set_path`，统一 `human_size` 与 `read_stdin_secret`，并将 `cli_app` 纳入 `_i18n_scan.py`。
- **影响**：`python cli.py schema --json` 与重构前基线 100% 字节级一致，`docs/CLI.md` 零漂移；新增或演进某领域 CLI 命令只需修改单一领域模块，大幅降低多 Agent 并行开发冲突。

## 38. `ui/main_window.py` 解耦为纯壳层协调者（拆离设置页、关于页与托盘菜单）

- **背景**：`ui/main_window.py` 长达 1,946 行，同时承载导航壳层、8 秒状态调度、350+ 行设置页 UI 与开关逻辑、关于页构建、136 行托盘菜单拼装以及两套独立的手写 `_drain_ui`/`_drain_tray` 循环；且关闭主窗口时未取消根窗口 `after` 定时器，销毁期持续刷出大量 `invalid command name` Tcl 回调噪音。
- **决策**：① 将设置页抽离为 `ui/settings_panel.py::SettingsPanel`（自包含功能模块勾选与常规页签，经清晰回调契约与主窗口交互），保留 `MainWindow._settings_nb` 属性兼容既有契约；② 将关于页抽离为 `ui/about_panel.py::AboutPanel`（实现 `refresh_theme()`）；③ 将托盘菜单数据拼装抽离为平台无关的 `ui/tray_menu.py::build_tray_menu`（不引入 Win32 `ctypes.windll`，全平台可直接单测）；④ 将 `MainWindow` 的 `_ui_queue` 与 `_tray_queue` 迁至 `QueueDrainer`，并在 `MainWindow.destroy()` 统一取消全部挂起 `after` 定时器。
- **影响**：`ui/main_window.py` 缩减约 580 行，收敛为清晰的主窗口壳层协调者；全部手写 `_drain` 循环在代码库中清零；主窗口销毁后 Tcl 定时器残留清零；新增 `tests/test_tray_menu.py` 守护托盘菜单结构。

## 39. 机器可执行架构守卫（`tests/test_architecture.py`）与 `redis cmd --command` 契约修复

- **背景**：仓库在 `AGENTS.md`、`docs/ARCHITECTURE.md` 与历次 ADR 中沉淀了大量横切架构铁律（分层无 GUI 依赖、`paramiko` 延迟导入、`core/` 与 `cli_app/` 严格 DAG、`DEFAULT_SETTINGS` 全量登记、基础设施单一权威源、凭据不入安装包、UI 面板 `QueueDrainer` 与 `refresh_theme()` 契约、CLI 参数不得覆盖 `Result.command`），但此前仅靠人工评审维护，容易在多 Agent 并行演进中回归。
- **决策**：① 新增纯标准库 AST + 契约单测套件 `tests/test_architecture.py`（自动随 CI `unittest discover` 执行），将上述 11 条核心架构边界固化为机器门禁。② 在首次执行该门禁时即暴露并修复了一处潜伏缺陷：`redis cmd --command` 此前未指定 `dest`，导致覆盖 `Result.command`（使 `--json` 返回 `"command": "PING"` 而非 `"redis.cmd"`，并在 `docs/CLI.md` 留下错误默认值 `redis.cmd`）；已改为 `dest="redis_command"` 并重生成 `docs/CLI.md`。
- **影响**：后续任何新增代码若引入循环依赖、遗漏 `DEFAULT_SETTINGS`、跨层导入 `tkinter`/`ui`、散落 `CREATE_NO_WINDOW`/`icacls`、手写 `_drain` 循环或覆盖 `dest="command"`，CI 将在数秒内直接拦截。

## 40. 退出 / 重启路径必须「一定关掉窗口、一定退出 mainloop」

- **背景**：运行日志（2026-12-02 21:33~21:57）连续出现「正在重启 phpvm」/「用户退出 phpvm」紧跟 `[ERROR] [ui] 界面回调异常：TclError：can't delete Tcl command`，而 `mainloop()` 始终没返回：根窗口销毁在 `Misc.destroy` 删除失效 Tcl 命令处中断 —— 主窗口残留、单实例互斥体被旧进程一直占着，于是「重启」拉起的新实例等满 5s 写「phpvm 已在运行，本次启动已退出」（用户看到的就是「重启没反应」），旧实例也再退不掉（每次重试只剥掉一层嵌套父控件，要点很多次才可能成功）。
- **决策**：① `MainWindow.destroy()` 先用裸 `tk.call("after", "cancel", id)` 撤掉挂起定时器（**不用** `after_cancel`：它会删掉属于子控件的 Tcl 命令却不清其 `_tclCommands`，正是这个 `TclError` 的成因），再**逐个子控件** try/except 销毁：失败的清空 `_tclCommands`、从 `children` 摘除并尽量销毁其 Tk 窗口，绝不让单个控件把整体退出带崩；根窗口销毁失败也只记日志。② 末尾 `quit()` 兜底，即使窗口没销毁成功也让 `mainloop()` 返回、进程能退出并释放单实例锁。③ `_real_quit()` 用 try/finally 包住 `destroy()` 并同样 `quit()`；`_on_close()` 增加「选择框已打开」幂等守卫，避免阻塞式 `wait_window` 弹窗叠加出残留窗口。④ `tests/test_main_window_smoke.py` 补两条回归：注入「已从解释器删除但仍在命令表里」的命令后 `destroy()` 仍须关窗；`destroy()` 抛错时 `_real_quit()` 必须调用 `quit()`。
- **影响**：退出/重启对单个控件状态损坏免疫，重启不再因旧进程赖着不退而失效。极端情况下会留下一个已从 `children` 脱钩的控件对象（进程随即退出），并新增 4 条日志文案（`i18n/*/13a_runlog.json`）。

## 41. posix 下 php-cgi 多 worker（同一端口并发处理）

- **背景**：每个 PHP 版本此前只启动一个 `php-cgi -b 127.0.0.1:<port>` 进程，而 php-cgi 单进程一次只处理一个 FastCGI 请求 —— 同一版本上的所有站点共用一个执行槽位。2026-12-03 用真实 nginx → FastCGI 链路实测（PHP 8.5.10 / `usleep(300000)` / 4 并发）：单进程墙钟 **1.224s**（各请求 0.31/0.62/0.92/1.22），`PHP_FCGI_CHILDREN=4` 时 **0.307s**（0.30×4），8 并发 0.609s（按 worker 数排队）。Laravel 页面并行发起多个 XHR 时，现状是串行排队。
- **决策**：① 新增 `settings.php_workers`（**必须在 `DEFAULT_SETTINGS` 登记**），默认 4，钳制 0–16，0/1 表示单进程（旧行为）；Windows 版 php-cgi 不支持 fork，`worker_count()` 在 Windows 恒为 0、不注入环境变量。② `core/process_utils.start_hidden()` 增加可选 `env` 参数（与当前环境合并，None 表示完全继承），唯一调用方 `PhpManager.start()` 按 `worker_count()` 注入 `PHP_FCGI_CHILDREN` 与 `PHP_FCGI_MAX_REQUESTS=1000`（worker 处理一定请求后由 master 重新 fork，避免长期驻留累积内存）。③ `PhpManager.stop()` 改为按轮清理：多 worker 时同一端口有多个 PID，且 master 会在子进程退出后立刻补 fork，只杀一轮会「越杀越多」；现按「杀一轮 → 失效缓存 → 重新取端口 PID」循环，最多 3 轮。④ `get_status()` 的多 PID 判定无需改动（按端口列出全部监听进程，取第一个存活的、且命令行含 php-cgi 者）。
- **影响**：posix 上同一 PHP 版本的并发请求不再排队，代价是该版本多占 N 份 php-cgi 常驻内存（含各自的 opcache）；`PHP_FCGI_MAX_REQUESTS` 触发的 worker 轮换对端口监听无影响，崩溃看护（`crash_watchdog` 走 `get_status`）不会把轮换误判为崩溃。Windows 行为完全不变（仍单进程），待后续「多监听 + nginx upstream 池」方案再补齐。`tests/test_php_manager.py` 覆盖 worker 数解析与按轮停止，`tests/test_process_utils.py` 覆盖 env 合并语义。

## 42. MCP 只读工具通道（`phpvm mcp serve`，stdio JSON-RPC）

- **背景**：`cli.py` 早已是稳定的 AI / 脚本通道（`schema --json` 自描述、单一 JSON 文档、写操作 `--dry-run`），但主流 AI 客户端走 MCP（Model Context Protocol）。把既有只读能力再包一层协议的成本，远低于为 AI 另写一套接口；同时竞品已把 "AI-native / MCP" 当卖点。
- **决策**：① 新增 `core/mcp.py`（纯标准库）：`initialize` 协议版本协商（2024-11-05 / 2025-03-26 / 2025-06-18，未知回落到 2024-11-05）、`ping`、`tools/list`、`tools/call`，逐行 JSON-RPC 与 -32700 / -32600 / -32601 / -32602 错误码；**不依赖 `cli_app`**，工具执行由调用方注入。② `cli_app/cmd_ai.py` 定义 8 个**只读**工具（`phpvm_env` / `phpvm_sites` / `phpvm_site` / `phpvm_diagnose` / `phpvm_health` / `phpvm_access_logs` / `phpvm_access_report` / `phpvm_config_get`），每个工具只是一条 argv，执行走同一套 `build_parser()` + 处理器，输出与 `--json` 完全一致，命令演进时不会漂移。③ 只读边界：创建 / 删除 / 启停 / 写配置**不注册**，测试断言 argv 不含写动词；写操作仍须人显式跑 CLI。④ stdout 是协议流：工具执行期间的意外 `print` 用 `redirect_stdout` 吞掉，日志只写 stderr；`serve` 结束用 `SystemExit(0)` 退出，避免 `main()` 再渲染一次结果。
- **影响**：`docs/CLI.md` 新增 `mcp serve`；`AGENTS.md` 增加接入与边界说明，README 中英文同步。无后台进程（客户端关闭 stdin 即退出），不改变任何写路径。

## 43. Linux 服务器站点布局走发行版惯例，不做成宝塔克隆

- **背景**：ADR 30 已能在 Linux 上用 systemd 启停发行版 nginx/php-fpm，但建站仍写自定义 `<prefix>/vhost`，且 PHP 只扫 WNRP/brew 的 php-cgi。真实 Debian/Ubuntu（`sites-available` + `sites-enabled` symlink）与 RHEL（`conf.d/*.conf`）上站点落不到发行版 include 路径，系统 PHP-FPM 也不出现在版本列表；用户期望「像宝塔那样管 Linux 服务器」，但 phpvm 仍是桌面/本机 WNRP 工具，不能也不该做成完整宝塔（FTP / 防火墙 / 计划任务 / 一键 LNMP 安装包均超出边界）。
- **决策**：① 新增 `core/nginx_layout.py`：仅 `NginxManager.mode == "system"` 时自动探测布局（`sites-enabled` > `conf.d` > 回退 `vhost/`）；`settings.nginx_site_layout`（auto/vhost/sites-enabled/conf.d）可强制，须在 `DEFAULT_SETTINGS` 登记。② Debian：配置写入 `sites-available`，启用靠 `sites-enabled` 相对 symlink，禁用摘链（不改名为 `.disabled`）；RHEL：直接写 `conf.d`。③ **不自动改发行版 `nginx.conf`**：主配置已 include `sites-enabled/*` / `conf.d/*.conf` 即视为 covered；未覆盖只报告，不注入自定义 `vhost/` include（避免与 apt/yum 升级冲突）。④ 系统 PHP-FPM：`PhpManager` 额外扫描 `/usr/sbin/php-fpm*`，`backend=fpm` + `socket=/run/php/phpX.Y-fpm.sock`；建站 / 切 PHP 的 `fastcgi_pass` 优先 `unix:` socket；无 systemd unit 时拒绝进程直管启动。⑤ systemd：`php82` 自动推导 `php8.2-fpm.service` 等候选；`LoadState=not-found` 不再误判为存在；`services systemd-status` 附带按版本的 `php_units`。⑥ 明确不做：防火墙 / FTP / cron / 远端常驻 agent / 打包 unit / 静默 sudo —— 远端管理继续走既有 SSH 面板（ADR 24）。
- **影响**：开发机（WNRP/brew）行为不变；Linux 服务器上 `env --json` 的 `nginx.layout` / `php[].backend|socket` 可自检。`tests/test_nginx_layout.py` 守探测、symlink 启停、发行版主配置不改写、socket 模板与 unit 推导。后续若要「宝塔式」文件/计划任务，须另立 ADR 并回答提权与零驻留纪律。

## 44. 每站点 FPM pool 只写 pool.d 文件；托管证书可续签，不碰 ACME

- **背景**：ADR 43 让系统 PHP-FPM 能被发现并用于建站，但多站点仍共享同一个 www pool，资源隔离与排障都弱；宝塔常见的「每站点一个 pool」若做成自动建 systemd unit，又与 ADR 31「不创建 unit」冲突。同时 ADR 27 的 `certs list` 刻意只读，但 phpvm 自己用 mkcert/openssl 签在 `ssl_dir()` 里的本地证书过期后，用户没有 CLI 续签入口。
- **决策**：① **FPM pool**：新增 `core/fpm_pool.py`，默认 `settings.fpm_pool_backend=off`；切 `file` 后才把 `phpvm-<site>.conf` 写入 `settings.fpm_pool_dir`（空则探测 `/etc/php/X.Y/fpm/pool.d` / `/etc/php-fpm.d`），listen 专属 unix socket（`settings.fpm_pool_socket_dir`，默认 `/run/php`），user/group 可配；写前 `.bak`，成功后把站点 `fastcgi_pass` 切到该 socket，再尽量 `systemctl reload` 对应 php-fpm（权限不足只报告）。**不创建 systemd unit、不 sudo、不改 php.ini**。登记表落 `settings.site_fpm_pools`。CLI：`site pool-status/get/set/clear`（写操作 `--dry-run`）。② **证书续签**：`cert_manager.renew_site_cert` 只允许 `ssl_dir()` 下的托管路径，备份后强制重签（mkcert > openssl）；CLI `certs renew <domain> --yes`（`--dry-run` 可预览）。**不接 Let's Encrypt / ACME、不改系统证书库、不改 vhost**（路径不变，nginx reload 即可）。`certs list` 仍只读（ADR 27 不变）。
- **影响**：开发机默认不受影响（backend=off）。Linux 服务器需运维保证 phpvm 对 pool.d 有写权限，并对 php-fpm reload 有 polkit/root。`tests/test_fpm_pool.py` 守渲染、dry-run、写切 fastcgi、清除回退与证书路径白名单。FTP / 防火墙仍不做；远端文件浏览见 ADR 45。

## 45. SSH 远端文件走按需 SFTP，读优先、写操作显式确认

- **背景**：Linux 服务器场景需要看远端配置 / 日志 / 小文件，但不想引入 FTP、远端 agent 或第二套传输栈。若把「文件管理器」做成面板常驻连接或自动轮询，会打破 ADR 24 ⑦ 的零驻留纪律；若允许任意覆盖 / 递归删除而无门控，误操作成本过高。
- **决策**：① 复用 `core/ssh_manager.open_sftp()`（同一 paramiko 连接 / 指纹 / 凭据纪律），业务在 `core/ssh_files.py`；CLI `ssh file ls|stat|cat|get|put|mkdir|rm`，主机解析与 `ssh host` 相同。② **读优先**：`ls` / `stat` / `cat` / `get` 不改远端；列表默认 500 条可分页并标 `truncated`；`cat` 默认 256 KiB、`get`/`put` 默认 32 MiB，超限失败或截断。③ **写受控**：`put` / `mkdir` / `rm` 支持 `--dry-run`；覆盖已有文件与删除必须 `--yes`；`rm` **不递归**（空目录走 `rmdir`，非空失败）；不做远端编辑器、不做批量同步、不做 tar/zip 管道。④ 首次连接仍须 `--trust-host`；密码 / 口令只经既有 stdin / 面板路径；不装 agent、不轮询、不缓存远端树、不新增 MCP 写工具。⑤ GUI 嵌在既有 SSH 面板 Notebook「远端文件」页（`ui/ssh_files_pane.py`，由 `ui/ssh_panel.py` 承载）：共用主机选择 / 指纹确认 / 凭据门禁与 worker 队列；**切主机或 `auto_refresh` 不自动连 SFTP**，用户点「刷新」才 `ls`；上传覆盖与删除走对话框确认（对齐 CLI `--yes`）。
- **影响**：`tests/test_ssh_files.py` 守假 SFTP 门控；`tests/test_ssh_files_pane.py` 守路径工具与面板契约。任何「打开面板就扫全盘」或「静默信任后自动上传」属回退，需先改本 ADR。FTP / 防火墙 / cron 仍不做。

## 46. 共享 UI 组件的 StringVar 生命周期，与实心按钮的禁用态配色

- **背景**：逐页截图走查发现两处系统性视觉缺陷。① **13 个页面的标题/副标题是空白**：面板普遍写成 `w.PageHeader(self, ...)` 丢弃返回值，`PageHeader` 实例被 GC 后其 `tk.StringVar` 析构会删掉 Tcl 变量，`textvariable` 随即失效；只有保存了引用的总览与插件页标题正常，所以问题长期像是「某些页面忘了写标题」。② **PHP 页未选中版本时「启动/停止/重启」是没有文字的空灰块**：`Accent/Danger` 只把 disabled 背景映射成 `gray`，前景落到 clam 默认 `#999999`，灰底灰字对比度约 1.1:1。
- **决策**：① 共享组件的 `StringVar` 一律同时挂到其容器控件上（`frame.title_var` / `frame.subtitle_var` / `frame.hint_var` / `frame.health_var`），让变量活到控件销毁；**不要**用 `frame.owner = self` 反向引用——那会形成循环引用、把 `StringVar.__del__` 推迟到 gc 线程，反而刷 `RuntimeError: main thread is not in main loop`（实验比对过）。② 实心按钮（`Accent` / `Danger`）的 disabled 必须**成对**给背景与前景（`btn_pressed` + `text_dim`），并让普通 `TButton` 的禁用底色与之对齐，避免同一条工具栏出现白底/灰底两种禁用态。
- **影响**：`ui/widgets.py`（`PageHeader` / `EmptyState` / `HealthBanner`）与 `ui/theme.py`（`TButton` / `Accent` / `Danger` 的 `style.map`）固化上述约定；新增同类共享组件按同样方式持有变量。同一轮呈现精修还包括：主窗口应用栏（产品名 / 根目录 / cmd php 状态）降级为轻量栏（去掉白卡片与强调竖条、字号降到 12px 次要色，下方以 1px 细线分界），让每页的页面标题成为唯一焦点；总览「全部停止」改用新增的 `DangerOutline.TButton`（描边红字），与实心「全部启动」拉开权重，避免最危险的操作最显眼；总览空列表的显隐**每次渲染都校正**（不以 `winfo_ismapped()` 为前提），并在空态给出可点动作（崩溃 → 运行日志、日志 → 刷新），同时给 `EmptyState` 一个最小高度（其内容用 `place` 居中，req 仅 1px）；深色主题的 `text_dim` / `gray` 整体上调一档（`#A0A7B4`→`#B4BBC7`、`#6E747D`→`#8A929E`），保证 8~9px 小字在深底上可读。总览服务卡 4 个以内走 2×2（原固定 3 列排成 3+1 留空洞）、卡片标题不再重复成「PHP php」「Redis Redis」、告警按文案聚合成「… ×N」（原 42 条里 34 条是同一句）、PHP 页未选中时「常用指标」只留一行提示、运行日志表格补横向滚动条并给详情区空态提示。

## 47. 数据库连接默认只读；读写模式按连接显式开启，写入先审计、整表二次确认

- **背景**：ADR 28 只开放了只读浏览与自由只读 SQL，写路径要求「先落审计」但未落地。用户需要在面板里直接改数据（编辑单行、删行、执行 INSERT / UPDATE / DELETE），同时不能让「误点一下就改库」或「一条无 WHERE 的语句删光整表」发生，也不能让一个连接的写权限误伤其它只读连接。
- **决策**：① **访问模式按连接存储**：`db_connections.json` 每条连接带 `access_mode`，取值 `readonly`（默认）或 `readwrite`；缺省与非法值一律按 `readonly` 处理（`store._access`）。`readonly` 下 Driver 层直接拒绝写入（`ReadOnlyError`）：SQLite 以 `mode=ro` + `query_only` 打开，MySQL 的 `execute_write` 不执行。② **切换为读写必须显式确认**：GUI「编辑连接」切到读写时弹警告框；CLI 需 `db conn add|update --access readwrite --yes`，缺 `--yes` 拒绝且不落盘。读写连接在树上以 `⚠` 前缀与「读写」标签标识，SQL 编辑器顶栏显示「读写模式 · 写入需确认」徽标并用红色边框区分。③ **写入只有一个入口**：`facade._run_write`，顺序固定为 `audit.append(pending)` → 执行 → `audit.append(ok|error)`；pending 审计写失败则**中止写操作**（`audit_failed`），ok 审计失败只给警告（写已生效）。`dry-run` 只生成将执行的语句，不触库、不写审计。④ **语句分类由 `core/db/sql_guard.py` 统一判定**：多语句一律拒绝；`INTO OUTFILE / DUMPFILE` 禁止；只放行 `INSERT / UPDATE / DELETE / REPLACE`（含 `WITH … DELETE` 这类 DML）；`UPDATE` / `DELETE` 无 `WHERE` 视为整表，需 `--allow-full-table` 或 GUI 二次确认。**不开放 DDL**。⑤ **行级编辑只按主键**：`build_update` / `build_delete` 只接受覆盖全部主键列的条件，无主键表拒绝行级操作（应改用带 WHERE 的 SQL）；单次删除上限 500 行（`MAX_ROWS_PER_DELETE`）；MySQL 行操作附带 `LIMIT`；字面量 MySQL 侧走 `_utf8mb4 X'<hex>'`，SQLite 侧走绑定参数，不做字符串拼接。⑥ **MySQL 影响行数同会话读取**：`execute_write` 以「语句 + `SELECT ROW_COUNT()`」在同一会话执行，不跨连接读取。⑦ **MySQL 文本往返**：查询走 `mysql --batch`（**不加 `--raw`**），单元格里的换行 / 制表符 / 反斜杠由客户端转义，`_parse_batch` 按字面切行列并还原；stdout 按字节读取（text 模式的通用换行会把裸 CR 当成换行而错位）。字段数与表头不一致即抛 `parse` 错误，**不静默截断或补空**。连接后显式 `SET NAMES utf8mb4`：8.x 客户端连 5.7 服务端时连接字符集会协商为 utf8（mb3），4 字节字符（emoji）会被读成 `?`。多行文本单元格在行编辑对话框中只读，因为无法可靠回写。
- **影响**：读写能力**按连接**开启，不是全局开关，也不是 SQL 编辑器的开关；只读浏览与自由只读 SQL 的行为不变。写操作以 `dml.<verb>` 写入 `db_audit/`（含 op_id、表、影响行数、是否 dry-run、是否已确认）。面板与 CLI 的写路径只能经 facade 的 `execute_sql_write` / `update_row` / `delete_rows`，不得直调 Driver。行编辑只提交真正改动的列（`ui/db_panel.py::changed_row_values`）。已知限制：MySQL 的 `UPDATE` 影响行数按「实际改变的行」计，值未变时返回 0，属 MySQL 默认语义；界面以「期望 1 / 可能已被修改」提示而非报错。`tests/test_db_write.py`（facade / Driver / 审计 / 语句构造）、`tests/test_db_write_ui.py`（门禁、徽标、行按钮启停与删除流程）、`tests/test_db_cli.py`（`--yes` / `--dry-run` / `--allow-full-table`）守住上述边界；`tests/test_db_mysql_parse.py` 用真实 mysql 客户端的字节样例守住 ⑦（转义还原、CRLF、错位即报错、argv 不含 `--raw`、含 `SET NAMES`）。发布前另用 MySQL 5.7 真机回归：多行 / emoji / 裸 CR / NUL / 反斜杠单元格读回一致，按主键改删只命中目标行。

## 48. 弱网模拟默认只走本机站点中继；系统级整形须确认、限时并自动恢复

- **背景**：本地开发需要复现海底光缆故障一类的弱网（出口带宽极低、高延迟、严重丢包）。直接改系统网络会影响整机，且进程异常退出后可能把机器留在限速状态。
- **决策**：① **默认站点模式**：`core/net_sim.py` 在 `127.0.0.1` 上提供 TCP 中继，把字节转到本机 nginx 的 80 / 443，保留 `Host` 与 TLS。访问地址为 `http://<域名>:<模拟端口>/`，域名只从 vhost 的 `server_name` 读取。不改系统网络，不需要管理员权限。② **丢包近似**：用户态不能丢弃单个 IP 包。站点模式按概率把一段数据额外延迟约一个重传间隔；丢包率不低于 20% 时，再按较小概率关闭连接以模拟超时。状态中写明这是近似。③ **系统模式**：macOS 用 `dnctl` pipe 与 pf 锚点 `phpvm_netsim`，应用前保存当前规则，恢复时重新载入；Linux 用默认路由网卡上的 `tc netem`，应用前保存 root qdisc 类型并在恢复时还原。Windows 系统模式返回不支持。④ **确认与时限**：系统模式 CLI 必须 `--yes`，并支持 `--dry-run`；GUI 先确认。默认 600 秒，最长 3600 秒。到期后恢复。启动 phpvm 或 CLI 时，若模拟已到期，或系统模式的看护进程已退出，则恢复并清理状态。`netsim restore` 可主动撤销。不在开机时自动开启系统模式。⑤ **提权范围**：仅 macOS 系统模式在用户确认后弹出管理员授权，命令只由已校验参数生成。这是对「提权只用于 hosts」的有限扩展。Linux 无权限时不提权，提示使用 sudo。
- **影响**：面板 `ui/plugins/net_sim_panel.py` 与 CLI `netsim presets|status|start|stop|restore` 共用上述入口。运行期文件 `net_sim.json`、`net_sim.stop` 与 pf 快照不入库。站点模式在 Windows 上探测 / 结束中继进程走 `process_utils`，因为 `os.kill(pid, 0)` 会直接结束进程，且没有 `waitpid` / `WNOHANG`。`tests/test_net_sim.py` 覆盖参数校验、中继转发与限速、系统模式的确认与命令计划；测试不在本机真实启用系统模式。

## 49. 网站入侵检测默认只读；隔离与封禁必须确认

- **背景**：本机站点目录可能被写入 WebShell，访问日志里也会留下扫描和注入痕迹。自动删除或自动封禁容易误伤正常文件和本机访问。
- **决策**：① **扫描只读**：`core/site_guard.py` 只扫描 vhost `root` 下的脚本文件，不接受任意路径；跳过 `.git`、`node_modules`、`vendor`；符号链接解析后必须仍在站点根目录内；每个文件最多读取 256 KB，不执行文件内容。② **隔离可恢复**：确认后且内容哈希仍与扫描结果一致时，才把文件移到数据目录 `site_guard/quarantine/`。恢复时若原路径已有文件则拒绝覆盖。彻底删除只作用于隔离区文件，并且需要确认。③ **日志检测只读**：只读取 nginx 日志目录中的访问日志尾部，按来源汇总路径穿越、敏感文件探测、注入特征、扫描器标识和异常高频失败。④ **封禁需确认**：只允许封禁最近一次日志检测中出现的地址，拒绝回环地址和未指定地址。规则写入 phpvm 自己的 nginx 片段，并在站点配置中加入受管 include；写入前备份，`nginx -t` 失败则回滚。不自动封禁，也不在启动时自动扫描。CLI 支持 `--dry-run`，隔离、恢复、删除和封禁需要 `--yes`。
- **影响**：面板 `ui/plugins/site_guard_panel.py` 与 CLI `guard scan|quarantine|restore|purge|logs|blocks|block|unblock` 共用上述入口。`site_guard/` 不入库。`tests/test_site_guard.py` 覆盖规则命中、越界拒绝、哈希变化、恢复不覆盖，以及未确认时不写配置。

## 50. 开源许可证选定 MIT

- **背景**：仓库公开但根目录没有 `LICENSE`，无任何版权声明，外部无法合规使用或二次分发；调研（`local/开源许可证调研.md`，2026-10-08）已确认按「允许闭源二次分发、不需要专利与商标条款」拍板 MIT，且项目零第三方运行时依赖、无 vendored 代码、源码随包分发，不存在许可兼容包袱。作者为单人（提交全部为 `mouc`），存在外部贡献后再改许可需全体同意，公开发布第一个 Release 前是定许可的最低成本窗口。
- **决策**：① 根目录新增 `LICENSE`（MIT 全文，`Copyright (c) 2026 mouc`）。② `README.md` 与 `README.en.md` 各加一节许可证说明并链到该文件。③ **不**给源文件加 SPDX 头：40+ 文件的噪音与「可生成的部分不手写」原则（ADR 12）相悖。④ 不引入 `NOTICE`（MIT 无此义务）。
- **影响**：他人可自由使用、修改、再分发与闭源商用，只需保留版权与许可声明；MIT 不含专利明示授权与商标条款，将来在意「改名换皮」应另走商标而不是换 copyleft。许可证不改变任何代码、依赖与打包流程（`packaging/build.py` 分发源码，MIT 的「提供源码」义务天然满足）。

## 51. 磁盘配额可用性只看 helper，不再要求 cgroup v2

- **背景**：`core/disk_quota.py::available()` 原先直接委托 `quota_hard.available()`，而后者把「Linux + cgroup v2 + helper」三件事绑在一起作为可用性前提。磁盘 project quota 只依赖 helper 跑 `xfs_quota`（`disk-probe` / `disk-show`），与 cgroup 无关；结果是纯 XFS/ext4 或没有 cgroup v2 的 Linux 服务器上，只读探测被误判成「不可用」，磁盘配额 P2a 的能力被 cgroup 前提绑架。治理台账（`docs/GOVERNANCE.md` §7）已将此项列为待确认的语义变更。
- **决策**：① 在 `core/quota_hard.py` 拆出两个内部前提：`cgroup_available()`（Linux + `/sys/fs/cgroup/cgroup.controllers`）与 `helper_available()`（helper 存在且可执行），`available()` 保持原契约（两者都满足）不变。② `core/disk_quota.py::available()` 改为「Linux + `helper_available()`」，**不检查 cgroup v2**。③ helper 调用入口不变：`disk_quota._invoke()` 仍通过 `quota_hard.invoke_helper(..., available_fn=available)` 走 `sudo -n`，白名单与动作集不变。
- **影响**：无 cgroup v2 的 Linux 也能做磁盘配额的只读探测；cgroup 硬限制（`site quota-hard-status`、`settings.quota_backend=hard`）语义不变，仍要求 cgroup v2 + 显式 unit。`tests/test_disk_quota.py` 的补丁点从 `quota_hard.available` 改为 `quota_hard.helper_available`，并新增「无 cgroup v2 仍可用」「缺 helper 不可用」「非 Linux 不可用」三条用例；同时把既有断言改成语言无关，避免英文 locale 下误红。

## 52. 第三套暗紫主题 + 自绘外壳；macOS 透明标题栏（`-stylemask`），Windows 保留原生标题栏

- **背景**：界面美化调研（`local/界面美化调研.md`，不入库）比较了 CustomTkinter / ttkbootstrap / Pillow 等方案，均与「零第三方依赖、仅标准库 + tkinter」冲突；而 `clam` 的 ttk 控件无法做圆角与渐变。最终拍板 B 方案：在现有 Tk 基础上用 Canvas 自绘外壳与关键控件，并新增第三套主题（保留浅色 / 深色）。
- **决策**：① `core/theme.py` 新增 `AURORA`（暗紫）调色板，与 `LIGHT` / `DARK` 共用全部角色键（含新增的外壳与插画角色：`gradient_top` / `gradient_bottom` / `sidebar_*` / `hero_*`）；`MODES` 包含 `aurora`，别名 `purple` / `violet` / `midnight` / `暗紫`，`settings.theme` 三套主题加 `system` 均可持久化。② 主窗口改用 `ui/widgets.py::AppBar`（渐变 Canvas 自绘产品名、根目录、cmd php 状态与圆角「切换」按钮）+ `ui/nav.py::SideNav` 的 Canvas 自绘圆角浮动侧栏（矢量图标、选中胶囊、状态圆点、悬停、滚轮、↑/↓/Home/End 键盘切页；保留 `add/insert/tabs/index/select/select_key/restore/current_key/current_page/set_state` 与 `winfo_ismapped()` 语义）。③ 总览顶部改为 `HeroBanner`（欢迎大标题 / 副标题 / 插画显示器 / 带光晕的圆形「全部启动」按钮调用 `services.start_all()`），`EmptyState` 增加统一圆角徽标；其余页面通过 `ui/theme.py` 样式与调色板角色统一观感。④ macOS + Tk 9 在 `geometry()` 之前设置 `-stylemask "titled fullsizecontent closable miniaturizable resizable"` 并隐藏标题文本（`ui/theme.py::enable_fullsize`），顶部按 `window_inset()` 留出红绿灯高度；Windows / Linux / 旧版 Tk 静默回退原生标题栏（观感分叉是已接受的取舍）。⑤ 不做真模糊 / 半透明背景，不引入 Pillow / 第三方 UI 库。
- **影响**：切换主题仍由 `ui/theme.py::apply_mode` 统一完成（颜色映射 + 控件 `refresh_theme()` 钩子；`is_dark()` 把暗紫计入深色系）；新增 Canvas 自绘控件必须实现 `refresh_theme()` 并在其中重读角色色。`tests/test_theme.py` 守三套色板键一致与暗紫解析，`tests/test_nav.py` 改守 Canvas 侧栏行为（点页/点分组/键盘/状态点/主题重绘/分组标题译文）；设置页与菜单的外观选项由 `THEME_MODES` 自动带出第三套主题（四语词条在 `i18n/*/12b_theme.json`）。

## 53. Linux 非 root 的 nginx -t 权限失败不视为配置错误；发行版 Redis 纳入发现

- **背景**：Ubuntu/Debian 上普通用户执行 `nginx -t` 时，配置语法可以通过，但打开 `/run/nginx.pid`、读写 `/var/log/nginx/*.log`、绑定 80 端口会得到 `Permission denied`，nginx 仍打印 `test failed`。phpvm 把这当成配置失败，建站 / 切 PHP / 配额写入会全部回滚。同期 Linux 服务器上 Redis 只扫 WNRP / Homebrew 目录，发行版 `redis-server` 不会出现在实例列表，systemd 后端也就编排不到它。`_pid_path()` 还固定读 `<prefix>/conf/nginx.conf`，system 布局主配置在 `<prefix>/nginx.conf`。
- **决策**：① `nginx -t` 退出码非 0 但输出含 `syntax is ok`，且全部 `[emerg]` 都是 `Permission denied` / errno 13 时，视为配置检查通过，返回不含 `failed` 的成功文本（调用方一律用 `successful` 且不含 `failed` 判定）。真正的语法错误、端口占用等仍失败。不为此提权、不改发行版 pid/日志路径。② `_pid_path()` 改读 `main_conf`；system 布局缺省 pid 为 `/run/nginx.pid`。③ posix 上若 PATH 或 `/usr/bin` `/usr/sbin` 有 `redis-server`，且尚未被 WNRP/Homebrew 实例覆盖，则追加名为 `redis` 的实例，配置依次找 `/etc/redis/redis.conf`、`/etc/redis.conf`；Ubuntu 上 `/etc/redis` 对普通用户不可读时，只要目录存在仍记下该默认路径。④ 写站点目录、启用目录、FPM pool 目录前先检查当前用户是否可写；不可写时返回「当前用户、路径、需要该目录写权限」；`site create --dry-run` 与 `site pool-set --dry-run` 仍成功，并把同一说明放进 `warnings`。不为此静默 `sudo`。
- **影响**：非 root 管理发行版 nginx 时，配置写入不再被 pid/日志/特权端口的权限检查误杀；以 root 或 systemd 跑 `nginx -t` 的路径不变。Linux 服务器 `env` / 一键启停能看到发行版 Redis。写 `/etc/nginx/sites-available` 仍需目录写权限；缺权限时先说明是谁、哪条路径、缺什么，再让运维授权或改用有权限的账号执行写入。`tests/test_nginx_manager.py`、`tests/test_redis_discover.py`、`tests/test_vhost_manager.py`、`tests/test_fpm_pool.py` 守上述判定、发现与权限说明。

## 54. Linux 发行版 PHP-FPM 的自检、状态与扩展按发行版惯例处理

- **背景**：GNU `ps -axo pid=,command=` 会把 pid 右对齐，命令行快照把前导空格当成解析失败，posix 上按进程判断 nginx / PHP-FPM 是否在跑会得到空表。系统 PHP-FPM 进版本列表之后，若干本机路径仍按 Windows / php-cgi 假设工作。`php check` 对 `php-fpm` 执行 `-r`，FPM 不接受该参数，自检把用法说明当成配置加载失败；CLI 里 `php check` 还因循环变量覆盖导入模块而直接崩溃。无 systemd 时 FPM 状态仍按 `config.ports` 的 TCP 端口探测，而发行版 FPM 听 unix socket。Debian/Ubuntu 扩展在 `conf.d` / `mods-available`，主 `php.ini` 没有 `extension=` 行，扩展列表因此是空的。发行版 Redis 配置、Nginx 启动、邮件捕获写 `php.ini` 在权限不足时只给出原始系统错误，或把启动失败报成成功。
- **决策**：① `get_process_cmd_snapshot` 先去掉行首空白再拆 pid 与命令行。② 版本自检对 FPM 用 `php-fpm -v/-m`，配置加载改用同系列 CLI `php -c <fpm php.ini> -r`。③ 没有 systemd unit 时，FPM 是否在跑看对应 `php-fpm` 进程，不看 TCP 端口；启停仍只走 systemd，systemd 未运行时说明 `systemctl is-system-running` 的状态。④ 已启用扩展合并 `php.ini` 同级 `conf.d`；本地扩展列表在没有 `ext/*.dll` 时读 `mods-available`。启停扩展不改发行版 mods，提示用软件包或 `phpenmod`。⑤ 读不了 Redis 配置、写不了 FPM `php.ini`、非 root 启动发行版 Nginx 因权限失败时，说明当前用户、路径和所需权限，不提权。⑥ `nginx start/reload`、`redis start`、`services start-all` 在目标仍未运行时返回失败，退出码 1。
- **影响**：Linux 上 `php check`、`php ini`、`php ext-list` 能反映发行版 FPM；容器里没有 systemd 时状态不再误报，启停仍要求 systemd。缺权限的启动 / 写配置会失败并说清原因。`tests/test_process_utils.py`、`tests/test_health_monitor.py`、`tests/test_php_manager.py`、`tests/test_php_extension.py`、`tests/test_redis_discover.py`、`tests/test_nginx_manager.py`、`tests/test_log_sources.py` 守这些行为。

## 55. TALL / SPA 开发态检查做成四个只读插件，不接管 Node 与队列进程

- **背景**：本机站点已经是 Laravel + Livewire + Vite，以及独立的 SPA 产物目录。开发时常见的偏差是：Vite 没起来但 `public/hot` 还在、Service Worker 被模板里的 `expires 30d` + `immutable` 缓存、队列进程没开、SPA 的 `/api` 没反代。这些都不该做成 Node 进程管理器、自动跑 `package.json` 脚本，或替用户改 nginx。
- **决策**：新增 `front_dev` / `pwa_ready` / `laravel_workers` / `spa_pair` 四个内置插件。站点来源与巡检相同，只认 vhost `server_name`；项目根只看文档根及其上一级的标志文件，不把 `.phpvm.json` 当命令或 URL。`front_dev` 只读 `hot`、构建清单和回环端口。`pwa_ready` 的 GET 路径只能是文档根里实际存在的白名单文件名，不跟随重定向、不走系统代理。`laravel_workers` 只读进程快照，不启动也不停止 queue / schedule。`spa_pair` 只报告配对和 `/api` 反代，不写 vhost。四个插件都无后台进程；新装写入 `disabled_modules`，已有该键的配置不覆盖。
- **影响**：CLI 为 `front report`、`pwa report`、`workers list`、`spa report`。面板实现 `auto_refresh()` / `refresh_theme()`，自动刷新分别按 30s / 60s 节流；共用表格壳是 `ui/plugins/scan_table.py`，首次刷新必须等 `self.shell` 赋值完成。`tests/test_front_dev.py`、`tests/test_pwa_ready.py`、`tests/test_laravel_workers.py`、`tests/test_spa_pair.py`、`tests/test_scan_panels.py` 守判定口径与面板可构造。已有 `disabled_modules` 的升级配置不会自动停用这四个新插件。后续若要代为启动 Vite 或 queue，必须另开显式命令并走确认，不能塞进这些只读刷新路径。

## 56. 界面语言拆为「内置语言 + 可下载语言包」，语言包只装纯数据 JSON

- **背景**：界面原先支持 5 种语言（`en` / `zh_CN` / `zh_TW` / `ja` / `ko`），`core/i18n.py` 的 `LANGS` 同时充当「合法 code」「菜单枚举」与「词条资源目录」，词条只能随安装包分发。新增语种若全部内置会持续放大安装包并迫使每种语言跟发版；而把词条做成可下载资源即可把内置语言与可选语言解耦。本次首批可下载语言包为 `es` / `pt_BR` / `de` / `fr`。
- **决策**：① `core/i18n.py` 区分 `BUILTIN_LANGS`（内置，离线可用）与 `available_languages()`（内置 + 已安装语言包）；`load_language()` 对已安装包从数据目录加载，未安装或损坏时回退 `en`，缺失词条仍回退原文。② 语言包是**纯数据 JSON**（schema / code / name / version / min_app / messages），不含脚本；禁止覆盖内置 code，下载前校验目录条目、大小、SHA-256、schema、代码与 `min_app`，通过后原子写入 `<数据目录>/langpacks/installed/<code>.json`。③ 存储与加载抽到无依赖的 `core/langpack_store.py`（`i18n` 与 `langpacks` 都只单向依赖它，避免循环依赖）；网络目录/下载/安装/更新/卸载集中在 `core/langpacks.py`；目录默认取仓库 `langpacks/index.json`，可用 `PHPVM_LANGPACK_INDEX` 覆盖（支持 HTTPS / file / 本地路径，便于镜像与测试）。④ CLI 新增 `langpack list [--remote]` / `install` / `update` / `remove`（删除需 `--yes`，写操作支持 `--dry-run`）；GUI 在设置页语言下拉旁提供「下载语言包…」对话框，所有网络与写操作在后台线程执行；切换语言仍沿用「保存后重启生效」。⑤ 语言包源文件放在仓库 `langpacks/`（`index.json` + `<code>.json`），与运行期 `langpacks/installed/` 分离并忽略后者；`i18n/_keys.json` 扫描器同时校验 `langpacks/*.json` 覆盖率。
- **影响**：安装包只带内置 5 种语言；es / pt_BR / de / fr 以可下载语言包（SHA-256 校验）交付，安装后出现在菜单与设置页语言下拉中。`core/config.py` 的 `get_lang()` / `set_lang()` 改为按 `available_languages()` 校验；`ui/main_window_menu.py`、`ui/settings_panel.py` 不再静态枚举 `LANGS`。`tests/test_langpacks.py` 守目录/校验和/覆盖保护/卸载/更新/回退链路，`tests/test_architecture.py` 守依赖无环。后续新增语言只需新增语言包文件与目录条目并在扫描器覆盖率内补齐，不再要求发新版程序（界面新增文案仍需同步补齐四个语言包词条、递增 `version`、重算 `msgid_hash` 与目录 `sha256` / `size`，使 `_i18n_scan.py --fail-under=0` 保持通过；如 RSS 插件词条维护将语言包从 `1.0.0` 升到 `1.1.0`）。
