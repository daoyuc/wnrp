# -*- coding: utf-8 -*-
"""四个只读巡检面板必须能构造出来。

回归：ScanTable 若在 ``self.shell = ScanTable(...)`` 赋值完成前调用
``panel.refresh()``，会 AttributeError，主窗口吞掉异常后右侧是空白页。
"""
import unittest

from tests import tk_support
from tests.fakes import FakeConfig

load_tests = tk_support.load_module_in_fresh_interpreter("tests.test_scan_panels")


@unittest.skipUnless(tk_support.has_display(), "无 Tk 显示环境")
class ScanPanelBuildTest(unittest.TestCase):
    def setUp(self):
        self.root = tk_support.new_root()

    def tearDown(self):
        tk_support.destroy_root(self.root)

    def _build(self, module_name, class_name):
        import importlib

        cls = getattr(importlib.import_module(module_name), class_name)
        panel = cls(self.root, FakeConfig(), lambda *_a, **_k: None)
        panel.pack(fill="both", expand=True)
        self.root.update_idletasks()
        self.assertTrue(panel.winfo_children(), f"{class_name} 构造后没有子控件")
        self.assertTrue(hasattr(panel, "shell"))
        self.assertTrue(panel.shell.tree.winfo_exists())
        return panel

    def test_front_dev_panel_builds(self):
        self._build("ui.plugins.front_dev_panel", "FrontDevPanel")

    def test_pwa_ready_panel_builds(self):
        self._build("ui.plugins.pwa_ready_panel", "PwaReadyPanel")

    def test_laravel_workers_panel_builds(self):
        self._build("ui.plugins.laravel_workers_panel", "LaravelWorkersPanel")

    def test_spa_pair_panel_builds(self):
        self._build("ui.plugins.spa_pair_panel", "SpaPairPanel")


if __name__ == "__main__":
    unittest.main()
