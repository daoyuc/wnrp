<!-- 由 _docs_cli.py 自动生成，请勿手改；改命令后运行 python3 _docs_cli.py -->

# CLI 参考（自动生成）

> 本文由 `python3 _docs_cli.py` 从 `cli.py` 的 argparse 结构生成，**请勿手改**。
> 一致性校验：`python3 _docs_cli.py --check`（`tests/test_docs.py` 亦会校验）。
> 机器可读契约（AI 优先读这个）：`python3 cli.py schema --json`。

## 通用约定

| 项 | 说明 |
|---|---|
| json | 加 `--json`：stdout **只**输出一个 `{"ok","command","data","warnings"}` 文档；字段名与枚举值一律英文（稳定契约），说明性文本按 `--lang` 输出 |
| exit_codes | `0` 成功 / `1` 业务失败（`ok=false`，含 `data.error`）/ `2` 参数用法错误 / `130` 被中断 |
| non_interactive | 永不弹窗、不等待输入；写 hosts 会在无权限时触发系统授权框（需显式 `--hosts`） |
| safety | 写操作支持 `--dry-run`（只报告将做什么）；删除类需 `--yes`；Redis 高危命令（FLUSHALL 等）需 `--force`；改动前自动备份 `.bak` |
| recommended_flow | `schema --json` → `env --json` → `site create … --dry-run` → `site create …` |

以下全局参数对**所有动作**可用（各动作表格里不再重复）：

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--json` |  |  | 以 JSON 输出（stdout 只有一个 JSON 文档，供程序解析） |
| `--lang` |  |  | 输出语言（内置 en / zh_CN / zh_TW / ja / ko 或已安装语言包），默认取配置 |
| `--quiet -q` |  |  | 安静模式（仅输出错误） |
| `--debug` |  |  | 出错时打印完整堆栈 |
| `--version` |  |  | 输出版本信息后退出 |

## 命令总览

| 分组 | 说明 | 动作 |
|---|---|---|
| `adminer` | Adminer 数据库 GUI（单文件托管） | `install` · `open` · `status` |
| `backup` | 环境备份与迁移（仅配置，不含数据库数据） | `export` · `restore` |
| `certs` | 站点证书：到期查询（只读）与托管证书续签 | `list` · `renew` |
| `config` | 配置读写（config.json） | `get` · `list` · `set` |
| `db` | 数据库连接与浏览（MySQL / SQLite；默认只读，读写模式下可写入，见 ADR 47） | `audit`（`list`） · `columns` · `conn`（`add` · `list` · `remove` · `suggest` · `test` · `update`） · `databases` · `query` · `row`（`delete` · `update`） · `tables` · `write`（`sql`） |
| `diag` | 一键体检 / 502 诊断（只读） | `all` · `site` |
| `env` | 输出全部服务快照（nginx / PHP / Redis / MySQL） | — |
| `errors` | PHP 错误日志（只读尾部） | `report` |
| `front` | 前端开发态（只读 Vite / 构建产物） | `report` |
| `guard` | 网站入侵检测与防范 | `block` · `blocks` · `logs` · `purge` · `quarantine` · `restore` · `scan` · `unblock` |
| `health` | 站点巡检（只读 HTTP(S) 探测 vhost 域名） | `probe` · `sites` |
| `hosts` | hosts 映射管理 | `add` · `remove` · `restore` · `status` |
| `insights` | 访问日志聚合（只读解析 nginx access.log） | `files` · `report` |
| `keymouse` | 键鼠统计插件 | `clear` · `daemon`（`start` · `status` · `stop`） · `export` · `pause` · `resume` · `status` · `summary` |
| `langpack` | 语言包管理（下载 / 更新 / 卸载） | `install` · `list` · `remove` · `update` |
| `launcher` | 项目启动器（列出项目 / 打开站点 / 一键终端） | `add` · `browse` · `commands` · `editor` · `list` · `open` · `remove` · `set-editor` · `set-www` |
| `logs` | 站点与应用日志聚合（只读） | `sources` · `tail` |
| `mail` | 邮件捕获（.eml 落盘：Unix 走 sendmail_path，Windows 走 SMTP sink） | `clear` · `disable` · `enable` · `list` · `show` · `status` |
| `mcp` | MCP 服务（stdio；把只读 CLI 能力暴露给 AI 客户端） | `serve` |
| `module` | 功能模块开关 | `disable` · `enable` · `list` |
| `monitor` | 轻量资源监控（CPU / 内存，仅 Gearbox 管理进程） | `snapshot` |
| `mysql` | MySQL 管理 | `list` · `log` · `restart` · `start` · `status` · `stop` |
| `netsim` | 弱网模拟（站点模式或需确认的系统模式） | `presets` · `restore` · `start` · `status` · `stop` |
| `nginx` | Nginx 管理 | `logs` · `reload` · `start` · `status` · `stop` · `test` |
| `overview` | 首页总览仪表盘（只读快照） | `summary` |
| `php` | PHP 版本管理 | `changelog` · `check` · `ext-list` · `ext-set` · `ini` · `list` · `port` · `restart` · `start` · `status` · `stop` · `xdebug-disable` · `xdebug-enable` · `xdebug-status` |
| `plugin` | 内置插件管理 | `disable` · `enable` · `list` · `status` |
| `ports` | 端口占用（只读 netstat / lsof） | `list` |
| `project` | 项目级配置（.phpvm.json） | `apply` · `show` |
| `pwa` | PWA 就绪（只读 manifest 与 Service Worker） | `report` |
| `redis` | Redis 管理 | `cmd` · `list` · `ping` · `restart` · `start` · `status` · `stop` |
| `repos` | Git 工作区（只读 status / log） | `list` · `show` |
| `rss` | 讯脉：RSS / Atom 订阅与离线阅读 | `ack` · `add` · `archive-export` · `archive-import` · `articles` · `bookmark` · `bookmarks` · `brief` · `changes` · `conditions` · `discover` · `events` · `export` · `feedback` · `feeds` · `filter-add` · `filter-remove` · `filters` · `import` · `mark` · `projects` · `refresh` · `related` · `remove` · `review` · `revisions` · `show` · `today` · `topic-add` · `topic-create` · `topic-delete` · `topic-events` · `topic-export` · `topic-import` · `topic-remove` · `topics` · `unbookmark` · `unwatch` · `update` · `watch` · `watch-natural` · `watches` |
| `schema` | 输出全部命令的自描述契约（供 AI 读取） | — |
| `services` | 整套服务编排 | `start-all` · `stop-all` · `systemd-status` |
| `site` | 站点（vhost）管理 | `create` · `disable` · `enable` · `list` · `php` · `pool-clear` · `pool-get` · `pool-set` · `pool-status` · `quota-clear` · `quota-disk-probe` · `quota-disk-status` · `quota-get` · `quota-hard-status` · `quota-list` · `quota-set` · `remove` · `render` · `secure` · `show` · `sync-port` · `unsecure` |
| `spa` | SPA 接口配对（只读 vhost 与站点目录） | `report` |
| `sqlite` | SQLite 只读查询 | `columns` · `query` · `tables` |
| `ssh` | SSH 主机、命令片段与远端文件 | `file`（`cat` · `get` · `ls` · `mkdir` · `put` · `rm` · `stat`） · `host`（`add` · `connect` · `list` · `overview` · `remove` · `test` · `update`） · `snippet`（`add` · `list` · `remove` · `run` · `update`） |
| `tune` | 开发环境配置推荐（PHP / Nginx） | `apply` · `suggest` |
| `update` | 软件更新 | `check` · `download` |
| `version` | 输出版本与环境路径信息 | — |
| `workers` | Laravel 队列（只读进程列表） | `list` |

## 分组与动作

## `adminer` — Adminer 数据库 GUI（单文件托管）

### `adminer install` — 下载 Adminer 并托管为站点（默认 adminer.test）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` |  | adminer.test | 站点域名（默认 adminer.test） |
| `--php` |  |  | 用于托管站点的 PHP 版本名（默认最新 / 在跑的） |
| `--hosts` |  |  | 同时写入 hosts（可能需要系统授权） |
| `--dry-run` |  |  | 只报告将做什么 |

### `adminer open` — 在浏览器打开 Adminer

（无参数）

### `adminer status` — 查看 Adminer 安装 / 托管状态

（无参数）

## `backup` — 环境备份与迁移（仅配置，不含数据库数据）

### `backup export` — 导出环境配置（config.json / vhost / nginx.conf / php.ini）为 zip

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<zip>` | 是 |  | 导出目标 zip 路径 |

### `backup restore` — 从 zip 恢复环境配置（改前备份，nginx -t 失败整体回滚）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<zip>` | 是 |  | 备份 zip 路径 |
| `--dry-run` |  |  | 只报告将恢复哪些文件 |
| `--yes` |  |  | 确认恢复（覆盖当前配置） |

## `certs` — 站点证书：到期查询（只读）与托管证书续签

### `certs list` — 按剩余天数列出各站点 SSL 证书（只读，不续期）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--within` |  |  | 只看剩余天数不超过 N 天的证书（含已过期） |
| `--only` |  |  | 按站点名 / 证书路径子串过滤 |

### `certs renew` — 续签 Gearbox 托管目录内的本地证书（mkcert/openssl，需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<domain>` | 是 |  | 证书对应的域名 |
| `--yes` |  |  | 确认覆盖现有证书 |
| `--dry-run` |  |  | 只报告将续签哪份证书 |

## `config` — 配置读写（config.json）

### `config get` — 读取配置键（ports.<name> / settings.<key>）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<key>` | 是 |  | 配置键，如 ports.php82 / settings.lang；ports / settings 取整体 |

### `config list` — 列出全部端口映射与设置

（无参数）

### `config set` — 写入配置键

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<key>` | 是 |  | 配置键，如 ports.php82 / settings.check_update_on_start |
| `<value>` | 是 |  | 新值（true/false/null/整数/JSON 数组/字符串） |
| `--dry-run` |  |  | 只报告将做什么 |

## `db` — 数据库连接与浏览（MySQL / SQLite；默认只读，读写模式下可写入，见 ADR 47）

### `db audit` — 写操作审计（只读浏览）

（无参数）

**子动作**（用法：`python3 cli.py db audit <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `list` | 列出最近审计记录 | `--limit`、`--kind`、`--conn` |

### `db columns` — 查看表结构

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--conn` | 是 |  | 连接名或 id |
| `--table` | 是 |  | 表名 |
| `--database` |  |  | 数据库名（mysql） |
| `--password-stdin` |  |  | 临时覆盖密码（从 stdin 读） |

### `db conn` — 连接配置 / 测试

（无参数）

**子动作**（用法：`python3 cli.py db conn <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `add` | 新增连接（密码从 stdin 读，不进命令行历史） | `--name`、`--engine`、`--host`、`--port`、`--user`、`--database`、`--socket`、`--path`、`--mysql-cli`、`--password-stdin`、`--ssh`、`--ssh-host`、`--ssh-port`、`--ssh-user`、`--ssh-auth`、`--ssh-key-path`、`--ssh-password-stdin`、`--ssh-passphrase-stdin`、`--access`、`--yes`、`--dry-run` |
| `list` | 列出已保存连接 | — |
| `remove` | 删除连接（需 --yes） | `<target>`、`--yes`、`--dry-run` |
| `suggest` | 根据本机 MySQL 实例给出可添加的连接草稿 | — |
| `test` | 测试连接 | `<target>`、`--password-stdin`、`--trust-ssh-host` |
| `update` | 更新连接字段 | `<target>`、`--name`、`--engine`、`--host`、`--port`、`--user`、`--database`、`--socket`、`--path`、`--mysql-cli`、`--password-stdin`、`--ssh`、`--no-ssh`、`--ssh-host`、`--ssh-port`、`--ssh-user`、`--ssh-auth`、`--ssh-key-path`、`--ssh-password-stdin`、`--ssh-passphrase-stdin`、`--access`、`--yes`、`--dry-run` |

### `db databases` — 列出数据库（mysql；sqlite 固定为 main）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--conn` | 是 |  | 连接名或 id |
| `--include-system` |  |  | 包含 mysql / information_schema 等系统库 |
| `--password-stdin` |  |  | 临时覆盖密码（从 stdin 读） |

### `db query` — 只读查询（--table 筛选分页，或 --sql 自由只读语句）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--conn` | 是 |  | 连接名或 id |
| `--table` |  |  | 表名（结构化查询） |
| `--database` |  |  | 数据库名（mysql） |
| `--filter` |  |  | 列筛选，逗号分隔：col=eq:val,col2=like:%x%,col3=isnull |
| `--order` |  |  | 排序：col 或 col desc |
| `--sql` |  |  | 自由只读 SQL（仅 SELECT/SHOW/DESCRIBE/EXPLAIN/WITH） |
| `--limit` |  | 200 | 返回行数上限（默认 200） |
| `--offset` |  |  | 跳过前 N 行 |
| `--password-stdin` |  |  | 临时覆盖密码（从 stdin 读） |

### `db row` — 行级编辑：按主键定位一行（连接须为读写模式）

（无参数）

**子动作**（用法：`python3 cli.py db row <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `delete` | 按主键删除一行（多行请用 db write sql 写 WHERE） | `--conn`、`--table`、`--database`、`--pk`、`--password-stdin`、`--trust-ssh-host`、`--dry-run`、`--yes` |
| `update` | 按主键更新一行（只写 --set / --set-null 指定的列） | `--conn`、`--table`、`--database`、`--pk`、`--set`、`--set-null`、`--password-stdin`、`--trust-ssh-host`、`--dry-run`、`--yes` |

### `db tables` — 列出表 / 视图

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--conn` | 是 |  | 连接名或 id |
| `--database` |  |  | 数据库名（mysql 必填，除非连接已带） |
| `--password-stdin` |  |  | 临时覆盖密码（从 stdin 读） |

### `db write` — 读写模式：执行单条 INSERT / UPDATE / DELETE（连接须为读写模式）

（无参数）

**子动作**（用法：`python3 cli.py db write <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `sql` | 执行单条写语句（每次只能一条；无 WHERE 的 UPDATE/DELETE 需 --allow-full-table） | `--conn`、`--sql`、`--database`、`--allow-full-table`、`--password-stdin`、`--trust-ssh-host`、`--dry-run`、`--yes` |

## `diag` — 一键体检 / 502 诊断（只读）

### `diag all` — 对全部站点做只读体检

（无参数）

### `diag site` — 诊断单个站点的 502 原因

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |

## `env` — 输出全部服务快照（nginx / PHP / Redis / MySQL）

## `errors` — PHP 错误日志（只读尾部）

### `errors report` — 聚合各 PHP 版本与站点日志里的错误

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--level` |  |  | 只看某一级别 |
| `--only` |  |  | 按日志路径子串过滤 |
| `--top` |  | 10 | 最多列出多少条聚合项 |
| `--limit` |  | 200 | 最近错误保留条数（默认 200） |

## `front` — 前端开发态（只读 Vite / 构建产物）

### `front report` — 检查站点当前走 Vite 热更新还是已构建产物

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` |  |  | 按域名或项目路径子串过滤 |

## `guard` — 网站入侵检测与防范

### `guard block` — 封禁日志检测中出现的来源地址

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--ip` | 是 |  | 要封禁的来源地址 |
| `--yes` |  |  | 确认封禁 |
| `--dry-run` |  |  | 只报告将做什么 |

### `guard blocks` — 列出当前封禁地址和隔离记录

（无参数）

### `guard logs` — 检查访问日志中的攻击特征

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--file` |  | access.log | nginx 日志目录中的日志文件名 |

### `guard purge` — 彻底删除已隔离的文件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--id` | 是 |  | 隔离记录编号 |
| `--yes` |  |  | 确认删除 |
| `--dry-run` |  |  | 只报告将做什么 |

### `guard quarantine` — 把扫描命中的文件移入隔离区

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--path` | 是 |  | 扫描结果中的文件路径 |
| `--sha256` | 是 |  | 扫描结果中的内容哈希 |
| `--yes` |  |  | 确认隔离 |
| `--dry-run` |  |  | 只报告将做什么 |

### `guard restore` — 把隔离文件放回原路径

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--id` | 是 |  | 隔离记录编号 |
| `--yes` |  |  | 确认恢复 |
| `--dry-run` |  |  | 只报告将做什么 |

### `guard scan` — 扫描站点目录中的可疑脚本

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--site` |  |  | 按域名或配置文件名过滤站点 |

### `guard unblock` — 解除地址封禁

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--ip` | 是 |  | 要解除封禁的地址 |
| `--yes` |  |  | 确认解除 |
| `--dry-run` |  |  | 只报告将做什么 |

## `health` — 站点巡检（只读 HTTP(S) 探测 vhost 域名）

### `health probe` — 探测站点可用性（状态码 / 耗时 / 证书剩余天数）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` |  |  | 按域名子串过滤 |
| `--scheme` |  | http | 探测协议（默认 http） |
| `--timeout` |  | 2.0 | 单站点超时秒数（默认 2） |
| `--limit` |  |  | 最多探测多少个站点（默认全部） |

### `health sites` — 列出可巡检的站点域名（不发起请求）

（无参数）

## `hosts` — hosts 映射管理

### `hosts add` — 写入映射（只动 Gearbox 托管块）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<domains>` | 是 |  | 域名列表 |
| `--ip` |  | 127.0.0.1 | 目标 IP（默认 127.0.0.1） |
| `--dry-run` |  |  | 只报告将做什么 |

### `hosts remove` — 移除托管块内的映射

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<domains>` | 是 |  | 域名列表 |
| `--dry-run` |  |  | 只报告将做什么 |

### `hosts restore` — 用写入前的备份还原 hosts（整文件覆盖）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |
| `--yes` |  |  | 确认覆盖当前 hosts |

### `hosts status` — 查询域名映射

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<domains>` | 是 |  | 域名列表 |

## `insights` — 访问日志聚合（只读解析 nginx access.log）

### `insights files` — 列出可分析的 nginx access 日志

（无参数）

### `insights report` — 聚合统计 access.log（状态码 / 热门路径 / 错误请求）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--file` |  |  | 日志文件名（默认 access.log） |
| `--lines` |  | 20000 | 统计尾部行数（默认 20000） |
| `--top` |  | 10 | Top N（默认 10） |
| `--errors` |  |  | 只输出错误请求（4xx / 5xx） |

## `keymouse` — 键鼠统计插件

### `keymouse clear` — 清空全部统计记录（需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--yes` |  |  | 确认删除（必填） |
| `--dry-run` |  |  | 只报告将做什么 |

### `keymouse daemon` — 后台记录进程

（无参数）

**子动作**（用法：`python3 cli.py keymouse daemon <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `start` | 启动后台记录 | `--dry-run` |
| `status` | 查看后台状态 | `--dry-run` |
| `stop` | 停止后台记录 | `--dry-run` |

### `keymouse export` — 导出 CSV 报告

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--range` |  | today | 时间范围（默认 today） |
| `--out` | 是 |  | 导出的 CSV 路径 |
| `--top` |  | 10 | 键位排名条数（默认 10） |
| `--dry-run` |  |  | 只报告将做什么 |

### `keymouse pause` — 暂停键盘采集

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |

### `keymouse resume` — 恢复键盘采集

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |

### `keymouse status` — 采集状态与统计库概况

（无参数）

### `keymouse summary` — 按范围汇总（今日 / 本周 / 本月 / 本年 / 全部）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--range` |  | today | 时间范围（默认 today） |
| `--top` |  | 10 | 键位排名条数（默认 10） |

## `langpack` — 语言包管理（下载 / 更新 / 卸载）

### `langpack install` — 下载并安装语言包（SHA-256 校验后写入数据目录）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<code>` | 是 |  | 语言代码，如 es / pt_BR / de / fr |
| `--dry-run` |  |  | 只报告将安装哪一版，不下载 |

### `langpack list` — 列出内置语言、已安装语言包（加 --remote 联网查看可下载目录）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--remote` |  |  | 联网读取语言包目录，显示可下载 / 可更新项 |

### `langpack remove` — 卸载已安装语言包（需 --yes；内置语言不可卸载）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<code>` | 是 |  | 语言代码 |
| `--dry-run` |  |  | 只报告将卸载哪个语言包 |
| `--yes` |  |  | 确认卸载 |

### `langpack update` — 更新已安装语言包（省略 code 更新全部）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<code>` | 是 |  | 只更新某个已安装语言包 |
| `--dry-run` |  |  | 只报告将更新哪些语言包 |

## `launcher` — 项目启动器（列出项目 / 打开站点 / 一键终端）

### `launcher add` — 添加自定义命令（不会自动执行）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--label` | 是 |  | 显示名称 |
| `--command` | 是 |  | 命令文本 |
| `--project` |  |  | 仅对某项目可见（项目名或路径） |
| `--dry-run` |  |  | 只报告将做什么 |

### `launcher browse` — 在浏览器打开项目站点（URL 只来自 vhost 配置）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--project` | 是 |  | 项目名或路径 |
| `--url` |  |  | 指定站点 URL（见 launcher list 的 urls） |
| `--dry-run` |  |  | 只报告将做什么 |

### `launcher commands` — 列出某项目可用命令

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--project` | 是 |  | 项目名或路径 |

### `launcher editor` — 用编辑器 / IDE 打开项目目录

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--project` | 是 |  | 项目名或路径 |
| `--editor` |  |  | 临时指定编辑器命令（不落盘） |
| `--dry-run` |  |  | 只报告将做什么 |

### `launcher list` — 列出本地项目（www 目录 + vhost root 去重）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--www` |  |  | 覆盖 www 根目录 |
| `--sort` |  | name | 排序方式（recent = 最近使用优先） |
| `--limit` |  |  | 只输出前 N 个 |

### `launcher open` — 在终端打开项目并运行指定命令

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--project` | 是 |  | 项目名或路径 |
| `--id` | 是 |  | 命令 id（见 launcher commands） |
| `--dry-run` |  |  | 只报告将做什么 |

### `launcher remove` — 删除自定义命令（需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--id` | 是 |  | 命令 id |
| `--yes` |  |  | 确认删除（必填） |
| `--dry-run` |  |  | 只报告将做什么 |

### `launcher set-editor` — 设置打开项目用的编辑器命令（留空恢复自动探测）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--command` |  |  | 如 code {path} |
| `--reset` |  |  | 恢复自动探测 |
| `--dry-run` |  |  | 只报告将做什么 |

### `launcher set-www` — 把扫描根目录持久化到插件设置

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dir` |  |  | 项目扫描目录（绝对路径） |
| `--reset` |  |  | 恢复默认（<Gearbox>/www） |
| `--dry-run` |  |  | 只报告将做什么 |

## `logs` — 站点与应用日志聚合（只读）

### `logs sources` — 列出可查看的日志文件（Nginx / PHP / 站点应用）

（无参数）

### `logs tail` — 查看任意日志文件尾部（只读）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<path>` | 是 |  | 日志文件绝对路径 |
| `--lines` |  | 200 | 尾部行数（默认 200） |

## `mail` — 邮件捕获（.eml 落盘：Unix 走 sendmail_path，Windows 走 SMTP sink）

### `mail clear` — 清空捕获到的邮件（需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--yes` |  |  | 确认清空 |

### `mail disable` — 关闭邮件捕获并还原原有设置

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |

### `mail enable` — 为该版本开启邮件捕获（Unix 写 sendmail_path / Windows 写 SMTP）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |

### `mail list` — 列出捕获到的邮件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--limit` |  | 50 | 最多列出多少封（默认 50） |

### `mail show` — 查看邮件原文（默认最新一封）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 | latest | 邮件文件名 / 路径，或 latest |

### `mail status` — 查看某版本的邮件捕获状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名，如 php82 / 8.2 / 82 |

## `mcp` — MCP 服务（stdio；把只读 CLI 能力暴露给 AI 客户端）

### `mcp serve` — 以 stdio 启动 MCP 服务（JSON-RPC 2.0）

（无参数）

## `module` — 功能模块开关

### `module disable` — 停用模块（重启 GUI 生效）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<keys>` | 是 |  | 模块 key：redis/mysql/sqlite/log |
| `--dry-run` |  |  | 只报告将做什么 |

### `module enable` — 启用模块

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<keys>` | 是 |  | 模块 key：redis/mysql/sqlite/log |
| `--dry-run` |  |  | 只报告将做什么 |

### `module list` — 列出模块与启用状态

（无参数）

## `monitor` — 轻量资源监控（CPU / 内存，仅 Gearbox 管理进程）

### `monitor snapshot` — 输出各服务（Nginx / PHP / Redis / MySQL）的 CPU 与内存占用快照

（无参数）

## `mysql` — MySQL 管理

### `mysql list` — 列出实例

（无参数）

### `mysql log` — 查看错误日志尾部

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |
| `--lines` |  | 100 | 尾部行数（默认 100） |

### `mysql restart` — 重启实例

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

### `mysql start` — 启动实例

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

### `mysql status` — 实例状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

### `mysql stop` — 停止实例

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

## `netsim` — 弱网模拟（站点模式或需确认的系统模式）

### `netsim presets` — 列出弱网预设

（无参数）

### `netsim restore` — 恢复网络并撤销弱网模拟

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |

### `netsim start` — 启动弱网模拟

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--mode` |  | sites | sites = 只影响模拟端口上的本机站点；system = 整机出口 |
| `--preset` |  | cable-fault | 预设：cable-fault / 3g / high-latency / lossy / custom |
| `--duration` |  |  | 持续秒数（默认 600，最长 3600） |
| `--bandwidth` |  |  | 带宽，单位 Kbit/s |
| `--latency` |  |  | 延迟，单位毫秒 |
| `--jitter` |  |  | 抖动，单位毫秒 |
| `--loss` |  |  | 丢包率，0–100 |
| `--domain` |  |  | 站点模式只列出该域名的访问地址 |
| `--dry-run` |  |  | 只报告将做什么 |
| `--yes` |  |  | 确认系统模式会影响整机网络 |

### `netsim status` — 查看弱网模拟状态

（无参数）

### `netsim stop` — 停止弱网模拟

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |

## `nginx` — Nginx 管理

### `nginx logs` — 查看日志尾部

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--file` |  |  | 日志文件名（默认优先 error.log） |
| `--lines` |  | 100 | 尾部行数（默认 100） |
| `--list` |  |  | 只列出日志文件 |

### `nginx reload` — 平滑重载配置

（无参数）

### `nginx start` — 启动 nginx

（无参数）

### `nginx status` — 运行状态与路径信息

（无参数）

### `nginx stop` — 停止 nginx

（无参数）

### `nginx test` — 配置检查（nginx -t）

（无参数）

## `overview` — 首页总览仪表盘（只读快照）

### `overview summary` — 输出环境总览快照（服务状态 / 站点告警 / 健康级别）

（无参数）

## `php` — PHP 版本管理

### `php changelog` — 查询 php.net 官方更新日志（只读联网；--from 已装版本 → --to 目标版本的累计变更）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--series` | 是 |  | 版本系列，如 8.4 |
| `--from` |  |  | 已装版本（不含）；省略则只看目标版本本身的变更 |
| `--to` |  |  | 目标版本（含）；省略取该系列日志里的最新版 |
| `--limit` |  | 40 | 最多展示的版本数（默认 40，新到旧） |
| `--summary` |  |  | 只输出统计，不逐条列出（文本模式） |

### `php check` — 版本自检（版本/扩展/配置加载）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |

### `php ext-list` — 列出本地扩展与启用状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |

### `php ext-set` — 启用 / 禁用扩展（写 ini，自动备份）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |
| `--enable` |  |  | 要启用的扩展（逗号分隔） |
| `--disable` |  |  | 要禁用的扩展（逗号分隔） |
| `--dry-run` |  |  | 只报告将做什么 |

### `php ini` — 读取关键配置 / 已启用扩展

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |
| `--key` |  |  | 只读取指定配置键 |
| `--all` |  |  | 附带输出 ini 全文 |

### `php list` — 列出所有 PHP 版本与运行状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--no-status` |  |  | 不探测运行状态（更快） |
| `--precise` |  |  | 精确状态判定（校验进程命令行，较慢） |

### `php port` — 查看或修改 FastCGI 端口

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |
| `--set` |  |  | 设置为新端口（1-65535，不可与其它版本重复） |
| `--dry-run` |  |  | 只报告将做什么 |

### `php restart` — 重启版本（name 可为 all）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名，或 all 表示全部版本 |

### `php start` — 启动版本（name 可为 all）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名，或 all 表示全部版本 |

### `php status` — 查看单个版本状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名，如 php82 / 8.2 / 82 |

### `php stop` — 停止版本（name 可为 all）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名，或 all 表示全部版本 |

### `php xdebug-disable` — 关闭 Xdebug 调试（注释加载行，调试指令保留）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |
| `--dry-run` |  |  | 只报告将做什么 |

### `php xdebug-enable` — 开启 Xdebug 调试（写 ini：加载行 + 调试指令，自动备份并自检）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |
| `--port` |  | 9003 | 调试端口（默认 9003） |
| `--dry-run` |  |  | 只报告将做什么 |

### `php xdebug-status` — 查看 Xdebug 调试状态（是否已装 / 已开启 / 端口）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 版本名 |

## `plugin` — 内置插件管理

### `plugin disable` — 停用插件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<key>` | 是 |  | 插件 key |
| `--dry-run` |  |  | 只报告将做什么 |

### `plugin enable` — 启用插件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<key>` | 是 |  | 插件 key |
| `--dry-run` |  |  | 只报告将做什么 |

### `plugin list` — 列出插件与启用状态

（无参数）

### `plugin status` — 插件详情

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<key>` | 是 |  | 插件 key（如 keymouse） |

## `ports` — 端口占用（只读 netstat / lsof）

### `ports list` — 列出本机 TCP 监听端口与占用进程

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--only` |  |  | 按端口号 / 进程名 / 地址子串过滤 |
| `--kind` |  |  | 按归属过滤 |
| `--limit` |  |  | 最多列出多少条（默认全部） |

## `project` — 项目级配置（.phpvm.json）

### `project apply` — 按项目配置对齐：切站点 PHP / 写 hosts / 启服务

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--path` |  |  | 项目配置路径或所在目录 |
| `--dry-run` |  |  | 只报告将做什么 |
| `--hosts` |  |  | 写入 hosts（可能需要系统授权） |
| `--start` |  |  | 启动配置中列出的服务 |

### `project show` — 显示项目配置（--path 或从当前目录向上查找 .phpvm.json）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--path` |  |  | 项目配置路径或所在目录 |

## `pwa` — PWA 就绪（只读 manifest 与 Service Worker）

### `pwa report` — 检查站点的 manifest、Service Worker 与缓存策略

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` |  |  | 按域名子串过滤 |
| `--scheme` |  | http | 探测协议（默认 http） |
| `--timeout` |  | 2.0 | 单次探测超时秒数（默认 2） |

## `redis` — Redis 管理

### `redis cmd` — 执行单条命令

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |
| `--command` |  |  | Redis 命令，如 'GET foo' |
| `--db` |  |  | 逻辑库 0-15（默认 0） |
| `--force` |  |  | 允许高危命令（FLUSHALL/FLUSHDB/SHUTDOWN 等） |
| `--dry-run` |  |  | 只报告将做什么 |

### `redis list` — 列出实例

（无参数）

### `redis ping` — PING 测试

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

### `redis restart` — 重启实例

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

### `redis start` — 启动实例

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

### `redis status` — 实例状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

### `redis stop` — 停止实例

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 实例名（默认第一个） |

## `repos` — Git 工作区（只读 status / log）

### `repos list` — 汇总各项目的分支 / 未提交 / 领先落后

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--only` |  |  | 按项目名或路径子串过滤 |
| `--limit` |  |  | 最多查询多少个项目（默认全部） |
| `--timeout` |  | 6.0 | 单仓库超时秒数（默认 6） |

### `repos show` — 查看单个项目的详情与变更文件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<name>` | 是 |  | 项目名（或路径） |
| `--files` |  | 20 | 最多列出多少个变更文件（默认 20，0 = 不列） |

## `rss` — 讯脉：RSS / Atom 订阅与离线阅读

### `rss ack` — 将事件当前状态记为已了解

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--event` | 是 |  | 事件 ID |

### `rss add` — 添加订阅源（不立即抓取）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--url` | 是 |  | RSS / Atom 订阅地址 |
| `--title` |  |  | 自定义标题 |
| `--group` |  |  | 分组名称 |

### `rss archive-export` — 导出完整本地归档到新 JSON 文件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--file` | 是 |  | 尚不存在的 .json 文件路径 |

### `rss archive-import` — 从 JSON 归档恢复到空库，或用 --merge 合并同步

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--file` | 是 |  | 归档 .json 文件路径 |
| `--merge` |  |  | 与现有库合并（用于多端同步） |

### `rss articles` — 离线搜索本地文章（* 表示未读）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--query` |  |  | 搜索关键词 |
| `--feed` |  |  | 只看指定订阅源 ID |
| `--unread` |  |  | 只看未读文章 |
| `--limit` |  | 100 | 最多返回条数（1 至 500） |
| `--offset` |  |  | 跳过条数（默认 0） |

### `rss bookmark` — 收藏事件并保存备注

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--event` | 是 |  | 事件 ID |
| `--note` |  |  | 收藏备注 |

### `rss bookmarks` — 列出已收藏的事件

（无参数）

### `rss brief` — 生成事件本地简报与证据问答

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--event` | 是 |  | 事件 ID |
| `--question` |  |  | 针对事件证据的问题 |
| `--ai` |  |  | 显式启用可选 AI 增强（需先配置） |

### `rss changes` — 查看事件证据、快照与推荐原因

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--event` | 是 |  | 事件 ID |

### `rss conditions` — 列出可用追踪条件

（无参数）

### `rss discover` — 从网页发现 RSS / Atom 订阅地址

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--url` | 是 |  | 网站首页或订阅地址 |

### `rss events` — 列出本地事件与增量状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--changed` |  |  | 只列有新变化或已触发追踪的事件 |
| `--include-muted` |  |  | 包含被静音规则匹配的事件 |

### `rss export` — 导出订阅源到新 OPML 文件，不覆盖已有文件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--file` | 是 |  | 尚不存在的 .opml 文件路径 |

### `rss feedback` — 记录对事件的多推荐或少推荐反馈

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--event` | 是 |  | 事件 ID |
| `--action` | 是 |  | more 多推荐类似内容 / less 少推荐 |

### `rss feeds` — 列出订阅源、未读数与最近错误

（无参数）

### `rss filter-add` — 添加自定义静音规则（包含/排除关键词）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--name` | 是 |  | 规则名称 |
| `--include` | 是 |  | 包含关键词（逗号分隔，需全部匹配） |
| `--exclude` |  |  | 排除关键词（逗号分隔，任一命中即不静音） |

### `rss filter-remove` — 删除静音规则（执行需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--id` | 是 |  | 规则 ID |
| `--yes` |  |  | 确认删除静音规则 |

### `rss filters` — 列出自定义静音规则

（无参数）

### `rss import` — 从本地 OPML 导入订阅源，不抓取文章

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--file` | 是 |  | OPML 文件路径 |

### `rss mark` — 标记文章为已读或未读（默认已读）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--id` | 是 |  | 文章 ID |
| `--unread` |  |  | 改为未读 |

### `rss projects` — 列出已授权并解析的项目依赖

（无参数）

### `rss refresh` — 联网刷新订阅源，任一源失败时退出码为 1

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--feed` |  |  | 订阅源 ID（默认刷新所有启用的源） |
| `--due-minutes` |  |  | 只刷新距上次检查超过该分钟数的源（供外部定时任务使用） |

### `rss related` — 列出与本机 PHP 版本相关的事件

（无参数）

### `rss remove` — 删除订阅源及其本地文章（执行需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--feed` | 是 |  | 订阅源 ID |
| `--yes` |  |  | 确认删除订阅源及文章 |

### `rss review` — 查看最近一段时间的阅读回顾

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--days` |  | 7 | 回顾天数（1 至 365） |

### `rss revisions` — 查看原始文章修订历史

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--article` | 是 |  | 文章 ID |

### `rss show` — 查看本地文章正文，不改变已读状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--id` | 是 |  | 文章 ID |

### `rss today` — 按时间预算返回今日精选

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--minutes` |  | 5 | 阅读预算分钟数（1 至 60） |
| `--interest` |  |  | 关注主题（可重复） |

### `rss topic-add` — 将事件加入专题

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--topic` | 是 |  | 专题 ID |
| `--event` | 是 |  | 事件 ID |
| `--note` |  |  | 专题内备注 |

### `rss topic-create` — 创建专题

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--name` | 是 |  | 专题名称 |
| `--description` |  |  | 专题说明 |

### `rss topic-delete` — 删除专题（执行需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--id` | 是 |  | 专题 ID |
| `--yes` |  |  | 确认删除专题 |

### `rss topic-events` — 列出专题中的事件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--topic` | 是 |  | 专题 ID |

### `rss topic-export` — 导出专题为共享 JSON 包

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--topic` | 是 |  | 专题 ID |
| `--file` | 是 |  | 尚不存在的 .json 文件路径 |

### `rss topic-import` — 导入共享专题包，合并缺失的订阅、文章与事件

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--file` | 是 |  | 专题 .json 文件路径 |
| `--name` |  |  | 导入后的专题名称（可选） |

### `rss topic-remove` — 从专题移除事件（执行需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--topic` | 是 |  | 专题 ID |
| `--event` | 是 |  | 事件 ID |
| `--yes` |  |  | 确认移除 |

### `rss topics` — 列出专题

（无参数）

### `rss unbookmark` — 取消收藏事件（执行需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--event` | 是 |  | 事件 ID |
| `--yes` |  |  | 确认取消收藏 |

### `rss unwatch` — 删除条件追踪规则（执行需 --yes）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--id` | 是 |  | 追踪规则 ID |
| `--yes` |  |  | 确认删除追踪规则 |

### `rss update` — 修改订阅源（至少指定一个字段）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--feed` | 是 |  | 订阅源 ID |
| `--url` |  |  | 新的订阅地址 |
| `--title` |  |  | 自定义标题，传空字符串清除 |
| `--group` |  |  | 分组名称，传空字符串清除 |
| `--enable` |  |  | 启用订阅 |
| `--disable` |  |  | 停用订阅 |

### `rss watch` — 为事件设置条件追踪

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--event` | 是 |  | 事件 ID |
| `--when` | 是 |  | 触发条件 |
| `--value` |  |  | 条件值（如版本号或提醒时间） |

### `rss watch-natural` — 用自然语言描述追踪条件（本地规则解析）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只预览，不写入、不联网 |
| `--event` | 是 |  | 事件 ID |
| `--text` | 是 |  | 自然语言条件，如“等正式版再告诉我” |

### `rss watches` — 列出条件追踪规则

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--event` |  |  | 只看指定事件 ID |

## `schema` — 输出全部命令的自描述契约（供 AI 读取）

## `services` — 整套服务编排

### `services start-all` — 按序启动 PHP → Redis → MySQL → Nginx

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |
| `--php` |  |  | PHP 启动范围：newest（仅最新）/ used（站点引用+最新）/ active（跟随 cmd 生效版本）/ custom（按 PHP 页勾选）/ all（全部，默认），或逗号分隔的版本名（如 php82,php85） |

### `services stop-all` — 停止全部服务

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |

### `services systemd-status` — 查看 systemd 后端与各服务单元状态（只读）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--refresh` |  |  | 重新探测单元名（清缓存） |

## `site` — 站点（vhost）管理

### `site create` — 创建站点：写 vhost → 补 include → nginx -t → hosts → 重载

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` | 是 |  | 域名，可多个（空格分隔，支持 *.dev 泛解析） |
| `--root` | 是 |  | 项目目录（Laravel/ThinkPHP/Symfony/CodeIgniter/Slim 自动拼 /public；Yii/Drupal 自动拼 /web） |
| `--template` |  | laravel | 模板：laravel / wordpress / thinkphp / php / static / spa / symfony / codeigniter / yii / drupal / hyperf / slim / typecho / zblogphp / emlog |
| `--php` |  |  | PHP 版本名（决定 fastcgi_pass 端口） |
| `--port` |  |  | 直接指定 FastCGI 端口（与 --php 二选一） |
| `--no-php` |  |  | 不使用 PHP（静态 / 纯前端站点） |
| `--conf` |  |  | 配置文件名（默认 <安全域名>.conf） |
| `--https` |  |  | 生成 443 变体（需 openssl / mkcert） |
| `--rate-limit` |  |  | 带宽上限，如 1m / 500k |
| `--req-limit` |  |  | 请求速率，如 10r/s |
| `--conn-limit` |  |  | 并发连接数，如 50 |
| `--max-body` |  |  | 上传大小上限，如 20m |
| `--php-memory-limit` |  |  | PHP 内存上限，如 128M / 1G |
| `--php-max-execution` |  |  | PHP 执行超时秒数，如 30 |
| `--cpu-quota` |  |  | cgroup CPU 上限百分比，如 50%%（需 quota_backend=hard） |
| `--memory-max` |  |  | cgroup 内存上限，如 512M（需 quota_backend=hard） |
| `--dry-run` |  |  | 只输出将要写入的配置，不落盘 |
| `--hosts` |  |  | 同时写入 hosts（可能需要系统授权弹窗） |
| `--no-reload` |  |  | 创建成功后不重载 nginx |

### `site disable` — 禁用站点（改名 .conf.disabled）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |

### `site enable` — 启用站点

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |

### `site list` — 列出全部站点与 hosts/include 状态

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` |  |  | 按域名过滤 |

### `site php` — 切换站点使用的 PHP 版本（改 fastcgi_pass）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--php` | 是 |  | 目标 PHP 版本名 |

### `site pool-clear` — 删除站点的独立 FPM pool（可选 --php 把 fastcgi 切回版本默认）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--php` |  |  | 清除后切回该 PHP 版本的默认 socket/端口 |
| `--dry-run` |  |  | 只报告将做什么 |
| `--no-reload` |  |  | 删完不 reload php-fpm / nginx |

### `site pool-get` — 查看单个站点的独立 FPM pool

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |

### `site pool-set` — 为站点写独立 PHP-FPM pool 并切换 fastcgi_pass（需 fpm_pool_backend=file）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--php` | 是 |  | PHP 版本名（决定 reload 哪个 FPM 单元） |
| `--max-children` |  | 5 | pm.max_children（默认 5） |
| `--dry-run` |  |  | 只报告将做什么 |
| `--no-reload` |  |  | 写完不 reload php-fpm / nginx |

### `site pool-status` — 查看 FPM pool 后端与已登记的站点 pool（只读）

（无参数）

### `site quota-clear` — 清除站点配额（需显式指令，自动备份）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--dry-run` |  |  | 只报告将改什么 |
| `--no-reload` |  |  | 写入后不重载 nginx |

### `site quota-disk-probe` — 只读探测 docroot 的文件系统是否支持 project quota

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--docroot` |  |  | 站点文档根目录的绝对路径 |

### `site quota-disk-status` — 只读查看 project quota 用量报表

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--docroot` |  |  | 站点文档根目录的绝对路径 |

### `site quota-get` — 查看站点的资源配额与将生效的 nginx 指令

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |

### `site quota-hard-status` — 查看 cgroup 硬限制后端 / helper / unit 状态（只读）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 可选站点标识：附带查看该站点 unit 的当前属性 |

### `site quota-list` — 列出全部已设置的站点配额

（无参数）

### `site quota-set` — 设置站点资源软限制（带宽/请求/并发/上传/PHP 参数）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--rate-limit` |  |  | 带宽上限，如 1m / 500k |
| `--req-limit` |  |  | 请求速率，如 10r/s |
| `--conn-limit` |  |  | 并发连接数，如 50 |
| `--max-body` |  |  | 上传大小上限，如 20m |
| `--php-memory-limit` |  |  | PHP 内存上限，如 128M / 1G |
| `--php-max-execution` |  |  | PHP 执行超时秒数，如 30 |
| `--cpu-quota` |  |  | cgroup CPU 上限百分比，如 50%% / 150%%（需 quota_backend=hard） |
| `--memory-max` |  |  | cgroup 内存上限，如 512M / 2G（需 quota_backend=hard） |
| `--dry-run` |  |  | 只报告将改什么 |
| `--no-reload` |  |  | 写入后不重载 nginx |

### `site remove` — 删除站点配置（需 --yes，自动备份）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--yes` |  |  | 确认删除 |
| `--dry-run` |  |  | 只报告将做什么 |
| `--no-reload` |  |  | 删除成功后不重载 nginx |

### `site render` — 只渲染站点配置文本，不写入（预览用）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` | 是 |  | 域名，可多个（空格分隔，支持 *.dev 泛解析） |
| `--root` | 是 |  | 项目目录（Laravel/ThinkPHP/Symfony/CodeIgniter/Slim 自动拼 /public；Yii/Drupal 自动拼 /web） |
| `--template` |  | laravel | 模板：laravel / wordpress / thinkphp / php / static / spa / symfony / codeigniter / yii / drupal / hyperf / slim / typecho / zblogphp / emlog |
| `--php` |  |  | PHP 版本名（决定 fastcgi_pass 端口） |
| `--port` |  |  | 直接指定 FastCGI 端口（与 --php 二选一） |
| `--no-php` |  |  | 不使用 PHP（静态 / 纯前端站点） |
| `--conf` |  |  | 配置文件名（默认 <安全域名>.conf） |
| `--https` |  |  | 生成 443 变体（需 openssl / mkcert） |
| `--rate-limit` |  |  | 带宽上限，如 1m / 500k |
| `--req-limit` |  |  | 请求速率，如 10r/s |
| `--conn-limit` |  |  | 并发连接数，如 50 |
| `--max-body` |  |  | 上传大小上限，如 20m |
| `--php-memory-limit` |  |  | PHP 内存上限，如 128M / 1G |
| `--php-max-execution` |  |  | PHP 执行超时秒数，如 30 |
| `--cpu-quota` |  |  | cgroup CPU 上限百分比，如 50%%（需 quota_backend=hard） |
| `--memory-max` |  |  | cgroup 内存上限，如 512M（需 quota_backend=hard） |
| `--dry-run` |  |  | 只输出将要写入的配置，不落盘 |

### `site secure` — 为既有站点启用 HTTPS（生成证书 + 追加 443 server 块）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--dry-run` |  |  | 只报告将做什么 |

### `site show` — 查看单个站点详情与配置内容

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |

### `site sync-port` — 一键把引用旧端口的 fastcgi_pass 替换为新端口

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--old` | 是 |  | 旧端口 |
| `--new` | 是 |  | 新端口 |
| `--reload` |  |  | 同步成功后平滑重载 nginx |
| `--dry-run` |  |  | 只列出将被修改的文件 |

### `site unsecure` — 关闭既有站点的 HTTPS（移除 443 server 块）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<target>` | 是 |  | 域名 / 配置文件名 / 配置文件路径 |
| `--dry-run` |  |  | 只报告将做什么 |

## `spa` — SPA 接口配对（只读 vhost 与站点目录）

### `spa report` — 检查 SPA 站点是否把 /api 反代到对应后端

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--domain` |  |  | 按域名子串过滤 |

## `sqlite` — SQLite 只读查询

### `sqlite columns` — 查看表结构

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<path>` | 是 |  | 数据库文件路径 |
| `<table>` | 是 |  | 表名 |

### `sqlite query` — 执行只读查询（SELECT / WITH / PRAGMA / EXPLAIN / VALUES）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<path>` | 是 |  | 数据库文件路径 |
| `<sql>` | 是 |  | SQL 语句（建议加引号） |
| `--limit` |  | 200 | 返回行数上限（默认 200） |
| `--offset` |  |  | 跳过前 N 行 |

### `sqlite tables` — 列出表 / 视图

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `<path>` | 是 |  | 数据库文件路径 |

## `ssh` — SSH 主机、命令片段与远端文件

### `ssh file` — 远端 SFTP 文件浏览 / 受控写入（ADR 45）

（无参数）

**子动作**（用法：`python3 cli.py ssh file <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `cat` | 预览远端文本（默认最多 256 KiB，超限截断） | `--host`、`<path>`、`--timeout`、`--trust-host`、`--max-bytes` |
| `get` | 下载远端文件到本地（有大小上限；可 --dry-run） | `--host`、`<remote>`、`<local>`、`--max-bytes`、`--timeout`、`--trust-host`、`--dry-run` |
| `ls` | 列出远端目录（有条数上限，可分页） | `--host`、`<path>`、`--timeout`、`--trust-host`、`--limit`、`--offset` |
| `mkdir` | 创建远端目录（不递归；可 --dry-run） | `--host`、`<path>`、`--timeout`、`--trust-host`、`--dry-run` |
| `put` | 上传本地文件到远端（覆盖需 --yes；可 --dry-run） | `--host`、`<local>`、`<remote>`、`--max-bytes`、`--timeout`、`--trust-host`、`--dry-run`、`--yes` |
| `rm` | 删除远端文件或空目录（需 --yes；可 --dry-run；不递归） | `--host`、`<path>`、`--timeout`、`--trust-host`、`--yes`、`--dry-run` |
| `stat` | 查看远端路径元数据 | `--host`、`<path>`、`--timeout`、`--trust-host` |

### `ssh host` — 主机配置 / 测试连接 / 打开终端

（无参数）

**子动作**（用法：`python3 cli.py ssh host <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `add` | 新增主机（密码从 stdin 读，不进命令行历史） | `--name`、`--host`、`--port`、`--user`、`--auth`、`--key-path`、`--passphrase-stdin`、`--tags`、`--note`、`--password-stdin`、`--dry-run` |
| `connect` | 用系统终端打开 SSH 会话（密码在终端内输入） | `<target>`、`--dry-run` |
| `list` | 列出主机 | `--query`、`--tag` |
| `overview` | 拉取一次只读系统概览（负载/内存/磁盘/网络累计） | `<target>`、`--timeout`、`--trust-host` |
| `remove` | 删除主机（需 --yes） | `<target>`、`--yes`、`--dry-run` |
| `test` | 测试连接（真实握手） | `<target>`、`--timeout`、`--trust-host` |
| `update` | 更新主机字段 | `<target>`、`--name`、`--host`、`--port`、`--user`、`--auth`、`--key-path`、`--passphrase-stdin`、`--tags`、`--note`、`--password-stdin`、`--dry-run` |

### `ssh snippet` — 命令片段管理 / 远端执行

（无参数）

**子动作**（用法：`python3 cli.py ssh snippet <子动作> [options]`）：

| 子动作 | 说明 | 参数 |
|---|---|---|
| `add` | 新增命令片段 | `--name`、`--command-text`、`--host`、`--tags`、`--note`、`--dry-run` |
| `list` | 列出命令片段 | `--host`、`--query`、`--tag` |
| `remove` | 删除命令片段（需 --yes） | `<target>`、`--yes`、`--dry-run` |
| `run` | 在远端执行片段（需 --yes，可先 --dry-run 预览） | `<target>`、`--host`、`--timeout`、`--trust-host`、`--dry-run`、`--yes` |
| `update` | 更新命令片段 | `<target>`、`--name`、`--command-text`、`--host`、`--clear-hosts`、`--tags`、`--note`、`--dry-run` |

## `tune` — 开发环境配置推荐（PHP / Nginx）

### `tune apply` — 写入建议项（自动备份 .bak；nginx 写入后跑 nginx -t，失败自动还原）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--target` | 是 |  | 目标：php / nginx |
| `--name` |  |  | PHP 版本名（--target php） |
| `--items` |  |  | 要写入的键名（逗号分隔）；省略表示全部建议 |
| `--reload` |  |  | （--target nginx）写入成功后平滑重载 |
| `--dry-run` |  |  | 只报告将做什么 |

### `tune suggest` — 按本机硬件列出开发环境推荐值（只读，不写文件）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--target` | 是 |  | 目标：php / nginx |
| `--name` |  |  | PHP 版本名（--target php；省略时若只有一个版本则用它） |
| `--only` |  |  | 只看指定项（逗号分隔键名） |

## `update` — 软件更新

### `update check` — 检查 GitHub Releases 最新版本

（无参数）

### `update download` — 下载本平台安装包（SHA-256 校验）

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--dry-run` |  |  | 只报告将做什么 |

## `version` — 输出版本与环境路径信息

## `workers` — Laravel 队列（只读进程列表）

### `workers list` — 列出 Laravel 项目对应的 queue / schedule 进程

（无参数）
