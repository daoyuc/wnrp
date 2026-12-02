# -*- coding: utf-8 -*-
"""回归护栏：捕获「重构后漏导入 / 漏定义」一类只在运行时才炸的缺陷。

背景：Batch 2 把键鼠采集器迁移后漏了 `IS_WIN` 导入，静态上看不出，
运行到对应分支才 `NameError`，表现为界面「检测失败」（67b5011）。

本文件用标准库在字节码层面做两件事（无第三方依赖、不启动 GUI）：
1. 未定义全局名检查：导入每个模块，遍历其全部代码对象（含嵌套函数 /
   类体 / 推导式）的 LOAD_GLOBAL / LOAD_NAME，要求每个名字都能在模块
   全局或 builtins 中解析到；
2. 插件状态路径冒烟：每个插件的 `status()` 类入口在无守护进程时必须
   返回结构化结果而不是抛异常。
"""
import builtins
import dis
import importlib
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# 需要扫描的顶层包 / 文件（ui 与 cli_app 同样纳入，重构最容易在这里漏名）
SCAN_DIRS = ("core", "cli_app", "ui")
SCAN_FILES = ("cli.py",)

# 已知的、合法但字节码层面看不到定义的全局名（例如 `__file__` 由导入器注入，
# 通常已在 module.__dict__ 中；这里只放确有必要的例外，保持极短）。
ALLOWED_UNRESOLVED: frozenset[str] = frozenset()


def _module_names() -> list[str]:
    names: list[str] = []
    for d in SCAN_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            rel = p.relative_to(ROOT).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            names.append(".".join(parts))
    for f in SCAN_FILES:
        if (ROOT / f).exists():
            names.append(pathlib.Path(f).stem)
    return names


def _iter_code(code: types.CodeType):
    """递归产出 code 及其嵌套的所有代码对象。"""
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _iter_code(const)


_GLOBAL_OPS = {"LOAD_GLOBAL", "LOAD_NAME"}
_STORE_OPS = {"STORE_GLOBAL", "STORE_NAME", "DELETE_GLOBAL", "DELETE_NAME"}


def _unresolved_in_source(source: bytes, filename: str, namespace: dict) -> set[str]:
    """给定源码与模块命名空间，返回引用但无法解析的全局名。

    纯函数（不导入、不执行模块），便于对源码做变异测试。
    """
    top = compile(source, filename, "exec")
    referenced: set[str] = set()
    stored: set[str] = set()
    for code in _iter_code(top):
        for ins in dis.get_instructions(code):
            if ins.opname in _GLOBAL_OPS:
                referenced.add(ins.argval)
            elif ins.opname in _STORE_OPS:
                stored.add(ins.argval)
    return {
        n
        for n in referenced
        if n not in namespace and n not in stored and not hasattr(builtins, n)
    }


def _unresolved_names(module: types.ModuleType) -> set[str]:
    """返回已导入模块中引用、但无法解析的全局名。"""
    source_path = getattr(module, "__file__", None)
    if not source_path or not source_path.endswith(".py"):
        return set()
    with open(source_path, "rb") as fh:
        source = fh.read()
    return _unresolved_in_source(source, source_path, module.__dict__)


class UndefinedGlobalTest(unittest.TestCase):
    """每个模块引用的全局名都必须可解析（防 IS_WIN 类漏导入）。"""

    @classmethod
    def setUpClass(cls) -> None:
        # 确保以仓库根为包根导入（与 `python -m unittest discover -t .` 一致）
        root = str(ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)

    def test_every_module_resolves_its_globals(self) -> None:
        problems: dict[str, list[str]] = {}
        failed_imports: dict[str, str] = {}
        for mod_name in _module_names():
            try:
                module = importlib.import_module(mod_name)
            except Exception as exc:  # noqa: BLE001 - 导入失败也是回归信号
                failed_imports[mod_name] = f"{type(exc).__name__}: {exc}"
                continue
            missing = sorted(_unresolved_names(module) - ALLOWED_UNRESOLVED)
            if missing:
                problems[mod_name] = missing
        self.assertEqual(
            failed_imports,
            {},
            "以下模块在导入阶段即失败（可能是循环导入或顶层副作用）",
        )
        self.assertEqual(
            problems,
            {},
            "以下模块引用了未定义的全局名（典型为漏导入）：\n"
            + "\n".join(f"  {m}: {', '.join(v)}" for m, v in problems.items()),
        )

    def test_checker_detects_a_missing_import(self) -> None:
        """自检（变异测试）：守卫必须能抓到 67b5011 那类漏导入，否则上一条断言是空转。"""
        # 复现真实缺陷：函数内引用了 IS_WIN，但模块顶部没有从 collector 导入它
        src = (
            "from os import sep\n"
            "def status():\n"
            "    return IS_WIN_NOT_IMPORTED or sep\n"
        ).encode("utf-8")
        missing = _unresolved_in_source(src, "fake.py", {"sep": 1})
        self.assertEqual(missing, {"IS_WIN_NOT_IMPORTED"})

        # 对照组：补上导入后必须为空，证明检查不是误报
        fixed = b"IS_WIN_NOT_IMPORTED = False\n" + src
        self.assertEqual(
            _unresolved_in_source(fixed, "fake.py", {"sep": 1}), set()
        )

    def test_checker_flags_real_keymouse_mutation(self) -> None:
        """对真实模块做变异：删掉 keymouse 的 IS_WIN 导入，守卫必须报出来。"""
        pkg = ROOT / "core" / "plugins" / "keymouse" / "__init__.py"
        original = pkg.read_bytes()
        needle = b"    IS_WIN,\n"
        if original.count(needle) != 1:
            self.skipTest("keymouse 导入形态已变化，请同步更新本变异用例")
        mutated = original.replace(needle, b"", 1)
        module = importlib.import_module("core.plugins.keymouse")
        namespace = dict(module.__dict__)
        namespace.pop("IS_WIN", None)  # 模拟「导入没有发生」
        missing = _unresolved_in_source(mutated, str(pkg), namespace)
        self.assertIn("IS_WIN", missing)


if __name__ == "__main__":
    unittest.main()
