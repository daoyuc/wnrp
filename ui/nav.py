# -*- coding: utf-8 -*-
"""左侧竖向导航（自绘圆角浮动侧栏替代 Treeview 页签）。

为什么需要它
------------
主界面原来用 ``ttk.Notebook`` 横排页签。模块与插件全开时页面多达 14 个，
1080px 宽的默认窗口里页签条会溢出到窗口外，右侧页面**没有任何滚动或折叠入口**，
等于直接不可达。竖向导航把「标题长度」换成「行数」：一列 216px 的窄栏即可装下
全部页面，页面继续增多时也只需滚动，不再挤占宽度。

设计要点
--------
- 侧栏在 ``Canvas`` 上自绘：圆角浮动面板（``sidebar_bg`` + ``sidebar_outline``）、
  分组标题、矢量图标、选中胶囊、悬停态与三态状态圆点。不依赖任何图片资源，
  切换主题由 :meth:`SideNav.refresh_theme` 按调色板角色整体重绘。
- 分组行**不是页面**：点它只会把当前页还原（不切页、不发 ``<<NavChanged>>``）。
- 页面切换只做 ``pack`` / ``pack_forget``（不重建面板）。这样
  ``main_window._panel_visible()`` 依赖的 ``winfo_ismapped()`` 语义与 Notebook
  完全一致：不可见页面未映射 → 停掉它的自动刷新。
- 圆点直接画在 Canvas 上（不依赖 ``PhotoImage.put``）；``_dot_items`` 暴露
  每个页面当前的圆点 item id，供测试与主题刷新校验。
- API 刻意与 Notebook 的子集同名（``add/insert/tabs/index/select``），
  主窗口与既有冒烟测试只需替换对象名。
- 键盘：侧栏可聚焦（``takefocus``），↑/↓/Home/End 切页；鼠标滚轮滚动。
"""
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from core import modules
from core.i18n import t
from . import theme

# 侧栏宽度：面板左右各留 6px 外边距，内层还能放下「SQLite 数据库」「访问日志聚合」
NAV_WIDTH = 222
# 页面行高 / 分组行高 / 圆点尺寸 / 面板外边距
NAV_ROW_H = 32
NAV_GROUP_H = 26
DOT_SIZE = 9
_PANEL_PAD = 6
_ROW_GAP_AFTER_GROUP = 4
_GROUP_GAP = 6

# 圆点状态 → 调色板角色（"" = 无状态，不画点）
_STATE_ROLES = {"on": "OK", "off": "GRAY", "warn": "WARN"}


def group_title(group: str) -> str:
    """分组标题的译文（调用时机在渲染时，语言热切换后重建界面即可生效）。

    这里刻意把 msgid 写成 ``t("服务")`` 字面量而不是 ``t(modules.GROUP_NAMES[...])``：
    ``_i18n_scan.py`` 只静态识别字面量参数，走变量会让这四个文案扫不到、
    在四语 JSON 里被当成死键清掉。
    """
    if group == "service":
        return t("服务")
    if group == "site":
        return t("站点")
    if group == "diag":
        return t("诊断")
    if group == "other":
        return t("其他")
    return t(modules.GROUP_NAMES.get(group, group))


class LazyPage(ttk.Frame):
    """惰性页面容器：真实面板推迟到页面首次显示（或首次被访问）时再构造。

    为什么要它：主窗口启动时会把每个模块的面板都构造一遍，而各面板的
    ``__init__`` 会立刻发起首次数据加载（PHP 版本扫描、Redis / MySQL 状态、
    站点映射、日志聚合……）。窗口必须等这些全部排完才显示，首屏因此要好几秒。
    用本容器占位后，启动只构造当前页，其余页面在用户第一次点开时才建，
    之后再切页直接复用（``ensure()`` 幂等）。

    容器本身是普通 ``ttk.Frame``，导航把它当页面登记、打包；真实面板作为它的
    子控件。未构造前访问容器属性会先 ``ensure()``（兼容 ``app.xxx_panel.foo``
    这类外部引用），但主窗口内部遍历多个页面时必须先看 ``built``，
    否则「刷一遍全部页面」会把惰性构造全部触发，等于没省。
    """

    def __init__(self, master, factory):
        super().__init__(master)
        self._factory = factory
        self._page = None
        self._building = False

    @property
    def built(self) -> bool:
        """真实面板是否已构造（内部遍历时用它跳过未构造的页面）。"""
        return self._page is not None

    def ensure(self):
        """构造并返回真实面板；已构造时直接返回，重复调用无副作用。"""
        if self._page is not None:
            return self._page
        if self._building:  # 构造过程中又访问自身属性：避免无限递归
            return None
        self._building = True
        try:
            page = self._factory(self)
            if page is None:  # 工厂返回空（如插件导入失败）：保持未构造
                return None
            self._page = page
            page.pack(fill="both", expand=True)
        finally:
            self._building = False
        return page

    def refresh_theme(self) -> None:
        """主题切换钩子：只刷新已构造的页面（未构造的页面建的时候自会读新主题）。

        必须显式定义：``theme.apply_mode`` 会对每个控件 ``getattr(w, "refresh_theme")``，
        没有这个方法就会落到 ``__getattr__`` 转发 —— 一次换肤把全部惰性页面建出来。
        """
        if self._page is None:
            return
        hook = getattr(self._page, "refresh_theme", None)
        if callable(hook):
            hook()

    def __getattr__(self, name: str):
        # 内部属性在 __init__ 里已赋值，正常查表命中，不会走到这里。
        if (name in ("_factory", "_page", "_building", "built", "ensure")
                or name.startswith("__")):
            raise AttributeError(name)
        page = self.ensure()
        if page is None:
            raise AttributeError(name)
        return getattr(page, name)


_FONT_CACHE: dict[tuple[int, bool], tkfont.Font] = {}


def _fit_text(text: str, max_px: float, bold: bool) -> str:
    """按像素宽度截断文本并加省略号（侧栏窄栏避免文字压到状态点）。"""
    if max_px <= 8 or not text:
        return text
    key = (theme.FS_BODY, bool(bold))
    fnt = _FONT_CACHE.get(key)
    if fnt is None:
        try:
            fnt = tkfont.Font(family=theme.FONT, size=theme.FS_BODY,
                              weight="bold" if bold else "normal")
        except tk.TclError:  # pragma: no cover - 无字体子系统
            return text
        _FONT_CACHE[key] = fnt
    try:
        if fnt.measure(text) <= max_px:
            return text
        cut = text
        while len(cut) > 1 and fnt.measure(cut + "…") > max_px:
            cut = cut[:-1]
        return cut + "…"
    except tk.TclError:  # pragma: no cover
        return text


class SideNav(ttk.Frame):
    """左侧竖向分组导航 + 右侧页面宿主。

    用法::

        nav = SideNav(self)
        nav.pack(fill="both", expand=True)
        php = PhpPanel(nav.content, ...)     # 面板的 master 是 nav.content
        nav.add(php, text=t("PHP 版本管理"), key="php", group="service")
        nav.bind("<<NavChanged>>", lambda e: nav.current_key())
        nav.restore("php")                   # 未知 key 自动回落第一个页面
    """

    def __init__(self, master, *, width: int = NAV_WIDTH, **kw):
        super().__init__(master, **kw)
        self._width = max(168, int(width))
        # 自绘侧栏：固定宽度（内容再长也不撑宽导航栏）
        self.canvas = tk.Canvas(
            self, width=self._width, highlightthickness=0, bd=0,
            bg=theme.BG, takefocus=1,
        )
        self.canvas.pack(side="left", fill="y")
        self.canvas.configure(yscrollcommand=self._on_yscroll)

        self.content = ttk.Frame(self)
        self.content.pack(side="left", fill="both", expand=True)

        # 注册表：order 决定显示顺序，pages/texts/group_of 供查询与重建
        self._order: list[str] = []
        self._pages: dict[str, tk.Misc] = {}
        self._texts: dict[str, str] = {}
        self._group_of: dict[str, str] = {}
        self._group_iids: dict[str, str] = {}
        self._states: dict[str, str] = {}
        self._current: str = ""
        self._shown: tk.Misc | None = None
        self._rows: list[dict] = []
        self._content_h: int = 0
        self._hover: str = ""
        self._dot_items: dict[str, list[int]] = {}
        self._dot_ok = True
        self._yview: tuple[float, float] = (0.0, 1.0)
        # 滚动条（滑块 / 轨道）命中区，统一用控件坐标；拖拽时记录起始状态
        self._thumb_hit: tuple[float, float, float, float] | None = None
        self._track_hit: tuple[float, float, float, float] | None = None
        self._dragging = False
        self._drag_start_y = 0.0
        self._drag_start_top = 0.0
        self._drag_scale = 1.0
        self._thumb_hover = False

        c = self.canvas
        c.bind("<Button-1>", self._on_click)
        c.bind("<Motion>", self._on_motion)
        c.bind("<Leave>", self._on_leave)
        c.bind("<Configure>", self._on_configure)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<MouseWheel>", self._on_wheel)
        c.bind("<Button-4>", self._on_wheel)
        c.bind("<Button-5>", self._on_wheel)
        for seq, handler in (
            ("<Up>", lambda e: self._step_page(-1)),
            ("<Down>", lambda e: self._step_page(1)),
            ("<Home>", lambda e: self._select_edge(True)),
            ("<End>", lambda e: self._select_edge(False)),
        ):
            c.bind(seq, handler)
            self.bind(seq, handler)

        self._layout_rows()
        self._redraw()

    # ------------------------------------------------------------------ #
    # 页面登记
    # ------------------------------------------------------------------ #
    def add(self, page, text: str, key: str = "", group: str = "") -> None:
        """追加一个页面（顺序即显示顺序）。"""
        self.insert(len(self._order), page, text, key=key, group=group)

    def insert(self, index: int, page, text: str, key: str = "",
               group: str = "") -> None:
        """在指定位置插入页面。

        ``key`` 是记忆上次页面用的稳定标识（模块 key），缺省时退回页面控件名；
        ``group`` 留空时按 ``modules.group_of(key)`` 自动归类（模块注册表是唯一来源），
        显式传入则用于非模块页面（运行日志 / 关于等），未知值归入 other。
        """
        key = str(key or text)
        if key in self._pages:  # 重复 key 会破坏「记忆页面」的映射，直接拒绝
            raise ValueError(f"duplicate nav key: {key}")
        self._pages[key] = page
        self._texts[key] = text
        group = group or modules.group_of(key)
        self._group_of[key] = group if group in modules.GROUP_NAMES else "other"
        index = max(0, min(int(index), len(self._order)))
        self._order.insert(index, key)
        self._rebuild_tree()

    def tabs(self) -> list:
        """按显示顺序返回页面控件（与 Notebook.tabs() 同义，便于迁移）。"""
        return [self._pages[k] for k in self._order]

    def index(self, page) -> int:
        """页面控件的显示序号；不在导航里则抛 ValueError（与 Notebook 一致）。"""
        for i, key in enumerate(self._order):
            if self._pages[key] is page:
                return i
        raise ValueError("page is not in this SideNav")

    # ------------------------------------------------------------------ #
    # 选中与切页
    # ------------------------------------------------------------------ #
    def select(self, page_or_index) -> None:
        """选中页面（控件或序号）；越界/未知项静默忽略。"""
        if isinstance(page_or_index, int):
            if 0 <= page_or_index < len(self._order):
                self._select_key(self._order[page_or_index])
            return
        for key in self._order:
            if self._pages[key] is page_or_index:
                self._select_key(key)
                return

    def select_key(self, key: str) -> bool:
        """按 key 选中页面；key 不存在返回 False（不切页）。"""
        if key not in self._pages:
            return False
        self._select_key(str(key))
        return True

    def restore(self, key: str) -> None:
        """恢复上次页面：key 已失效（模块被停用）时回落到第一个页面。"""
        if key in self._pages:
            self._select_key(str(key))
        elif self._order:
            self._select_key(self._order[0])

    def current_key(self) -> str:
        return self._current

    def current_page(self):
        return self._pages.get(self._current)

    def _select_key(self, key: str, *, fire: bool = True) -> None:
        if key not in self._pages:
            return
        changed = key != self._current
        self._current = key
        self._show(key)
        self._layout_rows()
        self._redraw()
        self._see(key)
        if fire and changed:
            self.event_generate("<<NavChanged>>")

    def _show(self, key: str) -> None:
        """只 pack 当前页面：其余 pack_forget → winfo_ismapped() 语义与页签一致。"""
        page = self._pages.get(key)
        if page is None:
            return
        if self._shown is not None and self._shown is not page:
            try:
                self._shown.pack_forget()
            except tk.TclError:  # pragma: no cover
                pass
        try:
            page.pack(fill="both", expand=True)
        except tk.TclError:  # pragma: no cover - 页面已被销毁
            return
        self._shown = page

    # ------------------------------------------------------------------ #
    # 状态圆点
    # ------------------------------------------------------------------ #
    def set_state(self, key: str, state: str) -> None:
        """设置导航项状态点：``"on"`` / ``"off"`` / ``"warn"`` / ``""``（无点）。

        状态未变化时不碰 UI：``_tick`` 每 8 秒调用一次，无变化重绘会让导航闪。
        """
        state = state if state in _STATE_ROLES or state == "" else ""
        if self._states.get(key) == state:
            return
        self._states[key] = state
        if key in self._pages:
            self._redraw()

    # ------------------------------------------------------------------ #
    # 布局与自绘
    # ------------------------------------------------------------------ #
    def _layout_rows(self) -> None:
        """按显示顺序把页面按固定分组排成行（画布坐标，不含滚动偏移）。"""
        rows: list[dict] = []
        y = _PANEL_PAD + 8
        self._group_iids = {}
        self._content_grouped: list[tuple[str, list[str]]] = []
        for group in modules.GROUP_KEYS:
            keys = [k for k in self._order if self._group_of.get(k) == group]
            if not keys:
                continue
            self._group_iids[group] = f"g:{group}"
            self._content_grouped.append((group, keys))
            rows.append({"kind": "group", "key": f"g:{group}", "group": group,
                         "y1": y, "y2": y + NAV_GROUP_H})
            y += NAV_GROUP_H + _ROW_GAP_AFTER_GROUP
            for key in keys:
                rows.append({"kind": "page", "key": key, "group": group,
                             "y1": y, "y2": y + NAV_ROW_H})
                y += NAV_ROW_H
            y += _GROUP_GAP
        self._rows = rows
        self._content_h = y + _PANEL_PAD + 4

    def _redraw(self) -> None:
        c = self.canvas
        try:
            cw = max(self._width, int(c.winfo_width()))
            ch = max(1, int(c.winfo_height()))
        except tk.TclError:  # pragma: no cover - 销毁竞态
            return
        c.delete("all")
        self._dot_items = {}
        total_h = max(ch, self._content_h)
        x1, y1, x2 = _PANEL_PAD, _PANEL_PAD, cw - _PANEL_PAD

        # 浮动圆角侧栏面板
        theme.rounded_rect(
            c, x1, y1, x2, max(y1 + 48, total_h - _PANEL_PAD), 16,
            fill=theme.SIDEBAR_BG, outline=theme.SIDEBAR_OUTLINE, width=1,
            tags=("panel",),
        )
        # 顶部一条极淡的高光，让面板与页面底分层
        theme.rounded_rect(
            c, x1 + 14, y1 + 8, x2 - 14, y1 + 10, 1,
            fill=theme.mix(theme.SIDEBAR_BG, theme.SIDEBAR_TEXT, 0.18),
            outline="", tags=("panel",),
        )

        self._dot_ok = True
        for row in self._rows:
            if row["kind"] == "group":
                c.create_text(
                    x1 + 22, (row["y1"] + row["y2"]) / 2,
                    text=group_title(row["group"]), anchor="w",
                    fill=theme.SIDEBAR_GROUP,
                    font=theme.font(theme.FS_SMALL, True),
                    tags=("group_title", f"group:{row['group']}"),
                )
                continue
            key = row["key"]
            selected = key == self._current
            hovered = key == self._hover
            pill_x1 = x1 + 10
            pill_x2 = x2 - 10
            if selected:
                theme.rounded_rect(
                    c, pill_x1, row["y1"] + 2, pill_x2, row["y2"] - 2, 10,
                    fill=theme.SIDEBAR_ITEM, outline="",
                    tags=("pill", f"row:{key}"),
                )
            elif hovered:
                theme.rounded_rect(
                    c, pill_x1, row["y1"] + 2, pill_x2, row["y2"] - 2, 10,
                    fill=theme.mix(theme.SIDEBAR_BG, theme.SIDEBAR_ITEM, 0.30),
                    outline="", tags=("pill", f"row:{key}"),
                )
            fg = theme.SIDEBAR_TEXT_ACTIVE if selected else theme.SIDEBAR_TEXT
            cy = (row["y1"] + row["y2"]) / 2
            self._draw_icon(c, pill_x1 + 18, cy, key, fg)
            text_x = pill_x1 + 32
            # 右侧给状态点留 18px；标题过长时按像素截断加省略号
            max_px = max(24, (pill_x2 - 30) - text_x)
            label = _fit_text(t(self._texts.get(key, key)), max_px, selected)
            c.create_text(
                text_x, cy, text=label,
                anchor="w", fill=fg,
                font=theme.font(theme.FS_BODY, bold=selected),
                tags=("label", f"row:{key}"),
            )
            state = self._states.get(key, "")
            if state in _STATE_ROLES:
                role = _STATE_ROLES[state]
                r = DOT_SIZE / 2 - 0.5
                dot = c.create_oval(
                    pill_x2 - 16 - r, cy - r, pill_x2 - 16 + r, cy + r,
                    fill=getattr(theme, role), outline="",
                    tags=("dot", f"dot:{key}"),
                )
                self._dot_items[key] = [dot]

        try:
            c.configure(scrollregion=(0, 0, cw, total_h))
            self._yview = tuple(c.yview())[:2]  # type: ignore[assignment]
        except tk.TclError:  # pragma: no cover
            pass
        self._draw_thumb(total_h)

    # ------------------------------------------------------------------ #
    # 矢量图标（纯 Canvas 图元，无二进制资源）
    # ------------------------------------------------------------------ #
    def _draw_icon(self, c: tk.Canvas, cx: float, cy: float,
                   key: str, color: str) -> None:
        w = 1.6
        if key == "overview":
            c.create_polygon(cx, cy - 7, cx + 7, cy - 1, cx - 7, cy - 1,
                             fill="", outline=color, width=w)
            c.create_line(cx - 4, cy - 1, cx - 4, cy + 6, cx + 4, cy + 6,
                          cx + 4, cy - 1, fill=color, width=w)
        elif key == "php":
            c.create_line(cx - 1, cy - 5, cx - 6, cy, cx - 1, cy + 5,
                          fill=color, width=w)
            c.create_line(cx + 1, cy - 5, cx + 6, cy, cx + 1, cy + 5,
                          fill=color, width=w)
            c.create_line(cx + 2, cy - 6, cx - 2, cy + 6, fill=color, width=w)
        elif key == "nginx":
            c.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, outline=color, width=w)
            c.create_line(cx - 7, cy, cx + 7, cy, fill=color, width=w)
            c.create_oval(cx - 3, cy - 7, cx + 3, cy + 7, outline=color, width=1)
        elif key == "redis":
            c.create_polygon(cx, cy - 7, cx + 7, cy - 3, cx, cy + 1, cx - 7, cy - 3,
                             outline=color, width=w)
            c.create_line(cx - 7, cy + 1, cx, cy + 5, cx + 7, cy + 1,
                          fill=color, width=w)
            c.create_line(cx - 7, cy + 4, cx, cy + 8, cx + 7, cy + 4,
                          fill=color, width=w)
        elif key in ("mysql", "sqlite"):
            if key == "sqlite":
                c.create_rectangle(cx - 6, cy - 7, cx + 6, cy + 7,
                                   outline=color, width=w)
                c.create_line(cx - 6, cy - 2, cx + 6, cy - 2, fill=color, width=1)
                c.create_line(cx - 6, cy + 3, cx + 6, cy + 3, fill=color, width=1)
            else:
                c.create_oval(cx - 6, cy - 8, cx + 6, cy - 4, outline=color, width=w)
                c.create_line(cx - 6, cy - 6, cx - 6, cy + 6, fill=color, width=w)
                c.create_line(cx + 6, cy - 6, cx + 6, cy + 6, fill=color, width=w)
                c.create_arc(cx - 6, cy + 3, cx + 6, cy + 8, start=180, extent=180,
                             style="arc", outline=color, width=w)
                c.create_arc(cx - 6, cy - 2, cx + 6, cy + 3, start=180, extent=180,
                             style="arc", outline=color, width=1)
        elif key == "vhost":
            c.create_rectangle(cx - 6, cy - 8, cx + 6, cy - 3,
                               outline=color, width=w)
            c.create_rectangle(cx - 8, cy + 2, cx - 1, cy + 7,
                               outline=color, width=w)
            c.create_rectangle(cx + 1, cy + 2, cx + 8, cy + 7,
                               outline=color, width=w)
            c.create_line(cx, cy - 3, cx, cy - 1, fill=color, width=1)
            c.create_line(cx - 4, cy - 1, cx + 4, cy - 1, fill=color, width=1)
            c.create_line(cx - 4, cy - 1, cx - 4, cy + 2, fill=color, width=1)
            c.create_line(cx + 4, cy - 1, cx + 4, cy + 2, fill=color, width=1)
        elif key in ("log",):
            for dy, ww in ((-5, 8), (0, 6), (5, 8)):
                c.create_line(cx - 5, cy + dy, cx - 5 + ww, cy + dy,
                              fill=color, width=w)
                c.create_oval(cx + 4, cy + dy - 1.2, cx + 6.4, cy + dy + 1.2,
                              fill=color, outline="")
        elif key == "mail":
            c.create_rectangle(cx - 8, cy - 5, cx + 8, cy + 5,
                               outline=color, width=w)
            c.create_line(cx - 8, cy - 5, cx, cy + 1, cx + 8, cy - 5,
                          fill=color, width=w)
        elif key == "ssh":
            c.create_rectangle(cx - 8, cy - 6, cx + 8, cy + 6,
                               outline=color, width=w)
            c.create_line(cx - 5, cy - 2, cx - 2, cy, cx - 5, cy + 2,
                          fill=color, width=w)
            c.create_line(cx - 1, cy + 2, cx + 4, cy + 2, fill=color, width=w)
        elif key == "run_log":
            c.create_line(cx - 8, cy, cx - 4, cy, cx - 2, cy - 5, cx + 1, cy + 5,
                          cx + 3, cy, cx + 8, cy, fill=color, width=w)
        elif key == "project_launcher":
            c.create_rectangle(cx - 8, cy - 7, cx + 8, cy + 7,
                               outline=color, width=w)
            c.create_polygon(cx - 2, cy - 4, cx + 5, cy, cx - 2, cy + 4,
                             fill=color, outline="")
        elif key == "keymouse":
            c.create_oval(cx - 4, cy - 8, cx + 4, cy + 8, outline=color, width=w)
            c.create_line(cx, cy - 8, cx, cy - 1, fill=color, width=1)
            c.create_line(cx - 4, cy - 1, cx + 4, cy - 1, fill=color, width=1)
        elif key == "access_insights":
            c.create_line(cx - 6, cy + 6, cx - 6, cy, fill=color, width=2)
            c.create_line(cx, cy + 6, cx, cy - 5, fill=color, width=2)
            c.create_line(cx + 6, cy + 6, cx + 6, cy - 2, fill=color, width=2)
        elif key == "settings":
            c.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, outline=color, width=w)
            for dx, dy in ((0, -7), (0, 7), (-7, 0), (7, 0),
                           (-5, -5), (5, 5), (-5, 5), (5, -5)):
                c.create_line(cx + dx * 0.6, cy + dy * 0.6, cx + dx, cy + dy,
                              fill=color, width=1)
        elif key == "about":
            c.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, outline=color, width=w)
            c.create_oval(cx - 1.2, cy - 4.5, cx + 1.2, cy - 2.1,
                          fill=color, outline="")
            c.create_line(cx, cy - 1, cx, cy + 4, fill=color, width=w)
        elif key == "netsim":
            c.create_arc(cx - 8, cy - 6, cx + 2, cy + 6, start=300, extent=120,
                         style="arc", outline=color, width=w)
            c.create_arc(cx - 2, cy - 6, cx + 8, cy + 6, start=300, extent=120,
                         style="arc", outline=color, width=w)
        elif key == "site_guard":
            c.create_polygon(cx, cy - 8, cx + 7, cy - 5, cx + 7, cy + 2,
                             cx, cy + 8, cx - 7, cy + 2, cx - 7, cy - 5,
                             outline=color, width=w)
            c.create_line(cx - 3, cy, cx - 1, cy + 2, cx + 3, cy - 2,
                          fill=color, width=w)
        elif key == "cert_watch":
            c.create_oval(cx - 6, cy - 7, cx + 6, cy + 5, outline=color, width=w)
            c.create_line(cx - 3, cy, cx - 1, cy + 2, cx + 3, cy - 3,
                          fill=color, width=w)
            c.create_line(cx - 2, cy + 5, cx - 3, cy + 9, cx, cy + 7,
                          cx + 2, cy + 9, cx + 2, cy + 5, fill=color, width=1)
        elif key == "port_scan":
            c.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, outline=color, width=w)
            c.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, outline=color, width=1)
            c.create_line(cx, cy, cx + 6, cy - 4, fill=color, width=w)
        elif key == "php_errors":
            c.create_polygon(cx, cy - 8, cx + 8, cy + 6, cx - 8, cy + 6,
                             outline=color, width=w)
            c.create_line(cx, cy - 3, cx, cy + 2, fill=color, width=w)
            c.create_oval(cx - 1, cy + 3, cx + 1, cy + 5, fill=color, outline="")
        elif key == "git_status":
            c.create_oval(cx - 6, cy - 6, cx - 2, cy - 2, outline=color, width=w)
            c.create_oval(cx - 6, cy + 2, cx - 2, cy + 6, outline=color, width=w)
            c.create_oval(cx + 2, cy - 6, cx + 6, cy - 2, outline=color, width=w)
            c.create_line(cx - 4, cy - 2, cx - 4, cy + 2, fill=color, width=1)
            c.create_line(cx - 2, cy - 4, cx + 2, cy - 4, cx + 4, cy - 2,
                          fill=color, width=1)
        elif key == "site_health":
            c.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, outline=color, width=w)
            c.create_line(cx - 4, cy, cx - 1, cy, cx + 1, cy - 3, cx + 3, cy + 2,
                          cx + 4, cy, fill=color, width=1)
        else:
            c.create_oval(cx - 6, cy - 6, cx + 6, cy + 6, outline=color, width=w)
            c.create_oval(cx - 2, cy - 2, cx + 2, cy + 2, fill=color, outline="")

    # ------------------------------------------------------------------ #
    # 交互
    # ------------------------------------------------------------------ #
    def _row_at(self, cy: float) -> dict | None:
        for row in self._rows:
            if row["y1"] <= cy < row["y2"]:
                return row
        return None

    def _row_center(self, row_key: str) -> tuple[float, float] | None:
        """测试/滚动辅助：返回某行（页面 key 或 ``g:<group>``）的中心画布坐标。"""
        for row in self._rows:
            if row["key"] == row_key:
                cx = self._width / 2
                return cx, (row["y1"] + row["y2"]) / 2
        return None

    def _on_click(self, event) -> None:
        c = self.canvas
        try:
            c.focus_set()
            cy = c.canvasy(event.y)
        except tk.TclError:  # pragma: no cover
            return
        # 1) 自绘滚动条：滑块拖拽 / 轨道翻页（优先于行点击，避免误切页）
        if self._handle_scroll_press(event, cy):
            return
        row = self._row_at(cy)
        if row is None:
            return
        if row["kind"] == "group":
            # 分组行不是页面：还原到当前页，避免「点了分组看起来没反应」
            if self._current:
                self._select_key(self._current, fire=False)
            return
        key = row["key"]
        if key == self._current:
            return
        self._select_key(key)

    def _handle_scroll_press(self, event, cy_canvas: float) -> bool:
        m = self._scroll_metrics()
        if m is None:
            return False
        ch, total = m
        if total <= ch + 1:
            return False
        x, y = float(event.x), float(event.y)
        hit = self._thumb_hit
        if hit and hit[0] <= x <= hit[2] and hit[1] <= y <= hit[3]:
            track = self._track_hit
            thumb_h = max(1.0, hit[3] - hit[1])
            view_h = max(1.0, (track[3] - track[1]) if track else thumb_h)
            self._dragging = True
            self._drag_start_y = y
            self._drag_start_top = self._yview[0] * total
            self._drag_scale = max(1.0, total - ch) / max(1.0, view_h - thumb_h)
            self._thumb_hover = True
            self._draw_thumb(total)
            return True
        track = self._track_hit
        if track and track[0] <= x <= track[2] and track[1] <= y <= track[3]:
            # 点轨道：按点击在轨道上下半区翻一屏（居中移动，避免只挪一点点）
            cur_top = self._yview[0] * total
            step = ch * 0.85
            mid = (track[1] + track[3]) / 2
            target = cur_top + step if y > mid else cur_top - step
            self._scroll_to(target)
            return True
        return False

    def _on_drag(self, event) -> str | None:
        if not self._dragging:
            return None
        m = self._scroll_metrics()
        if m is None:
            self._dragging = False
            return "break"
        _ch, total = m
        dy = float(event.y) - self._drag_start_y
        self._scroll_to(self._drag_start_top + dy * self._drag_scale)
        return "break"

    def _on_release(self, _event=None) -> None:
        if self._dragging:
            self._dragging = False
            self._draw_thumb()

    def _on_motion(self, event) -> None:
        try:
            cy = self.canvas.canvasy(event.y)
        except tk.TclError:  # pragma: no cover
            return
        if self._dragging:
            return
        # 滚动条悬停：只重画滑块，不做整栏重绘
        m = self._scroll_metrics()
        over_thumb = over_track = False
        if m is not None and m[1] > m[0] + 1:
            x, y = float(event.x), float(event.y)
            hit, track = self._thumb_hit, self._track_hit
            over_thumb = bool(hit and hit[0] <= x <= hit[2]
                              and hit[1] <= y <= hit[3])
            over_track = over_thumb or bool(
                track and track[0] <= x <= track[2]
                and track[1] <= y <= track[3])
        if over_thumb != self._thumb_hover:
            self._thumb_hover = over_thumb
            self._draw_thumb()
        row = self._row_at(cy)
        key = "" if over_track else (row["key"]
                                     if row and row["kind"] == "page" else "")
        if over_thumb:
            cursor = "fleur"
        elif row and row["kind"] == "page" and not over_track:
            cursor = "hand2"
        else:
            cursor = ""
        try:
            self.canvas.configure(cursor=cursor)
        except tk.TclError:
            pass
        if key != self._hover:
            self._hover = key
            self._redraw()

    def _on_leave(self, _event=None) -> None:
        if self._dragging:
            return
        changed = bool(self._hover) or self._thumb_hover
        self._hover = ""
        self._thumb_hover = False
        try:
            self.canvas.configure(cursor="")
        except tk.TclError:
            pass
        if changed:
            self._redraw()

    def _scroll_metrics(self) -> tuple[int, int] | None:
        """返回 ``(可视高度, 滚动内容总高)``；控件销毁返回 ``None``。"""
        try:
            ch = max(1, int(self.canvas.winfo_height()))
        except tk.TclError:  # pragma: no cover
            return None
        total = max(ch, int(self._content_h))
        return ch, total

    def _scroll_to(self, top_px: float) -> None:
        """把内容顶部滚到 ``top_px``（按像素平滑滚动并夹紧边界）。"""
        m = self._scroll_metrics()
        if m is None:
            return
        ch, total = m
        if total <= ch + 1:
            return
        top_px = max(0.0, min(float(total - ch), float(top_px)))
        try:
            self.canvas.yview_moveto(top_px / total)
        except tk.TclError:  # pragma: no cover
            pass

    def _on_wheel(self, event) -> str:
        m = self._scroll_metrics()
        if m is None or m[1] <= m[0] + 1:
            return "break"
        num = getattr(event, "num", None)
        if num == 4:
            dy = -64.0
        elif num == 5:
            dy = 64.0
        else:
            delta = float(getattr(event, "delta", 0) or 0)
            if not delta:
                return "break"
            if sys.platform == "darwin":
                # macOS 触控板 delta 为细粒度小整数：按像素平滑滚动，
                # 并限制单事件步长，避免一滑到底或来回抖。
                dy = -delta * 24.0
                dy = max(-96.0, min(96.0, dy))
            else:
                # Windows: 120 = 一格（约一行）；高精度触控板 delta < 120 连续累积
                dy = -(delta / 120.0) * 72.0
                if dy == 0:
                    dy = -1.0 if delta > 0 else 1.0
                dy = max(-144.0, min(144.0, dy))
        self._scroll_px(dy)
        return "break"

    def _scroll_px(self, dy: float) -> None:
        m = self._scroll_metrics()
        if m is None or not dy:
            return
        ch, total = m
        if total <= ch + 1:
            return
        first = self.canvas.yview()[0]
        self._scroll_to(first * total + dy)

    def _on_configure(self, _event=None) -> None:
        # 尺寸变化：重排面板高度并保持滚动位置
        self._redraw()

    def _page_keys(self) -> list[str]:
        return [r["key"] for r in self._rows if r["kind"] == "page"]

    def _step_page(self, step: int) -> str:
        keys = self._page_keys()
        if not keys:
            return "break"
        try:
            i = keys.index(self._current)
        except ValueError:
            i = 0
        i = max(0, min(len(keys) - 1, i + step))
        self._select_key(keys[i])
        return "break"

    def _select_edge(self, first: bool) -> str:
        keys = self._page_keys()
        if keys:
            self._select_key(keys[0] if first else keys[-1])
        return "break"

    def _see(self, key: str) -> None:
        """把选中行滚进可视区（页面很多时保证当前项可见）。"""
        row = next((r for r in self._rows
                    if r["kind"] == "page" and r["key"] == key), None)
        if row is None:
            return
        try:
            self.canvas.update_idletasks()
            h = max(1, int(self.canvas.winfo_height()))
        except tk.TclError:  # pragma: no cover
            return
        if self._content_h <= h + 1:
            return
        top_f, bottom_f = self.canvas.yview()
        top_px = top_f * self._content_h
        bottom_px = bottom_f * self._content_h
        if row["y1"] < top_px + 4:
            new_top = row["y1"] - 8
        elif row["y2"] > bottom_px - 4:
            new_top = row["y2"] - h + 8
        else:
            return
        self._scroll_to(new_top)

    def _on_yscroll(self, first, last) -> None:
        self._yview = (float(first), float(last))
        self._draw_thumb()

    def _draw_thumb(self, total_h: int | None = None) -> None:
        """侧栏滚动条：细圆角轨道 + 按比例缩放的滑块（Canvas 自绘，可拖拽/点轨道）。"""
        c = self.canvas
        try:
            c.delete("thumb")
            c.delete("thumb_track")
            ch = max(1, int(c.winfo_height()))
            cw = max(self._width, int(c.winfo_width()))
        except tk.TclError:  # pragma: no cover
            return
        total = int(total_h) if total_h is not None else max(ch, self._content_h)
        self._thumb_hit = None
        self._track_hit = None
        if total <= ch + 1:
            return
        try:
            first, last = c.yview()
        except tk.TclError:  # pragma: no cover
            return
        first = max(0.0, min(1.0, float(first)))
        view_top_canvas = first * total
        x1, x2 = cw - 14, cw - 10
        track_top, track_bottom = _PANEL_PAD + 4, ch - _PANEL_PAD - 4
        view_h = max(1, track_bottom - track_top)
        self._track_hit = (cw - 22, track_top - 4, cw - 2, track_bottom + 4)
        theme.rounded_rect(
            c, x1, view_top_canvas + track_top, x2,
            view_top_canvas + track_bottom, 2,
            fill=theme.mix(theme.SIDEBAR_BG, theme.SIDEBAR_TEXT, 0.12),
            outline="", tags=("thumb_track",),
        )
        thumb_h = max(28, int(round(view_h * ch / total)))
        thumb_h = min(view_h, thumb_h)
        max_top = max(1, view_h - thumb_h)
        span = max(1e-9, 1.0 - ch / total)
        frac = max(0.0, min(1.0, first / span))
        wy1 = track_top + frac * max_top
        wy2 = wy1 + thumb_h
        active = self._dragging or self._thumb_hover
        fill = theme.mix(theme.SIDEBAR_BG, theme.SIDEBAR_TEXT,
                         0.62 if active else 0.38)
        theme.rounded_rect(
            c, x1, view_top_canvas + wy1, x2, view_top_canvas + wy2, 2,
            fill=fill, outline="", tags=("thumb",),
        )
        self._thumb_hit = (x1 - 3, wy1 - 3, x2 + 3, wy2 + 3)

    # ------------------------------------------------------------------ #
    # 内部重建 / 主题
    # ------------------------------------------------------------------ #
    def _rebuild_tree(self) -> None:
        """按 order 重建整份侧栏（14 项量级，重建比增量插入更简单可靠）。"""
        self._layout_rows()
        self._redraw()
        if self._current in self._pages:
            self._see(self._current)

    def refresh_theme(self) -> None:
        """主题切换钩子：画布底色与全部自绘内容按新调色板重绘。"""
        try:
            self.canvas.configure(bg=theme.BG)
        except tk.TclError:  # pragma: no cover
            pass
        self._layout_rows()
        self._redraw()
