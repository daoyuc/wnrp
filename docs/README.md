# phpvm 文档体系

phpvm 的文档按「**读者意图**」分层，每份文档只解决一类问题，避免互相抄写造成漂移。

## 文档地图

| 文档 | 回答什么问题 | 读者 | 何时必须改 |
|---|---|---|---|
| [`../README.md`](../README.md) | **它能做什么、怎么用**：功能清单、界面说明、CLI 用法、端口映射、config.json | 使用者 / 新同事 | 用户可见行为变化（新增按钮、参数、设置项） |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | **它是怎么做出来的**：分层、依赖方向、并发模型、数据落点、横切铁律 | 二次开发者 / 接手人 | 新增层、改变线程或进程模型、新增运行期文件 |
| [`MODULES.md`](MODULES.md) | **功能落在哪些文件**：能力 → UI 入口 → core 落点 → 持久化 | 改需求前先定位代码 | 新增/拆分模块、面板改名、模块开关调整 |
| [`FLOWS.md`](FLOWS.md) | **关键动作的完整链路**：启动、建站、同步端口、自动启动、崩溃自愈、升级 | 排查线上现象 / 做影响面评估 | 流程步骤或回滚策略变化 |
| [`CLI.md`](CLI.md) | **命令行全部命令与参数**（由 `_docs_cli.py` 生成，勿手改） | AI / 脚本 / 写自动化时查参数 | 不手改：改命令后跑 `python3 _docs_cli.py` |
| [`DECISIONS.md`](DECISIONS.md) | **关键取舍与理由**：为什么按端口启停、为什么只用一份 php.ini、为什么自启只拉最新 PHP | 想推翻某条约定 / 新增同类能力 | 决策变更或新增重大取舍 |
| [`EVOLUTION.md`](EVOLUTION.md) | **怎么走到这、接下来往哪走**：阶段划分与判据、各阶段关键转折、能力演进曲线、下一步建议 | 规划者 / 接手人 | 架构级转折、阶段矛盾迁移、新能力域出现 |
| [`GOVERNANCE.md`](GOVERNANCE.md) | **架构治理与降熵台账**：基线架构地图、依赖图、状态所有权、重复/偏离清单、任务池与批次进度 | 维护者 / 并行开发 Agent | 每批架构治理完成并验证后同步 |
| [`../ROADMAP.md`](../ROADMAP.md) | **还没做什么、为什么**：现状基线 → 对标差距 → 优先级路线 | 规划者 | 功能立项/落地后 |
| [`../AGENTS.md`](../AGENTS.md) | **AI / 脚本怎么调用**：CLI 唯一入口、响应契约、安全约束 | AI 编码助手 / 自动化脚本 | 命令行契约变化（同时跑 `cli.py schema` 核对） |

## 推荐阅读路径

- **第一次接触本项目**：`README.md` 的「功能说明」→ `ARCHITECTURE.md` 全文 → 需要动手时查 `MODULES.md`
- **定位「某功能在哪」**：`MODULES.md` 表格 → 直接跳 core 文件；CLI 侧补看 `AGENTS.md` / `CLI.md`
- **评估一次改动的影响面**：`ARCHITECTURE.md` 的「横切铁律」+ `FLOWS.md` 对应流程
- **查命令参数**：`CLI.md`（自动生成的完整参考）；**问「为什么这样设计」**：`DECISIONS.md`
- **接手项目 / 规划下一步**：`EVOLUTION.md`（阶段脉络与转折）→ `ROADMAP.md`（还没做什么、逐轮流水账）
- **让 AI 干活**：`AGENTS.md`（命令契约）→ `MODULES.md`（落点）→ 相关代码

## 维护规则（轻量但强制）

1. **改代码同轮同步文档**：按上表「何时必须改」执行；文档与代码不一致时，以代码为准并当轮修文档。
2. **一份事实只写一遍**：功能怎么用写在 `README.md`，架构约束写在 `ARCHITECTURE.md`，其余文档用链接引用，不复制正文。
3. **命令行契约以 `python cli.py schema --json` 为准**：`docs/CLI.md` 是它的渲染产物，
   改完命令跑 `python3 _docs_cli.py` 重新生成（`python3 _docs_cli.py --check` 可单独校验）。
4. **新增界面文案**：用 `t()` 包裹后跑 `python _i18n_scan.py --report`，补内置语言 `i18n/<lang>/*.json` 词条；可下载语言包 `langpacks/*.json` 同样纳入 `_i18n_scan.py --fail-under=0` 覆盖率检查。新增文案时必须同时补齐 4 个语言包词条、递增 `version`、按 `i18n/_keys.json` 全量键重算 `msgid_hash`，并同步更新 `langpacks/index.json` 的 `version` / `sha256` / `size`（这样已安装旧版的用户会收到更新提示）。
5. **不提交运行期文件**：`config.json`、`run_log.log*`、`recover_history.json`、`crash_watchdog.*`、`updates/`、`dist/`、`plugins/`（插件数据，如 `plugins/keymouse/` 的 `stats.db` 与 `daemon.*`）、`ssh_hosts.json*` 与 `ssh_known_hosts*`（SSH 凭据与指纹，本机私有）、`db_connections.json*` 与 `db_audit/`（数据库连接凭据与写操作审计，本机私有，ADR 28）、`net_sim.json` / `net_sim.stop` / `net_sim_pf_*`（弱网模拟运行期状态，ADR 48）、`site_guard/`（入侵检测隔离区与封禁状态，ADR 49）、`php_version_cache.json`（PHP 版本探测缓存）。
6. **正确性靠 `tests/test_docs.py` 兜底**：链接可达、引用的代码路径存在、`docs/CLI.md` 与代码同步、
   Markdown 表格列数一致（单元格里出现裸 `|` 会撑坏表格，需写成 `\|`）。改完文档跑一次：
   `python -m unittest tests.test_docs`。
7. **文档事实基线**：本文档体系初次建立并核对代码于 `1d5c5e9`（2026-09-24）；此后按第 1 条滚动维护，不单独维护「基线」，因为每轮改动都必须同步。
8. **新增内置插件**：在 `core/plugins/<name>/` 放 `MANIFEST`（`PluginSpec`）+ 逻辑与可选后台脚本，面板放 `ui/plugins/`；插件 key 由 `core/modules.py` 自动并入模块开关，设置页与启动快照无需改枚举；新面板要实现 `auto_refresh()` / `refresh_theme()`，并确认已进 `ui/main_window.py::_refresh_panels()` 的插件面板列表。新装把新 key 写入 `core/config.py` 的 `DEFAULT_SETTINGS["disabled_modules"]`，已有该键的配置不覆盖。
9. **多语言 README 同步**：根目录 `README.md` 是简体中文基准，`README.zh-TW.md` / `README.en.md` / `README.ja.md` / `README.ko.md` 同步其功能清单与语言切换链接；`tests/test_docs.py` 已把各语言 README 纳入链接与表格校验。

## 现有实现基调（写文档时请守住这些前提）

- `core/*` 不依赖 tkinter，可被 CLI / 守护进程 / 测试单独使用；`ui/*` 单向依赖 `core/*`。
- 插件是**声明式内置目录**：`core/plugins/<name>/` 只声明 `MANIFEST`、面板路径与后台脚本，界面实现由主窗口从 `ui/plugins/` 延迟导入；单个插件导入失败只 warn，不影响其余导航项。
- 所有对外部文件的写入走「备份 → 改 → 校验 → 失败回滚」，见 `core/file_backup.py`。
- 跨平台差异集中在少数模块（`process_utils` / `path_manager` / `autostart` / `nginx_manager` / `app_paths` / `theme`），其余代码保持平台无关。
