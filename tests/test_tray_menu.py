# -*- coding: utf-8 -*-
"""托盘动态菜单构建器单测（纯数据结构，无 Win32 / Tk 依赖，全平台可运行）。"""
import types
import unittest

from core.i18n import set_language, t
from ui.tray_menu import build_tray_menu


class _FakeNginx:
    def __init__(self, running=True, pids=(1234,)):
        self._state = (running, list(pids))

    def get_status(self):
        return self._state


class _FakePool:
    def __init__(self, instances):
        self.instances = instances

    def get_status_all(self):
        return None


class _FakePhpMgr:
    def __init__(self, versions):
        self.versions = versions


class TrayMenuBuilderTest(unittest.TestCase):
    def setUp(self):
        # 断言走 t()，避免测试进程 locale 为英文时找不到「停」「托盘」子串
        set_language("zh_CN")

    def test_builds_sections_and_respects_disabled_managers(self):
        calls = []
        php82 = types.SimpleNamespace(name="php82", display="8.2.1", port=9082, running=True, pid=4321)
        php83 = types.SimpleNamespace(name="php83", display="8.3.0", port=9083, running=False, pid=None)
        items = build_tray_menu(
            _FakeNginx(running=True, pids=[999]),
            None,
            None,
            _FakePhpMgr([php82, php83]),
            is_normal_window=True,
            on_all_services=lambda act: calls.append(("all", act)),
            on_withdraw=lambda: calls.append(("withdraw",)),
            on_action=lambda target, act, arg=None: calls.append((target, act, arg)),
        )
        labels = [it.get("label", "") for it in items if it.get("type") != "sep"]
        self.assertIn("Nginx", labels)
        self.assertTrue(any("php82" in lb and lb.startswith("● ") for lb in labels))
        self.assertTrue(any("php83" in lb and not lb.startswith("● ") for lb in labels))

        # 触发 Nginx 子菜单里的「停止」
        nginx_sub = next(it for it in items if it.get("label") == "Nginx")
        stop_item = next(x for x in nginx_sub["items"] if x.get("enabled") and x.get("cmd") and x.get("label") == t("停止"))
        stop_item["cmd"]()
        self.assertEqual(calls[-1], ("nginx", "stop", None))

    def test_multi_instance_redis_and_mysql(self):
        r1 = types.SimpleNamespace(name="6379", port=6379, running=True, pids=[101])
        m1 = types.SimpleNamespace(name="mysql8", port=3306, running=False, pids=[])
        items = build_tray_menu(
            _FakeNginx(running=False, pids=[]),
            _FakePool([r1]),
            _FakePool([m1]),
            _FakePhpMgr([]),
            is_normal_window=False,
            on_all_services=lambda act: None,
            on_withdraw=lambda: None,
            on_action=lambda target, act, arg=None: None,
        )
        sub_labels = [it["label"] for it in items if it.get("type") == "submenu"]
        self.assertEqual(sub_labels, ["Nginx", "Redis [6379]", "MySQL [mysql8]"])
        hide_item = next(it for it in items if it.get("type") == "item" and it.get("label") == t("隐藏到托盘"))
        self.assertFalse(hide_item["enabled"])


if __name__ == "__main__":
    unittest.main()
