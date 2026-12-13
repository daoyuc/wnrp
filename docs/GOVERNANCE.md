# 架构治理与降熵台账

本文件记录 phpvm 代码库系统性架构降熵、规范归一、模块解耦与复杂度治理的基线测绘、任务池、收口事项与分批演进进度。
架构原则与横切铁律见 [`ARCHITECTURE.md`](ARCHITECTURE.md)，重大技术取舍同步沉淀到 [`DECISIONS.md`](DECISIONS.md)。

## 1. 基线测绘（起点 `d30e082`）

- **规模**：非测试 Python 文件 134 个，总计 45,445 行；单元测试 836 例（跳过 15 例）。
- **巨石集中点**：
  - `cli.py`：4,847 行，145 个 `cmd_*` 处理器 + 737 行 `build_parser()`，扇出 53 个内部模块。
  - `ui/main_window.py`：1,946 行，86 个方法，扇出 45 个内部模块（杂糅壳层、设置页、关于页、托盘菜单与崩溃调度）。
  - `ui/php_panel.py`（1,028 行）、`ui/dialogs.py`（995 行，7 个对话框）、`ui/ssh_panel.py`（867 行）、`ui/site_wizard.py`（836 行）。
- **分层基线**：`core/*` 与 `cli.py` 均无反向依赖 `ui/*` / `tkinter`，`paramiko` 无顶层导入。
- **循环依赖基线**：顶层循环 0 个；延迟导入循环 **4 个**（全在 `core/` 内）：
  1. `core.modules` ↔ `core.plugins`
  2. `core.plugins.keymouse` ↔ `core.plugins.keymouse.daemon`
  3. `core.mail_catcher` ↔ `core.mail_sink`
  4. `core.crash_watchdog` ↔ `core.service_group`

## 2. 依赖拓扑与扇入/扇出地图

- **核心底座（最高扇入）**：`core.i18n`（80）、`core.config`（40）、`core.process_utils`（36）、`ui.theme`（32）、`core.run_log`（24）、`core.php_manager`（22）、`ui.window_utils`（21）、`ui.widgets`（21）、`core.app_paths`（18）、`core.vhost_manager`（16）、`core.file_backup`（12）。
- **目标依赖方向（严格 DAG）**：
  - `cli.py` → `cli_app/*` → `core/*`
  - `main.py` → `ui/*` → `core/*`
  - `core/` 内基础设施层（`app_paths` / `i18n` / `config` / `file_backup` / `process_utils` / `run_log` / `net_ssl`）← 领域服务层 ← 编排/聚合层（`site_service` / `service_group` / `overview` / `diag`）
  - 跨领域不横向串门（例如 `core/db/*` 不得依赖 `core/ssh_store.py`）。

## 3. 状态所有权地图

| 状态载体 | 唯一权威写入者 | 权限/备份策略 | 环境变量覆盖 | 备注 |
|---|---|---|---|---|
| `config.json` | `core/config.py::Config` | 原子替换（`os.replace`）+ 损坏改名 `.broken` | `PHPVM_CONFIG` | `settings.*` 必须在 `DEFAULT_SETTINGS` 登记 |
| `ssh_hosts.json` | `core/ssh_store.py` | `.bak` + 原子写 + `0600`/Windows `icacls` | `PHPVM_SSH_HOSTS` | 不进 `config.json` / 备份包 / 安装包 |
| `ssh_known_hosts` | `core/ssh_manager.py` | 显式信任后写入 | `PHPVM_SSH_KNOWN_HOSTS` | 首次连接必须 `RejectPolicy` |
| `db_connections.json` | `core/db/store.py` | `.bak` + 原子写 + `0600`/Windows `icacls` | `PHPVM_DB_CONNECTIONS` | 不进 `config.json` / 备份包 / 安装包 |
| `db_audit/*.jsonl` | `core/db/audit.py` | 逐行 `fsync` + 私有权限 | `PHPVM_DB_AUDIT_DIR` | 写库前强制追加成功 |
| `run_log.log(.1)` | `core/run_log.py` | 单写线程 + 1MB 轮转 | `PHPVM_RUN_LOG` | 内存保留最近 2000 条 |
| `crash_watchdog.*` | `core/crash_watchdog.py` | 锁文件 + 原子 JSON 状态 | — | 与 GUI 生命周期解耦 |
| `recover_history.json` | `core/recover_history.py` | 原子 JSON 写 | — | 供崩溃详情对话框只读展示 |
| `plugins/keymouse/*` | `core/plugins/keymouse/daemon.py` | SQLite WAL + 锁/心跳/停机标记 | — | GUI 与 CLI 只读 `mode=ro` |
| 数据目录 / 环境根 | `core/app_paths.py` / `core/config.py` | 只读探测 | `PHPVM_HOME` / `WNRP_ROOT` | — |

## 4. 重复实现与技术方案盘点

| 领域 | 基线现状（平行实现 / 漂移） | 收敛目标（单一权威实现） |
|---|---|---|
| 私有文件权限与原子 JSON 写 | `ssh_store.py` 与 `db/store.py` 复制粘贴 `_atomic_write*`；`db/store.py` 与 `db/audit.py` 跨领域 import `core.ssh_store.set_secret_permissions`；`db/store.py` 漏给 `.bak` 设权限；`config.py` / `crash_watchdog.py` / `recover_history.py` 各自手写 JSON 落盘 | 统一收敛到 `core/file_backup.py`（`set_secret_permissions` / `atomic_write_json` / `backup(..., secret=True)`），消除 `core.db -> core.ssh_store` 依赖 |
| 隐藏子进程窗口标志 | `CREATE_NO_WINDOW` 与魔数 `0x08000000` 散落 7 个模块 | 统一走 `core/process_utils.py::no_window_flags()` |
| Quota Helper 调用 | `core/quota_hard.py::_invoke` 与 `core/disk_quota.py::_invoke` 几乎完全重复 | 收敛到 `core/quota_hard.py::invoke_helper()` |
| UI 队列消费与轮询 | 28 个 UI 类分裂为两套手写循环（10 处 `_drain/_start_drain` + 18 处 `_poll/rearm_poll`）；`MysqlPanel._drain` 违反自愈契约；销毁未取消 `after` 导致测试刷出大量 Tcl `invalid command name` | 在 `ui/window_utils.py` 提供单一权威 `QueueDrainer`（幂等启动 + 逐条异常隔离 + `rearm_poll` + `<Destroy>` 自动 `after_cancel`） |
| CLI 命令定义与注册 | `cli.py` 4,847 行巨石，处理器与 737 行 `build_parser()` 分离超过 3,000 行 | 拆分为 `cli_app/` 领域模块（处理器与 `register(sub)` 就近共置），`cli.py` 保持薄入口与 100% 字节级契约一致 |
| 主窗口壳层与页面 | `ui/main_window.py` 1,946 行混合壳层、设置页、关于页与托盘菜单构建 | 拆出独立设置页与关于页面板，托盘菜单构建回收到 `ui/tray.py` |

## 5. 规范偏离清单（基线实测）

1. **[已纳入 Batch 0]** `core/config.py::DEFAULT_SETTINGS` 遗漏 `last_page`、`log_last_source`、`mail_php` 三个写入键，导致三项 UI 记忆设置重启即丢失。
2. **[已纳入 Batch 0]** `cli.py` 漏译词条 `"  {kind}: {unit} · {state}"` 导致 CI 门禁 `python _i18n_scan.py --fail-under=0` 失败。
3. **[已纳入 Batch 1]** `core/db/store.py` 与 `core/db/audit.py` 跨领域依赖 `core/ssh_store.py`，且 `db/store.py` 备份文件未收紧权限。
4. **[已纳入 Batch 2]** `core/` 存在 4 处延迟导入循环。
5. **[已纳入 Batch 3]** `ui/mysql_panel.py::_drain()` 未隔离异常、未用 `rearm_poll`、单条消费；`MysqlPanel`、`LogPanel`、`SqlitePanel` 含 `tk.Text` 但缺 `refresh_theme()`。
6. **[已纳入 Batch 6]** `AGENTS.md` 与 `ARCHITECTURE.md` 中的多项架构铁律此前仅有文字约定，缺乏 AST / 契约自动化测试兜底。

## 6. 优化任务池（按价值与风险排序）

| 批次 | 主题 | 涉及模块 | 状态 | 备注 |
|---|---|---|---|---|
| Batch 0 | 架构台账建立 + 修复 `DEFAULT_SETTINGS` 遗漏与 i18n CI 门禁 | `core/config.py`、`i18n/*/01b_managers.json`、`docs/GOVERNANCE.md`、`docs/README.md` | 已完成 | 已清基线缺陷，恢复全绿 CI |
| Batch 1 | 基础设施归一：文件原子写/私有权限、隐藏窗口标志、Quota Helper 调用 | `core/file_backup.py`、`core/process_utils.py`、`core/ssh_store.py`、`core/db/*`、`core/quota_hard.py`、`core/disk_quota.py` 等 | 已完成 | 已消除 `core.db -> core.ssh_store` 耦合与重复原子写/helper 调用（ADR 34） |
| Batch 2 | 消除 `core/` 全部 4 处循环依赖，达成严格 DAG | `core/modules.py`、`core/plugins/*`、`core/mail_*`、`core/crash_watchdog.py`、`core/service_group.py`、`core/php_scope.py` | 已完成 | `core/` 顶层与延迟循环均清零（ADR 35） |
| Batch 3 | 统一 UI 队列消费原语 `QueueDrainer` + 修复 `MysqlPanel` 契约与主题钩子 | `ui/window_utils.py`、各 `ui/*_panel.py` / `ui/*_dialog.py` | 已完成 | 10 个面板/对话框迁入 `QueueDrainer`，补齐 4 面板 `refresh_theme()`（ADR 36） |
| Batch 4 | 解耦 `cli.py` 巨石为 `cli_app/` 领域模块（契约字节级等价） | `cli.py`、`cli_app/*` | 已完成 | `cli.py` 4,847→38 行，拆为 8 个领域模块，`schema --json` 字节级一致（ADR 37） |
| Batch 5 | 解耦 `ui/main_window.py`（抽离设置页、关于页与托盘菜单构建） | `ui/main_window.py`、`ui/settings_panel.py`、`ui/about_panel.py`、`ui/tray_menu.py` | 已完成 | 主窗口 1,946→1,355 行，清零全部 `after` 销毁噪音（ADR 38） |
| Batch 6 | 机器可执行架构门禁（AST / 契约单测）+ 最终验收审计 | `tests/test_architecture.py`、`cli_app/cmd_data.py`、`docs/*`、`AGENTS.md` | 已完成 | 11 项架构守卫纳入 CI，顺带修复 `redis cmd --command` 覆盖 `Result.command` 缺陷（ADR 39） |

## 7. 已收口事项（2026-12-13）

以下三项原先挂在「待产品确认」，本轮凭现有证据收口：

- **旧 `sqlite` 独立面板：保留，不删**。`ui/sqlite_panel.py` 仍以 `legacy` 标记注册（`core/modules.py`），**新装默认写入 `disabled_modules`**、升级用户保持原配置，设置页名称标注「已并入「数据库」，建议关闭」。删除面板与 `sqlite` CLI 命令组会破坏升级用户的既有页签，**不再作为待决项**；真要退场须另立 ADR 并先给迁移提示。
- **`disk_quota.available()` 与 cgroup v2 解耦：已实施**。`core/quota_hard.py` 拆出 `cgroup_available()` / `helper_available()`，`core/disk_quota.py::available()` 改为「Linux + helper」，磁盘只读探测不再被 cgroup v2 挡住（ADR 51）；cgroup 硬限制的契约不变。
- **根目录遗留文件：删一留一**。`phpvm-structure.html`（2026-10-03 的目录树快照，全仓库无引用、内容已过期）删除；`_e2e_update.py` 保留 —— 它是可运行的升级链路自测脚本，README 的目录说明仍引用它。

## 8. 批次执行进度记录

- **基线验证（`d30e082`）**：在隔离 worktree `refactor/arch-governance` 测得单元测试 836 通过（15 跳过），`_docs_cli.py --check` 通过，`_i18n_scan.py --fail-under=0` 失败（缺失 1 条），`DEFAULT_SETTINGS` 漏登 3 项设置。
- **Batch 0（完成）**：建立 `docs/GOVERNANCE.md` 并在 `docs/README.md` 登记；在 `core/config.py::DEFAULT_SETTINGS` 补登 `last_page` / `log_last_source` / `mail_php` 并补 `tests/test_config.py` 跨重启持久化回归测试；补齐 4 语言 `01b_managers.json` 缺失词条，恢复 `_i18n_scan.py --fail-under=0` 零缺失通过。
- **Batch 1（完成）**：收敛 `set_secret_permissions` / `atomic_write_json` / `backup(..., secret=True)` 至 `core/file_backup.py`，迁移 `ssh_store` / `ssh_manager` / `db/{store,audit,mysql_cli}` / `config` / `crash_watchdog` / `recover_history`，消除 `core.db -> core.ssh_store` 跨领域依赖并修复 `db_connections.json.bak` 权限缺口；收敛 `no_window_flags()` 至 `core/process_utils.py` 并清理全部散落 `CREATE_NO_WINDOW`/`0x08000000`；收敛 `quota_hard.invoke_helper()` 消除 `disk_quota._invoke` 重复；沉淀 ADR 34。
- **Batch 2（完成）**：拆出 `core/plugins/discovery.py` 与 `core/php_scope.py`，下沉 `keymouse` 能力判定至 `collector.py`、下沉 `mail_dir()` 至 `mail_sink.py`，将 `core/` 全部 4 处延迟导入循环清零为严格 DAG（移除 `ServiceGroup(pm, None, None)` 临时拼装）；沉淀 ADR 35。
- **Batch 3（完成）**：在 `ui/window_utils.py` 引入单一权威 `QueueDrainer`（幂等启动、逐条/批量排空、异常隔离、不可见降频与 `<Destroy>` 自动 `after_cancel`），迁移全部 10 个 `_drain` 面板/对话框并修复 `MysqlPanel` 自愈契约与 `SiteWizardDialog._poll` 续排；为 `MysqlPanel` / `NginxPanel` / `LogPanel` / `SqlitePanel` 补齐 `refresh_theme()`；补充 `QueueDrainer` 稳定性测试并沉淀 ADR 36。
- **Batch 4（完成）**：将 4,847 行 `cli.py` 巨石按领域拆解为 `cli_app/`（`common` + `cmd_{core,php,web,data,ssh,plugins}` + `__init__`），处理器与参数注册就近共置，清理死代码 `_set_path`、合并 `human_size` 与 `read_stdin_secret`、纳入 `_i18n_scan.py`；验证 `schema --json` 与基线 100% 一致、`_docs_cli.py --check` 与全部 116 个 CLI/文档测试通过；沉淀 ADR 37。
- **Batch 5（完成）**：从 `ui/main_window.py` 拆离 `ui/settings_panel.py`、`ui/about_panel.py` 与平台无关的 `ui/tray_menu.py`，将主窗口队列迁入 `QueueDrainer` 并在 `destroy()` 统一取消挂起 `after` 定时器，彻底消除主窗口销毁期全部 `invalid command name` Tcl 噪音；新增 `tests/test_tray_menu.py` 并沉淀 ADR 38。
- **Batch 6（完成）**：新增 `tests/test_architecture.py`（11 项 AST/依赖/契约防回归守卫，自动纳入 CI），扩展 `tests/test_docs.py` 校验 `cli_app/` 引用；守卫首次运行即检出并修复 `redis cmd --command` 覆盖 `Result.command` 的既有缺陷并同步 `docs/CLI.md`；沉淀 ADR 39。
- **治理收口（2026-12-13）**：§7 三项全部收口 —— legacy `sqlite` 面板保留并明确「新装默认关、删除需另立 ADR」；磁盘配额可用性解耦（ADR 51）；删除过期的 `phpvm-structure.html`、保留 `_e2e_update.py`。同轮落地 MIT `LICENSE`（ADR 50）与 `_i18n_scan.py` 生成物强制 LF。
