# AGENTS.md

给 AI 编码助手 / 自动化脚本的**操作契约**：本仓库是 phpvm（PHP 版本管理器，Tk GUI + `core/*` 服务层）。
需要查询或改变环境状态时，**用命令行，不要去操作图形界面**。

## 唯一入口

```bash
python3 cli.py <group> <action> [options] --json
```

`cli.py` 无 GUI、完全非交互（只依赖标准库与 `core/*`，不 import tkinter），可在 SSH / CI 下运行。
可选依赖在 `requirements.txt`：SSH 管理用 `paramiko`、RSS 解析用 `feedparser`，均延迟导入；未安装不影响其它模块或 RSS 缓存阅读。

讯脉：`python cli.py rss feeds --json` 查看来源，`rss articles --query PHP` 搜索本地缓存，`rss events --json` / `rss today --minutes 5 --json` / `rss changes --event ID --json` / `rss related --json` 查看事件、预算精选、证据与环境关联；`rss bookmarks --json` / `rss revisions --article ID --json` / `rss review --days 7 --json` 查看收藏、修订和回顾；`rss brief --event ID --question "..."` 生成本地简报与证据问答，`rss watch-natural --event ID --text "..."` 用自然语言设置追踪条件（本地规则解析）。`rss add --url URL`、`rss refresh`、`rss import --file feeds.opml`、`rss export --file new.opml`、`rss watch --event ID --when stable_release`、`rss watch-natural`、`rss ack --event ID`、`rss feedback --event ID --action more`、`rss bookmark --event ID` 等写操作先 `--dry-run`；只有实际刷新请求订阅源。`rss remove --feed ID` 级联删除文章，`rss unwatch --id RULE_ID`、`rss unbookmark --event ID` 执行均需要 `--yes`。导出只新建文件，注意订阅地址可能含私有参数；环境关联只读本地已安装版本及配置中显式授权的项目 `composer.json`，不启动服务、不修改配置。可选 AI 默认关闭，`rss brief --ai` 仅在用户显式请求时联网，密钥只从 `PHPVM_RSS_AI_KEY` 读取，绝不出现在命令行、配置或输出中。静音规则用 `rss filters` / `rss filter-add --name --include [--exclude]` / `rss filter-remove --id --yes` 管理；完整归档用 `rss archive-export --file new.json` / `rss archive-import --file backup.json`（`--merge` 用于多端同步合并），先 `--dry-run`，归档默认只允许导入空库，文件含私有订阅与阅读数据，勿提交仓库。专题用 `rss topics` / `rss topic-create` / `rss topic-add` / `rss topic-events` / `rss topic-export` / `rss topic-import` 管理，专题移除或删除需 `--yes`，导入按 URL/UID/事件键合并；定时刷新可用 `rss refresh --due-minutes N` 由外部计划任务显式调用，不引入常驻进程。`rss discover --url SITE` 只读发现网页声明的 RSS/Atom 地址，不写库、不执行网页脚本；`rss add --url SITE` 仍可登记网站域名，刷新遇到 HTML 时会自动发现并解析真实 feed、把订阅地址更新为解析后的 feed URL。

## 必读第一步

```bash
python3 cli.py schema --json   # 全部命令 / 参数 / 默认值 / 说明的自描述契约
python3 cli.py env --json      # 环境快照：nginx、PHP 版本与端口、Redis、MySQL、模块开关、路径
```

`schema` 由 argparse 结构自动派生，命令变更后不会漂移 —— **以它为准，不要凭记忆写参数**。

## 响应契约

| 项 | 说明 |
|---|---|
| JSON | 加 `--json` 时 stdout **只**有一个文档：`{"ok": bool, "command": "<group>.<action>", "data": {...}, "warnings": [...]}` |
| 退出码 | `0` 成功 · `1` 业务失败（见 `data.error`）· `2` 参数用法错误 |
| 字段名 | 一律英文（稳定契约）；说明性文本按当前语言输出（`--lang en\|zh_CN\|zh_TW\|ja\|ko`） |
| 失败 | 先看 `data.error`；常见带 `available`（可选值）或 `matched`（歧义）字段，据此重试 |

## MCP（AI 工具通道，只读）

```bash
python3 cli.py mcp serve      # stdio + JSON-RPC 2.0，供 Claude / Cursor 等 MCP 客户端接入
```

- 只暴露**只读**工具：`phpvm_env`、`phpvm_sites`、`phpvm_site`、`phpvm_diagnose`、`phpvm_health`、`phpvm_access_logs`、`phpvm_access_report`、`phpvm_config_get`。
- 创建 / 删除 / 启停 / 写配置一律**不在 MCP 暴露**：这些仍须人显式跑 CLI（写操作先 `--dry-run`，删除需 `--yes`）。
- 工具实现是「一条 argv → 同一套 `build_parser()` + 处理器」，输出与 `--json` 完全一致：协议在 `core/mcp.py`（不依赖 `cli_app`），工具表在 `cli_app/cmd_ai.py`。
- stdout 是协议流：工具执行期间的意外 `print` 会被吞掉，任何日志只能写 stderr。

## 安全约束（必须遵守）

- **写操作先 `--dry-run`**：`site create`、`site remove`、`config set`、`php port --set`、`php ext-set`、`hosts add/remove`、`services *-all`、`db write sql`、`db row update/delete` 都支持，只报告将做什么。
- **数据库读写模式（ADR 47）**：连接默认 `readonly`，Driver 层拒绝写入。把连接切为 `readwrite`（`db conn add|update --access readwrite --yes`）是**用户的决策**，AI 代理不得擅自执行，除非用户明确要求；写入须 `--yes`，整表操作须 `--allow-full-table`，行级操作只按主键（无主键表拒绝）；每次写入先落审计（`db_audit/`），不要绕过 `core/db/facade.py` 直调 Driver。
- **删除必须 `--yes`**；Redis `FLUSHALL/FLUSHDB/SHUTDOWN/SLAVEOF/REPLICAOF/DEBUG` 必须 `--force`。
- **写 hosts 必须显式 `--hosts`**（会触发系统授权弹窗，无 TTY 时可能失败）。
- **不要编辑 `ui/` 下代码来做自动化**；也不要在脚本里 import `ui/*`（会拉起 tkinter）。
- 所有写入自动备份 `.bak`；`nginx -t` 失败会自动回滚并置 `rolled_back: true`。
- 不要提交运行期文件：`config.json`、`recover_history.json`、`crash_watchdog.*`、`run_log.log*`、`updates/`、`dist/`、`plugins/`（键鼠统计的 `stats.db` / `daemon.*`）、`ssh_hosts.json*` 与 `ssh_known_hosts*`（SSH 凭据与指纹，本机私有）、`db_connections.json*` 与 `db_audit/`（数据库连接凭据与写操作审计，本机私有，ADR 28）、`php_version_cache.json`（PHP 版本探测缓存）。
- **SSH 凭据纪律**：密码 / 私钥口令只能经 `--password-stdin` / `--passphrase-stdin` 或面板输入，**任何情况下都不要拼进命令行**（会进进程列表与历史）；交互式终端只拼 `ssh -p/-i user@host` 外加客户端保活 `-o ServerAliveInterval/ServerAliveCountMax`（`ssh_manager.SSH_KEEPALIVE_OPTIONS`），Windows 下优先 `wt.exe`（argv 逐项传入），没装才回退 cmd；首次连接必须显式确认指纹（`--trust-host`），不要为了「跑通」改成静默信任。**保存与连通性无关**：`ssh host add/update` 与面板「确定」都只做本地字段校验，密码 / 私钥可暂缺（`data.host.credential_ready=false` 且 `notes` 有提示），不要为了存进去而编造凭据，也不要给保存路径加连通性校验。私钥留空会自动填 `~/.ssh` 里的 `id_ed25519`/`id_ecdsa`/`id_rsa`/`id_dsa`（`ssh_store.default_key_path()`，目录可用 `PHPVM_SSH_KEY_DIR` 覆盖）——这是「表单默认值」，填的是具体路径、用户可见可改，**不要**以此为由打开 ssh-agent 或自动尝试其它密钥。预置命令片段（`ssh_store.builtin_snippets()`）**只许放只读探测命令**：不提权、不带 `sudo`、不改远端状态、输出必须截断；是否已播种看 `settings.ssh_snippets_builtin`（用户删掉的片段不能因重启复活），别手工把该值改回 0 来「补回」内置片段。系统概览（`core/ssh_overview`）同样只跑只读采集脚本（读 `/proc` + `df`），**不装 agent、不开端口、不写远端、不存历史**——想要实时刷新就再点一次「刷新状态」，不要为了「自动刷新」在远端放常驻进程或在本机加轮询连接（与零驻留纪律冲突，见 ADR 24 ⑦）。
- **磁盘配额 P2a 只读**：`core/disk_quota.py` 只调 helper 的 `disk-probe` / `disk-show`，**不 chattr、不 setquota、不改 `/etc/projid`、不碰 fstab**；docroot 必须在 `settings.disk_quota_root` 下，默认 `disk_quota_backend=off`。不支持 project quota 时明确报「需运维改 /etc/fstab 并 remount」，不静默降级、不自动改挂载（ADR 32）。
- **cgroup 硬限制只走极窄 helper**：`core/quota_hard.py` 固定用 `sudo -n <helper>`（**非交互、绝不 `-S`/`--stdin`、绝不等待密码**）；helper 是独立的 `tools/phpvm_quota_helper.py`，unit 名白名单、只调 `systemctl set-property|reset-property|show`。站点 unit **必须**显式写在 `settings.quota_units`，phpvm 不创建 unit、不改 sudoers、不以 root 跑整个程序；默认 `settings.quota_backend=soft`。硬限制失败只报告，不回滚已写好的 nginx 软限制（ADR 31）。
- **新增设置项必须在 `core/config.py::DEFAULT_SETTINGS` 登记**：`Config._load()` 只加载默认表里已有的键 —— 漏登记会出现「写进 config.json 了，下一条命令却读回来是默认值」，且测试用 `FakeConfig` 内存字典时不会暴露（真机踩过，见 `site_quotas` 与 `tests/test_site_quotas.py`）。站点配额见 `core/site_quotas.py` / `site_service.apply_quota()`：只做 nginx 软限制（`limit_rate` / `limit_req` / `limit_conn` / `PHP_VALUE`），**不要**当成 cgroup / 磁盘硬配额，任何写操作先备份 → `nginx -t` → 失败回滚（ADR 29）。
- **插件命令来源**：`.phpvm.json` 是团队可共享的项目文件，**绝不能把它的字段当命令执行**（克隆仓库即 RCE）；项目启动器的命令只来自内置白名单或用户手动添加的设置项，且仅点击 / 显式 CLI 调用才打开一次浏览器 / 终端，不自动执行（ADR 16）。「在浏览器打开」的 URL 同样只从 nginx vhost 的 `server_name` 生成，不采信 `.phpvm.json` 的 `domains`。新增 CLI 参数时避开 `command` 这个 dest，否则会覆盖 `Result.command` 的 `<group>.<action>` 契约。

## 一致性约束（改动时必须收口）

下面是改完最容易漏、且单测不易捕获的坑，改动触及时必须自查：

- **取「PHP 是否在跑」必须刷新状态**：`core/php_manager.py` 的 `scan_versions()` 只探测版本二进制，**不刷新 `running`**，直接读会得到陈旧值。统一走 `resolve(refresh_status=True, fast=True)`（定时刷新的默认姿势；操作后精确校验用 `fast=False`）。任何「挑一个 PHP 来用」的逻辑（托管站点建站、TLS 自动续期、端口同步等）都必须先按 `running` 过滤，再回退到版本列表——否则站点会落到未启动的 PHP 上，表现为 `502`。
- **新增 UI 面板必须登记**：`ui/main_window.py` 的 `_refresh_panels()` 里有个面板元组，新面板不进这个列表，就不参与定时刷新和「操作完成后立即刷新」，会出现「命令成功但界面没变」（典型：新建站点 / 安装 Adminer 后站点映射页不更新）。
- **插件不写用户仓库**：Git 工作区只跑 `git status` / `git log`，命令必须带 `--no-optional-locks` 且不 fetch / pull / commit；新增 git 调用先回答「会不会写仓库、会不会联网、会不会等凭据输入」，别把 `fetch` 塞进刷新路径（ADR 22）。
- **插件面板与后台进程按框架接线**：插件 key 由 `core/modules.py` 自动并入 `MODULES`（设置页、启动快照、CLI `plugin enable/disable` 无需另写枚举）；面板须实现 `auto_refresh()` / `refresh_theme()`，并确认 `ui/main_window.py` 的 `_plugin_panels` 已进 `_refresh_panels()`；后台进程状态文件名以 `core/plugins/keymouse/daemon.py` 顶部常量为准（`daemon.lock` / `daemon.heartbeat` / `daemon.stop` / `paused`），不要按字面猜 `daemon.pid` 或 `stop`；`WH_KEYBOARD_LL` 钩子线程必须用 `MsgWaitForMultipleObjects` 等消息、不得 `time.sleep` 轮询（实测每次按键约 30ms 延迟，见 ADR 15 与 `tests/test_keymouse_collector.py::PumpTest`）；macOS 端 tap 与 `CFRunLoop` 必须同线程，且授权看 `CGPreflightListenEventAccess`（「输入监控」），不是「辅助功能」—— 未授权时 tap 仍建得出来但收不到任何事件（见 ADR 18）。

## 常用流程

```bash
# 建站（推荐：先预览再落盘）
python3 cli.py site create --domain app.test --root ~/wnrp/www/app \
    --template laravel --php php82 --dry-run   # 目录不可写时仍成功，warnings 说明当前用户与路径
python3 cli.py site create --domain app.test --root ~/wnrp/www/app \
    --template laravel --php php82 --hosts          # 写 vhost → 补 include → nginx -t → hosts → 重载

# 切 PHP / 同步端口
python3 cli.py site php app.test --php php83
python3 cli.py site sync-port --old 9082 --new 9083 --reload

# 升级前看 PHP 更新了什么（只读联网 php.net 官方 ChangeLog，不写任何文件；--from 为已装版本）
python3 cli.py php changelog --series 8.4 --from 8.4.1 --json

# 只读查库（不会写 settings.sqlite_last_db）
python3 cli.py sqlite query /path/database.sqlite "select * from users limit 5" --json

# 数据库连接 / 只读浏览（凭据独立 db_connections.json；密码只从 stdin）
python3 cli.py db conn list --json
python3 cli.py db conn add --name local --engine mysql --user root --dry-run --json
printf 'secret\n' | python3 cli.py db conn add --name local --engine mysql --user root --password-stdin --json
python3 cli.py db conn add --name app --engine sqlite --path ~/www/app/database.sqlite --json
python3 cli.py db tables --conn local --database app --json
python3 cli.py db query --conn local --table users --filter 'status=eq:active' --limit 50 --json
python3 cli.py db audit list --limit 20 --json
# 读写模式（ADR 47）：连接默认 readonly；切换读写与写入都要 --yes；写入先 --dry-run；无 WHERE 的 UPDATE/DELETE 需 --allow-full-table
python3 cli.py db conn update app --access readwrite --dry-run --json
python3 cli.py db write sql --conn app --database app --sql "UPDATE users SET status='x' WHERE id=1" --dry-run --json
python3 cli.py db row update --conn app --database app --table users --pk id=1 --set status=x --dry-run --json
python3 cli.py db row delete --conn app --database app --table users --pk id=1 --dry-run --json

# hosts 写入前会自动备份为 <hosts>.phpvm.bak，可整文件还原
python3 cli.py hosts restore --dry-run
python3 cli.py hosts restore --yes

# 外观主题（light / dark / system；GUI 切换立即生效，也允许脚本代改）
python3 cli.py config get settings.theme
python3 cli.py config set settings.theme dark

# 语言包（内置 5 种语言；es / pt_BR / de / fr 为可下载语言包；写操作先 --dry-run，卸载需 --yes）
python3 cli.py langpack list --json
python3 cli.py langpack list --remote --json
python3 cli.py langpack install es --dry-run
python3 cli.py langpack install es
python3 cli.py langpack update --dry-run
python3 cli.py langpack remove es --yes --dry-run

# 服务编排（--php 决定启动哪些 PHP：newest|used|active|custom|all|<版本名列表>，默认 all）
python3 cli.py services start-all        # PHP → Redis → MySQL → Nginx
python3 cli.py services start-all --php newest   # 只启动版本号最新的 PHP（开机自启的默认策略）
python3 cli.py services start-all --php custom --dry-run   # 按 PHP 页勾选的开机自启名单（先预览）
python3 cli.py config set settings.autostart_php_versions '["php82","php85"]'  # 直接改勾选名单
# 插件与键鼠统计（写操作先 --dry-run，清空需 --yes）
python3 cli.py plugin list --json
python3 cli.py plugin status keymouse --json
python3 cli.py plugin disable keymouse --dry-run
python3 cli.py keymouse status --json
python3 cli.py keymouse summary --range week --top 10 --json
python3 cli.py keymouse export --range month --out report.csv --dry-run
python3 cli.py keymouse pause --dry-run
python3 cli.py keymouse clear --yes --dry-run
python3 cli.py keymouse daemon start --json
python3 cli.py keymouse daemon status --json

# 项目启动器（写操作先 --dry-run，删除需 --yes）
python3 cli.py launcher list --json
python3 cli.py launcher browse --project demo --dry-run --json   # 站点 URL 只来自 vhost
python3 cli.py launcher commands --project demo --json
python3 cli.py insights report --file access.log --errors --json   # 只读 nginx access.log
python3 cli.py health sites --json                                  # 只列 vhost 域名，不发起请求
python3 cli.py health probe --domain gmlbm --json                   # 只读 GET /，不跟随重定向
python3 cli.py repos list --json                                    # 只读 git status / log，不 fetch
python3 cli.py front report --json                                  # 只读 Vite / 构建产物，不启动 npm
python3 cli.py pwa report --json                                    # 只探测 vhost 域名上已有的 manifest / SW
python3 cli.py workers list --json                                  # 只读 queue / schedule 进程，不启停
python3 cli.py spa report --json                                    # 只读 SPA 与 /api 反代，不改 vhost
python3 cli.py repos show phpvm --files 10 --json                   # 单仓库详情与变更文件
python3 cli.py launcher add --label "Dev server" --command "php -S 127.0.0.1:8000" --dry-run --json
python3 cli.py launcher open --project demo --id php-v --dry-run --json
python3 cli.py launcher remove --id custom-xxxxxxxx --yes --dry-run --json

# SSH 主机与命令片段（密码 / 口令只从 stdin 读；首次连接需显式信任指纹）
python3 cli.py ssh host list --json
python3 cli.py ssh host add --name demo --host 10.0.0.8 --user deploy --auth key \
    --key-path ~/.ssh/id_ed25519 --tags prod --dry-run --json
python3 cli.py ssh host test demo --json                    # 未信任时因指纹校验失败
python3 cli.py ssh host test demo --trust-host --json       # 确认指纹无误后才信任
python3 cli.py ssh host connect demo --dry-run --json       # 只看将执行的 ssh 命令行
python3 cli.py ssh snippet add --name "磁盘" --command-text "df -h" --host demo --dry-run --json
python3 cli.py ssh snippet list --host demo --json
python3 cli.py ssh snippet run snip-xxxx --host demo --dry-run --json
python3 cli.py ssh snippet run snip-xxxx --host demo --yes --json   # 远端执行必须有副作用确认

# SSH 远端文件（SFTP；读优先；写操作先 --dry-run，删除/覆盖需 --yes）
python3 cli.py ssh file ls --host demo /var/www --json
python3 cli.py ssh file stat --host demo /etc/nginx/nginx.conf --json
python3 cli.py ssh file cat --host demo /etc/hosts --max-bytes 65536 --json
python3 cli.py ssh file get --host demo /etc/hosts ./hosts.copy --dry-run --json
python3 cli.py ssh file put --host demo ./local.conf /tmp/local.conf --dry-run --json
python3 cli.py ssh file mkdir --host demo /tmp/phpvm-demo --dry-run --json
python3 cli.py ssh file rm --host demo /tmp/phpvm-demo --yes --dry-run --json

# 站点资源配额（软限制，写操作先 --dry-run；无需 root / agent）
python3 cli.py site quota-set app.test --rate-limit 1m --req-limit 10r/s --conn-limit 50 --dry-run
python3 cli.py site quota-set app.test --rate-limit 1m --php-memory-limit 128M
python3 cli.py site quota-get app.test --json
python3 cli.py site quota-list --json
python3 cli.py site quota-clear app.test --dry-run

# cgroup 硬限制（可选，默认关闭；需运维装好 tools/phpvm_quota_helper.py 与 sudoers）
python3 cli.py site quota-hard-status --json
# python3 cli.py config set settings.quota_backend hard
# python3 cli.py config set settings.quota_units '{"app.test":"app-php82.service"}'
# python3 cli.py site quota-set app.test --cpu-quota 50% --memory-max 512M --dry-run

# Linux 服务器：systemd 后端（只读诊断；不打包 unit、不 sudo）
python3 cli.py services systemd-status --json
python3 cli.py config set settings.service_backend native   # 开发机强制进程直管
python3 cli.py config set settings.service_units '{"mysql":"mariadb.service"}'
# 发行版站点布局（ADR 43）：auto → Debian sites-enabled / RHEL conf.d
python3 cli.py config set settings.nginx_site_layout auto
python3 cli.py env --json   # 看 nginx.layout / php[].backend|socket
# 每站点 FPM pool（ADR 44；默认 off，写 pool.d，不创建 unit）
python3 cli.py config set settings.fpm_pool_backend file
python3 cli.py site pool-set app.test --php php82 --dry-run
python3 cli.py site pool-set app.test --php php82
python3 cli.py certs renew app.test --dry-run
python3 cli.py certs renew app.test --yes

# 入侵检测（扫描与日志检查只读；隔离 / 删除 / 封禁先 --dry-run，执行需 --yes）
python3 cli.py guard scan --json
python3 cli.py guard logs --file access.log --json
python3 cli.py guard blocks --json
python3 cli.py guard quarantine --path <扫描结果路径> --sha256 <哈希> --dry-run --json
python3 cli.py guard block --ip <检测结果中的地址> --dry-run --json

# 弱网模拟（站点模式默认；系统模式先 --dry-run，真正启用需 --yes，会改整机网络）
python3 cli.py netsim presets --json
python3 cli.py netsim start --mode sites --preset cable-fault --dry-run --json
python3 cli.py netsim start --mode system --preset cable-fault --dry-run --json
python3 cli.py netsim status --json
python3 cli.py netsim stop --json
python3 cli.py netsim restore --json

python3 cli.py nginx test                # 任何改配置后都建议先跑
```

## 项目结构速记

- `cli.py` + `cli_app/` 命令行薄入口与领域命令包（`common` / `cmd_{core,php,web,data,ssh,plugins}`），每个领域内处理器与 argparse 参数注册就近共置，绝不 import `ui/*`
- `docs/` 开发者文档体系（`docs/README.md` 导航、`ARCHITECTURE.md` 架构与横切铁律、`MODULES.md` 能力→落点对照、`FLOWS.md` 关键流程、`GOVERNANCE.md` 架构治理台账）——改代码后按 `docs/README.md` 的维护规则同步文档
- `core/` 服务层（nginx / php / redis / mysql / vhost / hosts / sqlite / updater / modules …），CLI 与 GUI 共用
  - 多语言资源：`core/i18n.py`（内置 5 种 + 已安装语言包发现/加载）、`core/langpack_store.py`（已安装包存储，单独拆出避免循环依赖）、`core/langpacks.py`（目录/下载/SHA-256 校验/安装更新卸载）；内置词条在 `i18n/<lang>/`，可下载语言包源文件在 `langpacks/`（运行期安装到 `<数据目录>/langpacks/installed/`）
  - 建站流程只有一个实现：`core/site_service.py`（证书 → 写 vhost → 补 include → `nginx -t` → hosts → 重载 + 回滚），CLI 与 GUI 向导都调它
  - 文件安全落盘统一走 `core/file_backup.py`（写配置前必 `.bak`，私有文件权限 `set_secret_permissions`，原子 JSON 写 `atomic_write_json`）
  - SSH 管理：`core/ssh_store.py`（主机凭据 + 片段持久化，不碰 paramiko）与 `core/ssh_manager.py`（paramiko 传输，函数内导入），面板 `ui/ssh_panel.py`；凭据在 `ssh_hosts.json`（0600），片段在 `settings.ssh_snippets`
  - 数据库连接 / 只读浏览：`core/db/`（`store` / `audit` / `mysql_cli` / `sqlite_file` / `facade`），面板 `ui/db_panel.py`（模块 key=`db`，须进 `_refresh_panels()`），CLI `db` 分组；凭据在 `db_connections.json`（0600），审计在 `db_audit/`；读写模式按连接开启（`access_mode`，默认 `readonly`，ADR 47）：语句分类在 `sql_guard.py`，行级构造在 `writes.py`，写入唯一入口 `facade._run_write`（先 `audit.append(pending)` 再执行，ADR 28）；面板行编辑 / 写确认在 `db_panel.py`，读写徽标在 `db_editor.py`
  - `core/plugins/` 插件注册表与内置插件（声明式 `MANIFEST`，只声明面板路径、不 import `ui/*`）；运行期数据在 `<数据目录>/plugins/keymouse/`，不入库。TALL / SPA 只读检查见 `front_dev` / `pwa_ready` / `laravel_workers` / `spa_pair`（ADR 55）：不启动 Vite / 队列，不改 vhost，探测地址只来自 `server_name`
- `ui/plugins/` 插件面板（由主窗口延迟导入）：新增面板必须实现 `auto_refresh()` / `refresh_theme()`，`core` 不得反向依赖它
- `tests/` 单元测试（标准库 unittest）：`python -m unittest discover -s tests -t .`；其中 `tests/test_architecture.py` 守护分层/无环 DAG/`DEFAULT_SETTINGS`/基础设施单一权威源/UI 与 CLI 契约，`tests/test_docs.py` 守护文档（链接 / 引用的代码路径 / `docs/CLI.md` 与代码一致性 / Markdown 表格列数），`tests/test_main_window_smoke.py` 真建一次主窗口（守 GUI 启动崩溃，无显示环境自动跳过）；`tests/test_regression_guard.py` 字节码级检查所有模块引用的全局名都可解析（守漏导入，如 `IS_WIN`），并含变异自检；`tests/test_plugin_smoke.py` 校验每个插件的 MANIFEST / 面板 / 后台入口可解析；Tk 测试统一用 `tests/tk_support.py`（`has_display` / `new_root` / `destroy_root` / `gc_paused`），新增 Tk 测试不要再手写 root 生命周期
- `docs/` 的 `CLI.md` 由 `_docs_cli.py` 从 `cli.py` 的 argparse 结构生成（**勿手改**）：改完命令跑 `python3 _docs_cli.py`，或用 `python3 _docs_cli.py --check` 单独校验
- `ui/` 界面层（tkinter），**不可在 CLI / 脚本中 import**
- `config.json` 端口映射与设置（运行期生成，不入库）；端口与 vhost 的 `fastcgi_pass` 必须一致，用 `site sync-port` 一键同步
- `README.md` 有完整功能与端口映射表
