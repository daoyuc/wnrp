# -*- coding: utf-8 -*-
"""「下载 PHP 版本」对话框的更新内容区：选中可更新版本 → 展示「已装 → 最新」累计变更。

联网全部 mock；无显示环境（CI / Linux 无 X）自动跳过。
"""
import time
import unittest
from unittest import mock

from core import php_changelog as pc
from core.php_downloader import PhpPackage, SeriesCandidate
from tests import tk_support

load_tests = tk_support.load_module_in_fresh_interpreter(
    "tests.test_download_dialog_notes")

try:
    import tkinter as tk

    from ui import download_dialog as dd
    _IMPORT_ERR = ""
except ImportError as e:  # pragma: no cover - 仅「无 tkinter」才跳过；其它导入错误必须失败
    _IMPORT_ERR = str(e)
    dd = None  # type: ignore[assignment]


def _cand(series, version):
    pkg = PhpPackage(version=version, series=series, arch="x64", ts_mode="nts",
                     compiler="vs16", url="http://x/y.zip", size="30MB",
                     sha256="", source="releases")
    return SeriesCandidate(series=series, version=version,
                           packages={("nts", "x64"): pkg})


def _notes(version, items):
    return pc.ReleaseNotes(version=version, date="2026-01-01",
                           sections=[("Core", items)])


@unittest.skipUnless(dd is not None and tk_support.has_display(),
                     "无可用 Tk 显示环境")
class DownloadDialogNotesTest(unittest.TestCase):
    def setUp(self):
        # 生命周期统一走 tests/tk_support.py：先注册 GC 暂停（后执行恢复），
        # 再注册 root 销毁（LIFO：先销毁窗口，最后才恢复 GC）
        gc_ctx = tk_support.gc_paused()
        gc_ctx.__enter__()
        self.addCleanup(gc_ctx.__exit__, None, None, None)
        try:
            self.root = tk_support.new_root()
        except tk.TclError as e:  # pragma: no cover
            self.skipTest(str(e))
        self.addCleanup(self._destroy)
        self.php_mgr = mock.Mock()
        self.php_mgr.scan_versions.return_value = [
            mock.Mock(display="8.2.4"), ]
        self.php_mgr.scan_versions.return_value[0].name = "php82"
        # 注意：worker 线程里跑的 fake 不能闭包捕获 self（测试实例）——
        # 否则线程成了测试实例（连带对话框 / Tk 变量）的最后持有者，
        # 在非主线程析构 Tk 对象会触发 Tcl_AsyncDelete 崩溃
        cands = [_cand("8.4", "8.4.28"), _cand("8.2", "8.2.30")]
        calls = []
        self.calls = calls

        def fake_notes(series, base, latest, timeout=25):
            calls.append((series, base, latest))
            if series == "8.2":
                return [_notes("8.2.30", ["fix b (CVE-2025-1234)"]),
                        _notes("8.2.29", ["fix a"])]
            return [_notes("8.4.28", ["new stuff"])]

        for k, v in {"build_candidates": lambda include_legacy=True: cands,
                     "notes_for_upgrade": fake_notes}.items():
            p = mock.patch.object(dd, k, v)
            p.start()
            self.addCleanup(p.stop)
        cfg = mock.Mock()
        cfg.ports = {}
        cfg.get_setting.return_value = None
        with mock.patch.object(dd, "default_port_for", return_value=9082):
            self.dlg = dd.DownloadDialog(self.root, self.php_mgr, cfg)
        self._pump(lambda: self.dlg._selected is not None)

    def _destroy(self):
        # 对话框的 _poll 用裸 after 续排：tk_support.destroy_root 先撤挂起定时器
        try:
            tk_support.destroy_root(self.root)
        finally:
            self.dlg = None

    def _pump(self, cond, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            self.root.update()
            if cond():
                return True
            time.sleep(0.02)
        return cond()

    def _text(self):
        return self.dlg._notes.get("1.0", "end")

    def test_update_candidate_selected_by_default_and_shows_range(self):
        self.assertEqual(self.dlg._selected.series, "8.2")
        self.assertTrue(self._pump(lambda: "8.2.29" in self._text()))
        self.assertIn("8.2.30", self._text())
        self.assertIn("fix b", self._text())
        summary = self.dlg._notes_summary.cget("text")
        self.assertIn("8.2.4", summary)
        self.assertIn("8.2.30", summary)
        # 升级区间的基线是本机已装版本，目标是候选最新版
        self.assertIn(("8.2", "8.2.4", "8.2.30"), self.calls)

    def test_installed_column_and_update_hint(self):
        values = self.dlg._tree.item("8.2", "values")
        self.assertEqual(values[1], "8.2.4")
        self.assertIn("1", self.dlg._hint.cget("text"))

    def test_duplicate_select_event_does_not_refetch(self):
        self._pump(lambda: bool(self.calls))
        n = len(self.calls)
        self.dlg._on_select()
        self.dlg._on_select()
        self.assertEqual(len(self.calls), n)

    def test_switch_selection_discards_stale_result(self):
        self.dlg._tree.selection_set("8.4")
        self.dlg._on_select()
        self.assertTrue(self._pump(lambda: "new stuff" in self._text()))
        self.assertNotIn("fix b", self._text())
        # 新装版本没有「已装」基线：只取目标版本自身
        self.assertIn(("8.4", None, "8.4.28"), self.calls)

    def test_fetch_error_shows_hint_and_keeps_changelog_button(self):
        with mock.patch.object(dd, "notes_for_upgrade", side_effect=OSError("down")):
            self.dlg._notes_key = None
            self.dlg._tree.selection_set("8.4")
            self.dlg._on_select()
            self._pump(lambda: "down" in self.dlg._notes_summary.cget("text"))
        self.assertIn("down", self.dlg._notes_summary.cget("text"))
        self.assertNotIn("disabled", self.dlg._btn_changelog.state())
        self.assertIsNone(self.dlg._notes_key, "失败不缓存，再次选中应能重试")


if __name__ == "__main__":
    unittest.main()
