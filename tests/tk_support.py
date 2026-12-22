# -*- coding: utf-8 -*-
"""Tk 测试统一生命周期工具（测试专用，不属于产品代码）。

约定（来自历次真机崩溃，见 tests/test_download_dialog_notes.py 与
tests/test_main_window_smoke.py 的注释）：

1. ``has_display()`` **只判断环境，不创建窗口**：macOS 上第二个 Tcl 解释器
   可能直接 SIGSEGV，探测用的 root 会污染后续用例。
2. 对象成环（Tk 变量 ↔ 回调）时，循环 GC 若落在 worker 线程里会在非主线程
   析构 Tk 对象（``Tcl_AsyncDelete`` 崩溃）。``gc_paused()`` 在用例期间停 GC，
   收尾在主线程统一回收。
3. 销毁前先撤掉挂起的 ``after`` 定时器（用 ``tk.call``，不用 ``after_cancel``，
   后者在部分 Tk 版本下会与 destroy 互相打架，触发 ``can't delete Tcl command``）。
"""
import contextlib
import gc
import os
import subprocess
import sys
import unittest

try:
    import tkinter as tk
except Exception:  # noqa: BLE001 - 极简安装可能无 tkinter
    tk = None  # type: ignore[assignment]

_display_cache: bool | None = None


def has_display() -> bool:
    """是否具备可用的 Tk 显示环境（只做判断，绝不创建 root）。"""
    global _display_cache
    if _display_cache is not None:
        return _display_cache
    _display_cache = _probe_display()
    return _display_cache


def _probe_display() -> bool:
    if tk is None:
        return False
    if os.environ.get("PHPVM_SKIP_GUI") == "1":
        return False
    if sys.platform == "win32":
        return True
    if sys.platform == "darwin":
        # Aqua 依赖 GUI 会话（WindowServer）；纯 SSH 登录时保守跳过
        try:
            return subprocess.run(
                ["pgrep", "-qx", "WindowServer"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ).returncode == 0
        except OSError:  # pragma: no cover
            return False
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def new_root(withdraw: bool = True):
    """创建测试用 Tk root；失败时抛 ``tk.TclError`` 由调用方 skip。

    ``withdraw=False``：需要子控件真正 map（例如依赖 ``winfo_ismapped``）时使用。
    退到后台的 root 里子控件永远不会 map（见 tests/test_nav.py）。
    """
    root = tk.Tk()
    if withdraw:
        root.withdraw()
    return root


def cancel_pending_after(root) -> None:
    """撤销 root 上所有挂起的 ``after`` 回调（忽略已失效的 id）。"""
    try:
        for aid in root.tk.call("after", "info"):
            try:
                root.tk.call("after", "cancel", aid)
            except tk.TclError:
                pass
    except tk.TclError:
        pass


def destroy_root(root) -> None:
    """先撤挂起定时器，再销毁 root；窗口已被销毁时静默返回。"""
    if root is None:
        return
    cancel_pending_after(root)
    try:
        root.destroy()
    except tk.TclError:
        pass


def load_module_in_fresh_interpreter(module_name: str):
    """让 discover 在子进程里跑会创建 MainWindow / Tk 根的模块。

    macOS Aqua 下同一进程里先建过 Tk root，再创建第二个解释器（MainWindow
    本身就是 Tk()）可能直接 SIGSEGV，unittest discover 表现为退出码 139、
    后半段用例全部没跑。子进程保证这些模块面对的是干净的 Tcl 解释器。
    """

    class _FreshInterpreterModuleTest(unittest.TestCase):
        def test_module_in_fresh_interpreter(self):
            env = os.environ.copy()
            env["PHPVM_TK_CHILD"] = "1"
            env.setdefault("PYTHONFAULTHANDLER", "1")
            cwd = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            proc = None
            # Aqua 下偶发 SIGSEGV（-11 / 139）；子进程已隔离，崩溃后再跑一次即可区分真失败
            for _attempt in range(2):
                proc = subprocess.run(
                    [sys.executable, "-m", "unittest", module_name, "-q"],
                    env=env, cwd=cwd,
                )
                if proc.returncode == 0:
                    break
                if proc.returncode not in (-11, 139, -5, 133):
                    break
            self.assertEqual(proc.returncode, 0, module_name)

    def load_tests(loader, standard_tests, pattern):
        if os.environ.get("PHPVM_TK_CHILD") == "1":
            return standard_tests
        suite = unittest.TestSuite()
        suite.addTest(_FreshInterpreterModuleTest(
            "test_module_in_fresh_interpreter"))
        return suite

    return load_tests


@contextlib.contextmanager
def gc_paused():
    """用例期间停用自动 GC；退出时恢复原状态并在主线程显式回收一次。"""
    was_enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()
        gc.collect()
