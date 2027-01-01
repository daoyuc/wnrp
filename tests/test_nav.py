# -*- coding: utf-8 -*-
"""`ui/nav.SideNav` 的单元测试（无显示环境自动跳过）。

要点：
- 顺序 API 与 ``ttk.Notebook`` 子集对齐（``add/insert/tabs/index/select``），
  主窗口与冒烟测试才能平滑迁移；
- 切页只映射当前页（``_panel_visible()`` 依赖这个语义）；
- 分组行不是页面（点到分组不能把内容区清空）；
- ``restore`` 对失效 key 回落首页（模块被停用后不能出现空白内容区）；
- ``set_state`` 幂等（每 8 秒 tick 调用一次，状态不变不能重绘）。
"""
import sys
import types
import unittest

from tests import tk_support

load_tests = tk_support.load_module_in_fresh_interpreter("tests.test_nav")

try:
    import tkinter as tk
    from tkinter import ttk

    from core import modules
    from core.i18n import t
    from ui import theme
    from ui.nav import SideNav

    _TK_IMPORT_ERROR = ""
except ImportError as e:  # pragma: no cover - 仅「无 tkinter」才跳过；其它导入错误必须失败
    _TK_IMPORT_ERROR = str(e)
    SideNav = None  # type: ignore[assignment]


def _has_display() -> bool:
    """是否有可用 Tk 显示环境（统一走 tests/tk_support，只判断不建窗）。"""
    return SideNav is not None and tk_support.has_display()


@unittest.skipUnless(_has_display(), "无可用 Tk 显示环境（或未安装 tkinter）")
class SideNavTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 整个测试类共用一个 Tk 解释器：macOS + Tk 9 上同一进程反复 Tk()
        # / destroy 会 SIGSEGV（见 test_main_window_smoke._has_display 的说明）
        # 不能 withdraw()：退到后台的 root 里子控件永远不会 map，
        # winfo_ismapped() 恒为 0，就测不出「只有当前页被映射」这个关键语义
        cls.root = tk_support.new_root(withdraw=False)
        cls.root.geometry("900x600+40+40")
        theme.setup_style(cls.root)

    @classmethod
    def tearDownClass(cls):
        tk_support.destroy_root(cls.root)

    def setUp(self):
        self.root = type(self).root
        self.nav = SideNav(self.root)
        self.nav.pack(fill="both", expand=True)
        self.addCleanup(self.nav.destroy)
        self.pages = {}
        for key, group in (("php", "service"), ("redis", "service"),
                           ("vhost", "site"), ("log", "diag")):
            page = ttk.Frame(self.nav.content)
            self.pages[key] = page
            self.nav.add(page, text=key, key=key, group=group)

    def test_tabs_and_index_follow_registration_order(self):
        self.assertEqual([p for p in self.nav.tabs()],
                         [self.pages[k] for k in ("php", "redis", "vhost", "log")])
        self.assertEqual(self.nav.index(self.pages["vhost"]), 2)
        with self.assertRaises(ValueError):
            self.nav.index(ttk.Frame(self.root))

    def test_insert_places_page_at_position(self):
        page = ttk.Frame(self.nav.content)
        self.nav.insert(1, page, text="overview", key="overview", group="service")
        self.assertEqual(self.nav.index(page), 1)
        self.assertEqual([k for k in ("php",) if self.nav.index(self.pages["php"]) == 0], ["php"])

    def test_duplicate_key_is_rejected(self):
        with self.assertRaises(ValueError):
            self.nav.add(ttk.Frame(self.nav.content), text="dup", key="php")

    def test_select_shows_only_one_page_and_fires_once(self):
        events = []
        self.nav.bind("<<NavChanged>>", lambda e: events.append(self.nav.current_key()))
        self.nav.select(self.pages["vhost"])
        for _ in range(3):
            self.root.update()
        self.assertEqual(self.nav.current_key(), "vhost")
        mapped = [k for k, p in self.pages.items() if p.winfo_ismapped()]
        self.assertEqual(mapped, ["vhost"])
        self.assertEqual(events, ["vhost"], "同一次切页只能触发一次 <<NavChanged>>")

        # 重复选中当前页：不应再发事件（避免重复刷新面板）
        self.nav.select(self.pages["vhost"])
        for _ in range(3):
            self.root.update()
        self.assertEqual(events, ["vhost"])

    def test_select_by_index_and_key(self):
        self.nav.select(2)
        self.root.update()
        self.assertEqual(self.nav.current_key(), "vhost")
        self.assertTrue(self.nav.select_key("log"))
        self.root.update()
        self.assertEqual(self.nav.current_key(), "log")
        self.assertFalse(self.nav.select_key("nope"), "未知 key 不应切页")
        self.assertEqual(self.nav.current_key(), "log")

    def _click_row(self, row_key: str) -> None:
        """在 Canvas 侧栏上真实点一下某一行（页面 key 或 ``g:<group>``）。"""
        self.root.update()
        center = self.nav._row_center(row_key)
        self.assertIsNotNone(center, f"侧栏里找不到行 {row_key}")
        cx, cy = center
        offset = self.nav.canvas.canvasy(0)
        self.nav.canvas.event_generate(
            "<Button-1>", x=int(cx), y=int(cy - offset))

    def test_group_rows_are_not_pages(self):
        """点分组行不能把内容区清空，应还原到当前页。"""
        self.nav.select_key("redis")
        self.root.update()
        self.assertIn("service", self.nav._group_iids)
        self._click_row("g:service")
        for _ in range(3):
            self.root.update()
        self.assertEqual(self.nav.current_key(), "redis")
        self.assertTrue(self.pages["redis"].winfo_ismapped())

    def test_click_page_row_switches(self):
        self.root.update()
        self._click_row("vhost")
        for _ in range(3):
            self.root.update()
        self.assertEqual(self.nav.current_key(), "vhost")
        self.assertTrue(self.pages["vhost"].winfo_ismapped())
        self.assertEqual(
            [k for k, p in self.pages.items() if p.winfo_ismapped()], ["vhost"])

    def test_keyboard_down_moves_selection(self):
        self.nav.select_key("php")
        self.root.update()
        self.nav.canvas.focus_force()
        self.root.update()
        # Windows 上要把按键明确发给已聚焦的 Canvas，<Down> 才会走到绑定
        self.nav.canvas.event_generate("<KeyPress-Down>")
        for _ in range(5):
            self.root.update()
        self.assertEqual(self.nav.current_key(), "redis")

    def test_restore_falls_back_to_first_page(self):
        self.nav.restore("disabled-page")
        self.root.update()
        self.assertEqual(self.nav.current_key(), "php")
        self.nav.restore("log")
        self.root.update()
        self.assertEqual(self.nav.current_key(), "log")

    def test_set_state_is_idempotent(self):
        self.nav.set_state("php", "on")
        first_ids = list(self.nav._dot_items.get("php", []))
        self.assertTrue(first_ids, "开启状态应在画布上画出圆点")
        self.assertTrue(self.nav.canvas.find_withtag("dot:php"))
        self.nav.set_state("php", "on")   # 状态未变：不应重画
        self.assertEqual(self.nav._dot_items.get("php"), first_ids)
        self.nav.set_state("php", "")
        self.assertFalse(self.nav._dot_items.get("php"), "空状态应清掉圆点")
        self.assertFalse(self.nav.canvas.find_withtag("dot:php"))

    def test_theme_refresh_keeps_dots(self):
        self.nav.set_state("redis", "off")
        self.root.update()
        theme.apply_mode(self.root, "dark")
        self.root.update()
        self.assertTrue(self.nav._dot_items.get("redis"),
                        "主题切换后圆点应仍然存在")
        items = self.nav.canvas.find_withtag("dot:redis")
        self.assertTrue(items)
        self.assertEqual(
            self.nav.canvas.itemcget(items[0], "fill"), theme.GRAY)
        # 切到第三套主题也不丢点、且按新调色板重绘
        theme.apply_mode(self.root, "aurora")
        self.root.update()
        self.assertTrue(self.nav.canvas.find_withtag("dot:redis"))
        self.assertEqual(
            self.nav.canvas.itemcget(
                self.nav.canvas.find_withtag("dot:redis")[0], "fill"),
            theme.GRAY)

    def _add_overflow_pages(self) -> None:
        for i in range(24):
            self.nav.add(
                ttk.Frame(self.nav.content), text=f"extra {i}",
                key=f"extra{i}", group=("service", "site", "diag", "other")[i % 4])
        self.root.update()
        self.addCleanup(self.nav.canvas.yview_moveto, 0.0)

    def _wheel_event(self, delta: float = 0.0, num=None):
        return types.SimpleNamespace(delta=delta, num=num)

    def test_mouse_wheel_scrolls_smoothly_and_clamps(self):
        self._add_overflow_pages()
        c = self.nav.canvas
        ch, total = self.nav._scroll_metrics()
        self.assertGreater(total, ch + 1, "用例需要侧栏内容溢出")
        self.assertEqual(c.yview()[0], 0.0)

        down = self._wheel_event(-1 if sys.platform == "darwin" else -120)
        self.assertEqual(self.nav._on_wheel(down), "break")
        self.root.update()
        first = c.yview()[0]
        self.assertGreater(first, 0.0, "滚轮向下应滚动内容")
        self.assertLess(first * total, ch * 0.5,
                        "单次滚轮不应跳过大半屏（触控板应平滑）")

        # Linux 传统滚轮按钮也能滚动
        c.yview_moveto(0.0)
        self.root.update()
        self.assertEqual(self.nav._on_wheel(self._wheel_event(num=5)), "break")
        self.root.update()
        self.assertGreater(c.yview()[0], 0.0)

        # 向上滚回顶部并夹紧
        up = self._wheel_event(1 if sys.platform == "darwin" else 120)
        for _ in range(60):
            self.nav._on_wheel(up)
        self.root.update()
        self.assertAlmostEqual(c.yview()[0], 0.0, places=4)

        # 滚到底部并夹紧，内容尾行可达
        for _ in range(120):
            self.nav._on_wheel(down)
        self.root.update()
        _first, last = c.yview()
        self.assertAlmostEqual(last, 1.0, places=3)

    def test_wheel_is_noop_when_content_fits(self):
        self.root.update()
        _ch, total = self.nav._scroll_metrics()
        self.assertEqual(total, _ch)
        self.assertEqual(self.nav._on_wheel(self._wheel_event(delta=-120)), "break")
        self.root.update()
        self.assertEqual(self.nav.canvas.yview()[0], 0.0)
        self.assertIsNone(self.nav._thumb_hit)

    def test_thumb_drag_and_track_click_scroll(self):
        self._add_overflow_pages()
        c = self.nav.canvas
        hit = self.nav._thumb_hit
        self.assertIsNotNone(hit, "内容溢出时应绘制可拖拽滑块")
        xmid = int((hit[0] + hit[2]) / 2)
        ymid = (hit[1] + hit[3]) / 2
        c.event_generate("<Button-1>", x=xmid, y=int(ymid))
        c.event_generate("<B1-Motion>", x=xmid, y=int(ymid + 30))
        c.event_generate("<ButtonRelease-1>", x=xmid, y=int(ymid + 30))
        self.root.update()
        self.assertGreater(c.yview()[0], 0.0, "拖动滑块应滚动内容")

        c.yview_moveto(0.0)
        self.root.update()
        track = self.nav._track_hit
        self.assertIsNotNone(track, "内容溢出时应绘制滚动轨道")
        xmid = int((track[0] + track[2]) / 2)
        ylow = int(track[3] - 6)
        c.event_generate("<Button-1>", x=xmid, y=ylow)
        c.event_generate("<ButtonRelease-1>", x=xmid, y=ylow)
        self.root.update()
        self.assertGreater(c.yview()[0], 0.0, "点击轨道下半区应向下翻页")

    def test_hover_and_theme_keep_scroll_position(self):
        self._add_overflow_pages()
        c = self.nav.canvas
        down = self._wheel_event(-1 if sys.platform == "darwin" else -120)
        for _ in range(4):
            self.nav._on_wheel(down)
        self.root.update()
        first = c.yview()[0]
        self.assertGreater(first, 0.0)
        self.nav._on_motion(types.SimpleNamespace(x=60, y=220))
        self.root.update()
        self.assertAlmostEqual(c.yview()[0], first, places=4,
                               msg="悬停重绘不应重置滚动位置")
        theme.apply_mode(self.root, "aurora")
        self.root.update()
        self.assertAlmostEqual(c.yview()[0], first, places=4,
                               msg="主题切换重绘不应重置滚动位置")

    def test_group_titles_are_translated(self):
        """分组标题走 t()，保证四语 JSON 里能扫到（漏包裹会显示中文原文）。"""
        texts = [
            str(self.nav.canvas.itemcget(i, "text"))
            for i in self.nav.canvas.find_withtag("group_title")
        ]
        self.assertIn(t(modules.GROUP_NAMES["service"]), texts)


if __name__ == "__main__":
    unittest.main()
