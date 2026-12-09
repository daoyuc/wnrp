# -*- coding: utf-8 -*-
"""架构防回归守卫：把核心架构铁律转为机器可执行的 AST 与契约单测。

覆盖已确立的全部关键边界与单一权威规范（无需 GUI / 网络 / 第三方包）：
1. 分层边界：core/、cli.py、cli_app/ 绝不导入 ui/ 或 tkinter；
2. 第三方依赖延迟导入：paramiko 仅允许在 core/ssh_manager.py 函数内导入（ADR 23）；
3. 无环依赖 DAG：core/ 全量（含延迟导入）无循环（ADR 35），cli_app/ 无循环且命令模块不互引（ADR 37）；
4. DEFAULT_SETTINGS 单一权威源：代码中字面量读写的配置键均须登记（ADR 29）；
5. 基础设施集中收敛：core/db 不依赖 ssh_store；icacls 仅在 file_backup；CREATE_NO_WINDOW 收敛（ADR 34）；
6. 凭据与运行期文件不入安装包：packaging/build.py::EXCLUDE_NAMES 完整覆盖（ADR 24 / 28）；
7. UI 面板契约：插件面板必实现 auto_refresh/refresh_theme；含 tk.Text/Canvas 的面板必实现 refresh_theme；
   禁止新增手写 _drain 循环（统一用 QueueDrainer，ADR 36 / 38）；
8. CLI 解析器契约：禁止 dest="command" 覆盖命令 ID、所有叶子命令具备唯一 command 与 callable func。
"""
import argparse
import ast
import importlib.util
import os
import pathlib
import unittest

import cli
from core.config import DEFAULT_SETTINGS

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_packaging_build():
    """按文件路径加载 packaging/build.py。

    不能用 ``from packaging import build``：仓库根的 ``packaging/`` 没有
    ``__init__.py``，装了 pip 版 packaging 的机器会命中 site-packages 的同名包，
    表现为「本机必红、CI 假绿」。
    """
    path = ROOT / "packaging" / "build.py"
    spec = importlib.util.spec_from_file_location("phpvm_packaging_build", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _iter_py(rel_dir: str) -> list[pathlib.Path]:
    base = ROOT / rel_dir
    if not base.exists():
        return []
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _mod_name(path: pathlib.Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_imports(path: pathlib.Path, mod: str, known: set[str]) -> set[str]:
    """提取文件内所有顶层与函数内延迟导入的目标模块（解析相对导入）。"""
    tree = ast.parse(path.read_text("utf-8"), filename=str(path))
    is_pkg = path.name == "__init__.py"
    pkg_parts = mod.split(".") if is_pkg else mod.split(".")[:-1]
    targets: set[str] = set()

    def _add(candidate: str) -> None:
        if candidate in known:
            targets.add(candidate)
            return
        # 例如 `from core.plugins import discovery` 导入子模块
        parts = candidate.split(".")
        while len(parts) > 1:
            parts.pop()
            parent = ".".join(parts)
            if parent in known:
                targets.add(parent)
                return

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                up = node.level - 1
                base_parts = pkg_parts[: len(pkg_parts) - up] if up else list(pkg_parts)
                base = ".".join(base_parts + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            if base:
                for alias in node.names:
                    if alias.name == "*":
                        _add(base)
                        continue
                    sub = f"{base}.{alias.name}"
                    if sub in known:
                        targets.add(sub)
                    else:
                        _add(base)
    targets.discard(mod)
    return targets


def _find_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan 强连通分量：返回所有节点数 > 1 的循环集合。"""
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    cycles: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(graph.get(v, ())):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            scc: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1:
                cycles.append(sorted(scc))

    for node in sorted(graph):
        if node not in indices:
            strongconnect(node)
    return cycles


class LayerBoundaryTest(unittest.TestCase):
    def test_core_and_cli_never_import_ui_or_tkinter(self):
        """core/、cli.py、cli_app/ 在顶层与函数内都禁止导入 ui 或 tkinter。"""
        files = _iter_py("core") + _iter_py("cli_app") + [ROOT / "cli.py"]
        violations: list[str] = []
        for path in files:
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            rel = path.relative_to(ROOT).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in ("ui", "tkinter", "_tkinter"):
                            violations.append(f"{rel}:{node.lineno} import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    top = (node.module or "").split(".")[0]
                    if top in ("ui", "tkinter", "_tkinter"):
                        violations.append(f"{rel}:{node.lineno} from {node.module}")
        self.assertEqual(violations, [], f"禁止跨层导入 GUI：{violations}")

    def test_paramiko_only_lazy_imported_in_ssh_manager(self):
        """paramiko 绝不可在模块顶层导入，且只允许在 core/ssh_manager.py 内延迟导入。"""
        files = _iter_py("core") + _iter_py("ui") + _iter_py("cli_app") + [
            ROOT / "cli.py", ROOT / "main.py",
        ]
        violations: list[str] = []
        for path in files:
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            rel = path.relative_to(ROOT).as_posix()
            # 顶层语句禁止 import paramiko
            for node in tree.body:
                if isinstance(node, ast.Import) and any(
                    a.name.split(".")[0] == "paramiko" for a in node.names
                ):
                    violations.append(f"{rel}:{node.lineno} top-level import paramiko")
                elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "paramiko":
                    violations.append(f"{rel}:{node.lineno} top-level from paramiko")
            # 全文只有 core/ssh_manager.py 允许导入 paramiko
            if rel != "core/ssh_manager.py":
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import) and any(
                        a.name.split(".")[0] == "paramiko" for a in node.names
                    ):
                        violations.append(f"{rel}:{node.lineno} forbidden import paramiko")
                    elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "paramiko":
                        violations.append(f"{rel}:{node.lineno} forbidden from paramiko")
        self.assertEqual(violations, [], f"paramiko 导入违规（ADR 23）：{violations}")


class DependencyDagTest(unittest.TestCase):
    def test_core_dependency_graph_is_a_dag(self):
        """core/ 全量依赖图（顶层 + 函数内延迟导入）必须为严格无环 DAG（ADR 35）。"""
        files = _iter_py("core")
        mods = {_mod_name(p): p for p in files}
        known = set(mods)
        graph = {m: _resolve_imports(p, m, known) for m, p in mods.items()}
        cycles = _find_cycles(graph)
        self.assertEqual(cycles, [], f"core/ 出现循环依赖：{cycles}")

    def test_cli_app_is_strict_hub_and_spoke_dag(self):
        """cli_app/ 无循环依赖，且领域命令模块 cmd_* 彼此不得横向互引（ADR 37）。"""
        files = _iter_py("cli_app") + [ROOT / "cli.py"]
        mods = {_mod_name(p): p for p in files}
        known = set(mods)
        graph = {m: _resolve_imports(p, m, known) for m, p in mods.items()}
        self.assertEqual(_find_cycles(graph), [], "cli_app/ 出现循环依赖")
        lateral = [
            f"{m} -> {dep}"
            for m, deps in graph.items()
            if m.startswith("cli_app.cmd_")
            for dep in sorted(deps)
            if dep.startswith("cli_app.cmd_")
        ]
        self.assertEqual(lateral, [], f"CLI 领域模块禁止横向互引：{lateral}")


class ConfigAndInfraSsotTest(unittest.TestCase):
    def test_all_literal_settings_keys_registered_in_default_settings(self):
        """代码中字面量读写的 settings 键必须在 DEFAULT_SETTINGS 登记（ADR 29）。"""
        files = _iter_py("core") + _iter_py("ui") + _iter_py("cli_app") + [
            ROOT / "cli.py", ROOT / "main.py",
        ]
        missing: list[str] = []
        for path in files:
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            rel = path.relative_to(ROOT).as_posix()
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("get_setting", "set_setting")
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    key = node.args[0].value
                    if key not in DEFAULT_SETTINGS:
                        missing.append(f"{rel}:{node.lineno} -> {key!r}")
        self.assertEqual(
            missing, [],
            f"发现未在 core/config.py::DEFAULT_SETTINGS 登记的设置键：{missing}",
        )

    def test_infrastructure_single_source_of_truth(self):
        """基础设施单一权威源守卫（ADR 34 / ADR 31）。"""
        # 1. core/db/* 禁止依赖 ssh_store（凭据存储严格隔离）；
        #    仅允许 mysql_cli.py 复用 ssh_manager.open_tunnel 建可选 SSH 隧道
        db_violations: list[str] = []
        for path in _iter_py("core/db"):
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text("utf-8")
            if "ssh_store" in text:
                db_violations.append(rel)
            elif "ssh_manager" in text and rel != "core/db/mysql_cli.py":
                db_violations.append(rel)
        self.assertEqual(db_violations, [], f"core/db 禁止跨领域依赖 SSH 模块：{db_violations}")

        # 2. icacls 命令调用只允许在 core/file_backup.py 出现（忽略纯文档字符串）
        icacls_files: list[str] = []
        for path in (_iter_py("core") + _iter_py("ui") + _iter_py("cli_app")):
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            doc_nodes = set()
            for n in ast.walk(tree):
                if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    if (n.body and isinstance(n.body[0], ast.Expr)
                            and isinstance(n.body[0].value, ast.Constant)
                            and isinstance(n.body[0].value.value, str)):
                        doc_nodes.add(n.body[0].value)
            for n in ast.walk(tree):
                if (isinstance(n, ast.Constant) and isinstance(n.value, str)
                        and n not in doc_nodes and "icacls" in n.value.lower()):
                    icacls_files.append(path.relative_to(ROOT).as_posix())
                    break
        self.assertEqual(icacls_files, ["core/file_backup.py"],
                         f"icacls 权限收紧只允许收敛在 core/file_backup.py：{icacls_files}")

        # 3. CREATE_NO_WINDOW / 0x08000000 只允许在 process_utils.py 与 file_backup.py
        allowed_no_win = {"core/process_utils.py", "core/file_backup.py"}
        no_win_violations: list[str] = []
        for path in _iter_py("core") + _iter_py("ui") + _iter_py("cli_app") + [ROOT / "main.py"]:
            rel = path.relative_to(ROOT).as_posix()
            if rel in allowed_no_win:
                continue
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "CREATE_NO_WINDOW":
                    no_win_violations.append(f"{rel}:{node.lineno} CREATE_NO_WINDOW")
                elif isinstance(node, ast.Constant) and node.value == 0x08000000:
                    no_win_violations.append(f"{rel}:{node.lineno} 0x08000000")
        self.assertEqual(
            no_win_violations, [],
            f"隐藏窗口标志必须统一调用 process_utils.no_window_flags()：{no_win_violations}",
        )

    def test_secret_and_runtime_files_excluded_from_packaging(self):
        """安装包排除清单必须覆盖全部凭据与运行期状态文件（ADR 24 / 28）。"""
        pkg_build = _load_packaging_build()

        required = {
            "config.json",
            "ssh_hosts.json",
            "ssh_hosts.json.bak",
            "ssh_known_hosts",
            "db_connections.json",
            "db_connections.json.bak",
            "db_audit",
            "recover_history.json",
            "crash_watchdog.json",
            "crash_watchdog.lock",
            "run_log.log",
        }
        missing = sorted(required - set(pkg_build.EXCLUDE_NAMES))
        self.assertEqual(missing, [], f"packaging/build.py::EXCLUDE_NAMES 遗漏：{missing}")


class UiContractTest(unittest.TestCase):
    def test_plugin_panels_implement_auto_refresh_and_refresh_theme(self):
        """所有 ui/plugins/*_panel.py 面板类必须实现 auto_refresh() 与 refresh_theme()。"""
        missing: list[str] = []
        for path in _iter_py("ui/plugins"):
            if not path.name.endswith("_panel.py"):
                continue
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            rel = path.relative_to(ROOT).as_posix()
            panel_classes = [
                n for n in tree.body
                if isinstance(n, ast.ClassDef) and n.name.endswith("Panel")
            ]
            self.assertTrue(panel_classes, f"{rel} 缺少 *Panel 类")
            for cls in panel_classes:
                methods = {m.name for m in cls.body if isinstance(m, ast.FunctionDef)}
                for req in ("auto_refresh", "refresh_theme"):
                    if req not in methods:
                        missing.append(f"{rel}:{cls.name}.{req}")
        self.assertEqual(missing, [], f"插件面板缺少框架必需钩子：{missing}")

    def test_panels_with_raw_tk_text_or_canvas_implement_refresh_theme(self):
        """使用 tk.Text / tk.Canvas 的面板必须实现 refresh_theme() 防止暗色主题漏色。"""
        missing: list[str] = []
        # 面板及其拆出的 mixin（php_panel_*.py / main_window_*.py）同样受约束：
        # 拆分后 Text/Canvas 可能落在 mixin 里，只看 *_panel.py 会留下漏洞
        paths = sorted(set((ROOT / "ui").glob("*_panel.py"))
                       | set((ROOT / "ui").glob("*panel*.py"))
                       | set((ROOT / "ui").glob("main_window*.py")))
        for path in paths:
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            rel = path.relative_to(ROOT).as_posix()
            for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)
                        and n.name.endswith(("Panel", "Mixin", "MainWindow"))]:
                uses_raw = False
                for node in ast.walk(cls):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "tk"
                        and node.func.attr in ("Text", "Canvas")
                    ):
                        uses_raw = True
                        break
                methods = {m.name for m in cls.body if isinstance(m, ast.FunctionDef)}
                if uses_raw and "refresh_theme" not in methods:
                    missing.append(f"{rel}:{cls.name}")
        self.assertEqual(missing, [], f"含 tk.Text/Canvas 的面板缺少 refresh_theme()：{missing}")

    def test_no_hand_rolled_drain_loops_in_ui(self):
        """UI 层禁止再手写超过 3 行的 _drain/_drain_ui/_drain_tray 循环（须用 QueueDrainer，ADR 36/38）。"""
        violations: list[str] = []
        for path in _iter_py("ui"):
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
            rel = path.relative_to(ROOT).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name in ("_drain", "_drain_ui", "_drain_tray"):
                    length = (node.end_lineno or node.lineno) - node.lineno + 1
                    if length > 3:
                        violations.append(f"{rel}:{node.lineno} {node.name} ({length}L)")
        self.assertEqual(violations, [], f"发现手写 drain 循环，请使用 window_utils.QueueDrainer：{violations}")


class CliContractTest(unittest.TestCase):
    def test_cli_parser_invariants(self):
        """所有 CLI 叶子命令必须有唯一 command ID、callable func，且禁止 option 使用 dest='command'。"""
        parser = cli.build_parser()
        seen_commands: dict[str, str] = {}
        clobbers: list[str] = []
        missing_defaults: list[str] = []
        duplicates: list[str] = []

        def walk(p: argparse.ArgumentParser, trail: str) -> None:
            has_sub = False
            for act in p._actions:  # noqa: SLF001
                if act.dest == "command" and (act.option_strings or act.dest):
                    clobbers.append(f"{trail}: {act.option_strings or act.metavar}")
                if isinstance(act, argparse._SubParsersAction):  # noqa: SLF001
                    has_sub = True
                    for name, sub in act.choices.items():
                        walk(sub, f"{trail} {name}".strip())
            if not has_sub:
                func = p.get_default("func")
                cmd = p.get_default("command")
                if not callable(func) or not isinstance(cmd, str) or not cmd:
                    missing_defaults.append(f"{trail}: func={func!r}, command={cmd!r}")
                elif cmd in seen_commands:
                    duplicates.append(f"{cmd!r} ({seen_commands[cmd]} vs {trail})")
                else:
                    seen_commands[cmd] = trail

        walk(parser, "phpvm")
        self.assertEqual(clobbers, [], f"存在会覆盖 Result.command 的参数 dest='command'：{clobbers}")
        self.assertEqual(missing_defaults, [], f"叶子命令缺少 func/command：{missing_defaults}")
        self.assertEqual(duplicates, [], f"重复的命令 ID：{duplicates}")
        self.assertGreaterEqual(len(seen_commands), 100)


if __name__ == "__main__":
    unittest.main()
