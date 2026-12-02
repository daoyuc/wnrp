# -*- coding: utf-8 -*-
"""插件冒烟：每个内置插件的声明与入口在导入 / 无守护进程时都必须可用。

覆盖 67b5011 那类回归（键鼠统计「检测失败」）：
- 框架层：discover() 不得静默丢插件；MANIFEST 字段自洽；
- 声明层：面板类、后台拉起函数、守护脚本路径都能解析；
- 行为层：keymouse.status() / stats.summary() 在空库、无守护进程时返回结构化结果。

所有读写都隔离到临时数据目录（patch core.app_paths._data_dir），不碰用户真实数据。
不启动守护进程、不装钩子、不起线程。
"""
import importlib
import os
import shutil
import tempfile
import unittest
from unittest import mock

from core import app_paths
from core.plugins import discovery
from tests.fakes import FakeConfig

ROOT = app_paths.package_dir()


def _tk_available() -> bool:
    try:
        importlib.import_module("tkinter")
        return True
    except Exception:  # noqa: BLE001
        return False


class PluginManifestSmokeTest(unittest.TestCase):
    """框架 + 声明层：不实例化任何 UI，只验证可解析与契约形状。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.specs = discovery.discover(refresh=True)

    def test_discovers_every_builtin_plugin_package(self) -> None:
        """目录里每个带 __init__.py 的插件子包都必须被发现（否则是静默丢失）。"""
        base = os.path.join(ROOT, "core", "plugins")
        expected = {
            name
            for name in os.listdir(base)
            if os.path.isfile(os.path.join(base, name, "__init__.py"))
            and not name.startswith("_")
            and name != "__pycache__"
        }
        found = {spec.key for spec in self.specs}
        self.assertTrue(expected, "未找到任何插件子包，目录结构异常")
        self.assertEqual(
            expected - found, set(),
            "以下插件目录存在但未被 discover() 发现（MANIFEST 缺失或导入失败）",
        )

    def test_manifest_fields_are_self_consistent(self) -> None:
        for spec in self.specs:
            with self.subTest(plugin=spec.key):
                self.assertTrue(spec.key and spec.key.isidentifier(), spec.key)
                self.assertTrue(spec.name, "name 不得为空")
                self.assertTrue(spec.platforms, "platforms 不得为空")
                self.assertEqual(
                    spec.panel is not None, bool(spec.panel_module),
                    "panel 与 panel_module 不一致",
                )
                if spec.ensure_background:
                    self.assertEqual(len(spec.ensure_background), 2)

    def test_declared_background_callables_resolve(self) -> None:
        for spec in self.specs:
            if not spec.ensure_background:
                continue
            mod_name, func_name = spec.ensure_background
            with self.subTest(plugin=spec.key):
                mod = importlib.import_module(mod_name)
                self.assertTrue(callable(getattr(mod, func_name, None)),
                                f"{mod_name}.{func_name} 不可调用")

    def test_declared_daemon_scripts_exist(self) -> None:
        for spec in self.specs:
            if not spec.daemon_script:
                continue
            with self.subTest(plugin=spec.key):
                self.assertTrue(
                    os.path.isfile(os.path.join(ROOT, spec.daemon_script)),
                    f"守护脚本缺失：{spec.daemon_script}",
                )

    def test_declared_panel_classes_resolve_and_honor_contract(self) -> None:
        """面板类可导入且实现 auto_refresh / refresh_theme（不实例化）。"""
        if not _tk_available():
            self.skipTest("当前环境无 tkinter，跳过面板导入检查")
        for spec in self.specs:
            if not spec.panel:
                continue
            with self.subTest(plugin=spec.key):
                mod = importlib.import_module(spec.panel_module)
                cls = getattr(mod, spec.panel_class, None)
                self.assertIsNotNone(cls, f"{spec.panel_module} 缺少类 {spec.panel_class}")
                for method in ("auto_refresh", "refresh_theme"):
                    self.assertTrue(callable(getattr(cls, method, None)),
                                    f"{spec.panel_class} 缺少 {method}()")


class KeymousePluginSmokeTest(unittest.TestCase):
    """键鼠统计行为层：无守护进程、空库时的读路径必须返回结构化结果。"""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="phpvm-smoke-")
        self._patch = mock.patch.object(app_paths, "_data_dir", self._tmp)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_status_returns_structured_result_without_daemon(self) -> None:
        from core.plugins import keymouse

        result = keymouse.status(FakeConfig())
        self.assertEqual(result["key"], "keymouse")
        for field in ("name", "supported", "running", "paused", "pid",
                      "permission", "autostart", "retention_days", "db"):
            self.assertIn(field, result)
        self.assertFalse(result["running"], "测试环境不应检测到守护进程在运行")

    def test_summary_on_empty_store_does_not_raise(self) -> None:
        from core.plugins.keymouse import stats

        summary = stats.summary("today", 10)
        self.assertIsInstance(summary, dict)


if __name__ == "__main__":
    unittest.main()
