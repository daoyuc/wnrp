# -*- coding: utf-8 -*-
"""UI 稳定性修复与 UX 优化单元测试。"""
import queue
import tkinter as tk
from tkinter import ttk
import unittest
from unittest import mock

from core import i18n as _i18n
from tests import tk_support

load_tests = tk_support.load_module_in_fresh_interpreter("tests.test_ui_ux_fixes")


class _TkBase(unittest.TestCase):
    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(_i18n.set_language, self._lang)
        if not tk_support.has_display():
            self.skipTest("no display")
        try:
            self.root = tk_support.new_root()
        except Exception:  # noqa: BLE001
            self.skipTest("no display")
        self.addCleanup(tk_support.destroy_root, self.root)


class BindContextMenuTest(_TkBase):
    """跨平台右键绑定覆盖 Button-3 / Button-2 / Control-Button-1。"""

    def test_binds_all_three_sequences(self):
        from ui.window_utils import bind_context_menu

        tree = ttk.Treeview(self.root)
        called = []
        bind_context_menu(tree, lambda e: called.append(e))
        for seq in ("<Button-3>", "<Button-2>", "<Control-Button-1>"):
            self.assertTrue(tree.bind(seq), f"missing binding for {seq}")


class SideNavDotCanvasTest(_TkBase):
    """侧栏状态圆点直接画在 Canvas 上（圆点形状 + 调色板角色色，不露方块底色）。"""

    def test_state_dot_is_drawn_as_role_colored_canvas_oval(self):
        from ui import theme
        from ui.nav import DOT_SIZE, SideNav

        nav = SideNav(self.root)
        nav.pack(fill="both", expand=True)
        self.addCleanup(nav.destroy)
        page = ttk.Frame(nav.content)
        nav.add(page, text="PHP", key="php", group="service")
        nav.set_state("php", "on")
        self.root.update()
        items = nav.canvas.find_withtag("dot:php")
        self.assertEqual(len(items), 1, "开启状态应画出一个圆点")
        dot = items[0]
        self.assertEqual(nav.canvas.type(dot), "oval")
        self.assertEqual(nav.canvas.itemcget(dot, "fill"), theme.OK)
        x1, y1, x2, y2 = nav.canvas.coords(dot)
        self.assertAlmostEqual(x2 - x1, 2 * (DOT_SIZE / 2 - 0.5), delta=1)
        self.assertAlmostEqual(y2 - y1, x2 - x1, delta=1)


class ScrolledFrameDynamicWheelTest(_TkBase):
    """ScrolledFrame 动态子控件滚轮分发，且不抢占嵌套 Text / Treeview。"""

    def test_dynamic_child_targets_canvas_and_nested_text_is_skipped(self):
        from ui.layout import _find_scroll_target, scrolled_frame

        sc = scrolled_frame(self.root)
        dyn_label = ttk.Label(sc.content, text="dynamic")
        dyn_label.pack()
        nested_text = tk.Text(sc.content, height=3)
        nested_text.pack()

        ev_label = type("E", (), {"widget": dyn_label})()
        ev_text = type("E", (), {"widget": nested_text})()
        self.assertIs(_find_scroll_target(self.root, ev_label), sc.canvas)
        self.assertIsNone(_find_scroll_target(self.root, ev_text))


class RowEditDialogScrollableLayoutTest(_TkBase):
    """row_edit_dialog 支持大量字段、可缩放且包含滚动容器。"""

    def test_many_fields_uses_scroll_canvas_and_resizable(self):
        from ui.db_panel import row_edit_dialog
        from ui.layout import ScrollCanvas

        fields = [
            {"name": f"col_{i}", "type": "VARCHAR", "pk": i == 0, "value": f"v{i}"}
            for i in range(30)
        ]
        seen = {}

        def _walk(node):
            out = []
            for ch in node.winfo_children():
                out.append(ch)
                out.extend(_walk(ch))
            return out

        def fake_wait(win, *_a, **_k):
            widgets = _walk(win)
            seen["resizable"] = win.resizable()
            seen["has_scroll_canvas"] = any(isinstance(w, ScrollCanvas) for w in widgets)
            seen["entry_count"] = sum(1 for w in widgets if isinstance(w, ttk.Entry))
            for b in widgets:
                if isinstance(b, ttk.Button) and str(b.cget("text")) == "取消":
                    b.invoke()
                    return

        with mock.patch.object(tk.Toplevel, "grab_set", lambda _self: None), \
                mock.patch.object(tk.Toplevel, "wait_window", autospec=True,
                                  side_effect=fake_wait):
            res = row_edit_dialog(self.root, table="big_table", fields=fields)

        self.assertIsNone(res)
        self.assertEqual(seen["resizable"], (True, True))
        self.assertTrue(seen["has_scroll_canvas"])
        self.assertEqual(seen["entry_count"], 30)


class CrashQueueSingleDrainerTest(_TkBase):
    """MonitorMixin 崩溃队列使用单一 QueueDrainer，重复 _poll_crash 不泄漏定时器。"""

    def test_repeated_poll_crash_keeps_single_drainer(self):
        from ui.main_window_monitor import MonitorMixin
        from ui.window_utils import QueueDrainer

        class _Host(MonitorMixin):
            def __init__(self, root):
                self._root = root
                self._crash_queue = queue.Queue()
                self.health = mock.MagicMock()
                self.health.poll_new_crashes.return_value = []
                self.logs = []
                self._crash_drainer = QueueDrainer(
                    root, self._crash_queue, self._on_crash_item,
                    active_ms=120, idle_ms=400, use_mapped=False,
                )

            def set_log(self, msg, level="info"):
                self.logs.append((msg, level))

        host = _Host(self.root)
        host._start_crash_drain()
        first_id = host._crash_drainer._after_id
        self.assertTrue(host._crash_drainer.active)
        self.assertIsNotNone(first_id)

        # 多次触发 _poll_crash / _check_crash_startup 都不应另起新循环
        with mock.patch("ui.main_window_monitor.threading.Thread") as th_cls:
            host._poll_crash()
            host._poll_crash()
            host._check_crash_startup()
            self.assertEqual(th_cls.call_count, 3)

        self.assertEqual(host._crash_drainer._after_id, first_id)
        host._crash_drainer.stop()


class GlobalShortcutGuardTest(_TkBase):
    """全局快捷键在模态弹窗 / 其它顶层窗口聚焦时让位，且无刷新方法时不写进行中。"""

    def _make_host(self, page):
        from ui.main_window_nav import NavMixin

        class _Nav:
            def __init__(self, p):
                self._p = p
                self.selected = []

            def current_page(self):
                return self._p

            def select_key(self, key):
                self.selected.append(key)
                return key in ("overview", "nginx", "settings")

        class _Win(NavMixin):
            def __init__(self, root, p):
                self._root = root
                self.nav = _Nav(p)
                self.logs = []
                self._grab = None
                self._focus = None

            def grab_current(self):
                return self._grab

            def focus_get(self):
                return self._focus

            def set_log(self, msg, level="info"):
                self.logs.append((msg, level))

        return _Win(self.root, page)

    def test_modal_grab_blocks_refresh_goto_and_search(self):
        entry = ttk.Entry(self.root)
        page = type("P", (), {"refresh": mock.MagicMock(), "_search_entry": entry})()
        win = self._make_host(page)
        win._grab = tk.Toplevel(self.root)
        self.addCleanup(win._grab.destroy)

        win._shortcut_refresh()
        win._shortcut_goto("nginx")
        win._shortcut_search()

        page.refresh.assert_not_called()
        self.assertEqual(win.nav.selected, [])
        self.assertEqual(win.logs, [])

    def test_other_toplevel_focus_blocks_shortcuts(self):
        page = type("P", (), {"refresh": mock.MagicMock()})()
        win = self._make_host(page)
        other = tk.Toplevel(self.root)
        self.addCleanup(other.destroy)
        other_entry = ttk.Entry(other)
        win._focus = other_entry

        win._shortcut_refresh()
        win._shortcut_goto("settings")

        page.refresh.assert_not_called()
        self.assertEqual(win.nav.selected, [])

    def test_refresh_does_not_log_in_progress_when_page_has_no_refresh(self):
        page = type("StaticPage", (), {})()
        win = self._make_host(page)
        win._shortcut_refresh()
        self.assertEqual(win.logs, [])

    def test_search_shortcut_focuses_panel_entry(self):
        entry = ttk.Entry(self.root)
        entry.pack()
        page = type("P", (), {"_filter_entry": entry})()
        win = self._make_host(page)
        with mock.patch.object(entry, "focus_set") as focus_mock:
            res = win._shortcut_search()
        self.assertEqual(res, "break")
        focus_mock.assert_called_once()


class UpdateBannerPollGuardTest(_TkBase):
    """UpdateBanner._poll 在主窗口销毁后不得调用 on_found。"""

    def test_destroyed_master_skips_on_found(self):
        from ui.update_dialog import UpdateBanner

        win = tk.Toplevel(self.root)
        called = []
        cfg = mock.MagicMock()
        cfg.get_setting.return_value = ""
        banner = UpdateBanner(win, cfg, lambda rel: called.append(rel))
        banner._queue.put(type("Rel", (), {"version": "99.0.0"})())
        win.destroy()
        banner._poll()
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
