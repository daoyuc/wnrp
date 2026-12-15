# -*- coding: utf-8 -*-
"""页面壳与共享交互原语（面板共用，避免各页硬拼布局）。

用法
----
- :func:`page_header`：页顶标题 + 说明 + 右侧主操作区
- :func:`toolbar`：主 / 次 /「更多」菜单按钮分层
- :func:`empty_state`：无数据 / 未选中时的居中提示
- :func:`status_pill` / :func:`health_banner`：状态胶囊与健康横幅
- :func:`metric_card`：仪表盘数字卡
- :func:`set_busy`：统一禁用一组按钮

只依赖 ``ui.theme`` 与标准库 tk/ttk；业务逻辑仍留在各面板。
"""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable, Sequence

from core.i18n import t

from . import theme

# MetricCard 数字缓动 / 状态闪
_METRIC_NUM_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)(.*)$")
_ANIM_MS = 280
_ANIM_STEP_MS = 16
_FLASH_MS = 180

# status_pill / health_banner 的稳定状态名
PILL_OK = "ok"
PILL_WARN = "warn"
PILL_ERR = "err"
PILL_OFF = "off"

_PILL_STYLES = {
    PILL_OK: "PillOk.TLabel",
    PILL_WARN: "PillWarn.TLabel",
    PILL_ERR: "PillErr.TLabel",
    PILL_OFF: "PillOff.TLabel",
}
_BANNER_FRAME = {
    PILL_OK: "BannerOk.TFrame",
    PILL_WARN: "BannerWarn.TFrame",
    PILL_ERR: "BannerErr.TFrame",
    PILL_OFF: "BannerWarn.TFrame",
}
_BANNER_LABEL = {
    PILL_OK: "BannerOk.TLabel",
    PILL_WARN: "BannerWarn.TLabel",
    PILL_ERR: "BannerErr.TLabel",
    PILL_OFF: "BannerWarn.TLabel",
}


class AppBar(tk.Canvas):
    """主窗口顶部应用栏（渐变底 + 产品名 / 根目录 + cmd php 状态与切换按钮）。

    自绘 Canvas：鼠标悬停/点击用命中区判断，主题切换由 :meth:`refresh_theme`
    按当前调色板重绘。macOS 透明标题栏启用时顶部多留 ``titlebar_inset()``
    像素给红绿灯；Windows / Linux 仍保留原生标题栏（观感分叉是已接受的取舍）。
    """

    BASE_HEIGHT = 46

    def __init__(self, master, *, title: str, subtitle: str = "",
                 prefix: str = "php", on_switch: Callable | None = None):
        super().__init__(master, height=self.BASE_HEIGHT,
                         highlightthickness=0, bd=0, bg=theme.BG)
        self._title = title
        self._subtitle = subtitle
        self._prefix = prefix
        self._on_switch = on_switch
        self._cli_color = theme.GRAY
        self._cli_text = t("{prefix}：检测中…", prefix=prefix)
        self._switch_box: tuple[float, float, float, float] | None = None
        self._hover_switch = False
        self._sync_height()
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)

    def _sync_height(self) -> None:
        try:
            self.configure(height=self.BASE_HEIGHT + theme.window_inset(self))
        except tk.TclError:  # pragma: no cover
            pass

    def set_cli(self, color: str, text: str) -> None:
        """更新 cmd php 状态点颜色与文案。"""
        self._cli_color = color or theme.GRAY
        self._cli_text = text or ""
        self._redraw()

    def _redraw(self) -> None:
        try:
            w = max(1, int(self.winfo_width() or self.winfo_reqwidth()))
            h = int(float(self.cget("height")))
        except (tk.TclError, ValueError):  # pragma: no cover
            return
        self.delete("all")
        inset = theme.window_inset(self)
        theme.draw_gradient(self, 0, 0, w, h, theme.GRADIENT_TOP, theme.BG)
        cy = inset + self.BASE_HEIGHT / 2

        # 左：产品名 + 环境根目录
        title_item = self.create_text(
            18, cy, text=self._title, anchor="w",
            fill=theme.TEXT, font=theme.font(12, True),
        )
        bbox = self.bbox(title_item)
        sub_x = (bbox[2] + 12) if bbox else 150
        if self._subtitle and sub_x < w - 260:
            self.create_text(
                sub_x, cy + 1, text=self._subtitle, anchor="w",
                fill=theme.TEXT_DIM, font=theme.font(theme.FS_SMALL),
            )

        # 右：圆角「切换」按钮
        bw, bh = 58, 26
        bx2 = w - 18
        bx1 = bx2 - bw
        by1, by2 = cy - bh / 2, cy + bh / 2
        self._switch_box = (bx1, by1, bx2, by2)
        btn_fill = theme.BTN_ACTIVE if self._hover_switch else theme.BTN_BG
        theme.rounded_rect(
            self, bx1, by1, bx2, by2, 8,
            fill=btn_fill, outline=theme.BORDER_STRONG, width=1,
            tags=("switch",),
        )
        self.create_text(
            (bx1 + bx2) / 2, cy, text=t("切换"), fill=theme.TEXT,
            font=theme.font(theme.FS_BODY), tags=("switch",),
        )

        # 状态点 + 文案（紧贴按钮左侧，右对齐）
        text_item = self.create_text(
            bx1 - 16, cy, text=self._cli_text, anchor="e",
            fill=theme.TEXT_DIM, font=theme.font(theme.FS_SMALL),
        )
        tbox = self.bbox(text_item)
        if tbox:
            dot_x = tbox[0] - 10
            r = 4
            self.create_oval(
                dot_x - r, cy - r, dot_x + r, cy + r,
                fill=self._cli_color, outline="",
            )

    def _in_switch(self, x: float, y: float) -> bool:
        box = self._switch_box
        if not box:
            return False
        return box[0] <= x <= box[2] and box[1] <= y <= box[3]

    def _on_click(self, event) -> None:
        if self._in_switch(event.x, event.y) and callable(self._on_switch):
            self._on_switch()

    def _on_motion(self, event) -> None:
        hover = self._in_switch(event.x, event.y)
        try:
            self.configure(cursor="hand2" if hover else "")
        except tk.TclError:
            pass
        if hover != self._hover_switch:
            self._hover_switch = hover
            self._redraw()

    def refresh_theme(self) -> None:
        self._sync_height()
        try:
            self.configure(bg=theme.BG)
        except tk.TclError:  # pragma: no cover
            pass
        self._redraw()


class HeroBanner(tk.Canvas):
    """总览欢迎区：大标题 + 副标题 + 矢量显示器插画 + 带光晕的圆形主操作按钮。

    全部在 Canvas 上自绘（无图片资源）；主题切换由 ``refresh_theme()`` 重绘，
    点击圆形按钮触发 ``command``（总览的「全部启动」）。
    """

    HEIGHT = 200

    def __init__(self, master, *, title: str, subtitle: str = "",
                 action_text: str = "", command: Callable | None = None):
        super().__init__(master, height=self.HEIGHT, highlightthickness=0, bd=0,
                         bg=theme.BG)
        self._title = title
        self._subtitle = subtitle
        self._action_text = action_text
        self._command = command
        self._busy = False
        self._hover_btn = False
        self._action_box: tuple[float, float, float] | None = None
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)

    def set_busy(self, busy: bool) -> None:
        busy = bool(busy)
        if busy == self._busy:
            return
        self._busy = busy
        self._redraw()

    def refresh_theme(self) -> None:
        try:
            self.configure(bg=theme.BG)
        except tk.TclError:  # pragma: no cover
            pass
        self._redraw()

    def _redraw(self) -> None:
        try:
            w = max(1, int(self.winfo_width() or self.winfo_reqwidth()))
            h = int(float(self.cget("height")))
        except (tk.TclError, ValueError):  # pragma: no cover
            return
        self.delete("all")
        # 背景圆角卡片：渐变顶色与页面底色之间的柔和紫/蓝调
        card_bg = theme.mix(theme.GRADIENT_TOP, theme.BG, 0.35)
        card_line = theme.mix(theme.GRADIENT_TOP, theme.TEXT, 0.22)
        theme.rounded_rect(
            self, 0, 0, w, h - 1, 18,
            fill=card_bg, outline=card_line, width=1, tags=("card",),
        )
        # 卡片内的柔和装饰圆（低对比混色，完全留在圆角卡片范围内）
        decor = [
            (w - 170, 64, 78, theme.mix(card_bg, theme.HERO_GLOW, 0.20)),
            (w - 250, 142, 58, theme.mix(card_bg, theme.HERO_MONITOR, 0.14)),
        ]
        for cx, cy, rr, color in decor:
            self.create_oval(
                cx - rr, cy - rr, cx + rr, cy + rr,
                outline="", fill=color, tags=("decor",),
            )

        # 左：欢迎标题 + 说明
        pad = 34
        self.create_text(
            pad, 70, text=self._title, anchor="w",
            fill=theme.TEXT, font=theme.font(theme.FS_HERO, True),
        )
        if self._subtitle:
            self.create_text(
                pad, 110, text=self._subtitle, anchor="w",
                fill=theme.TEXT_DIM, font=theme.font(10),
            )
        # 细分隔线
        self.create_line(pad, 132, pad + 180, 132,
                         fill=theme.mix(card_bg, theme.TEXT_DIM, 0.35), width=1)

        # 右：显示器插画 + 圆形发光按钮
        cx = w - 190
        if cx < pad + 240:  # 极窄窗口：插画跟着右移并避免压住标题
            cx = pad + 240
        mon_w, mon_h = 156, 94
        my1 = 18
        # 屏体光晕
        for k in range(10, 0, -1):
            col = theme.mix(card_bg, theme.HERO_MONITOR, (1 - k / 10) * 0.55)
            self.create_oval(
                cx - mon_w / 2 - k * 2, my1 - k * 2,
                cx + mon_w / 2 + k * 2, my1 + mon_h + k * 2,
                outline=col, width=2,
            )
        # 显示器外框
        theme.rounded_rect(
            self, cx - mon_w / 2, my1, cx + mon_w / 2, my1 + mon_h, 14,
            fill=theme.HERO_MONITOR,
            outline=theme.mix(theme.HERO_MONITOR, "#FFFFFF", 0.45), width=2,
        )
        # 屏幕内屏
        theme.rounded_rect(
            self, cx - mon_w / 2 + 12, my1 + 12,
            cx + mon_w / 2 - 12, my1 + mon_h - 14, 8,
            fill=theme.HERO_MONITOR_INNER, outline="",
        )
        # 屏幕内的代码线条
        line_col = theme.mix(theme.HERO_MONITOR_INNER, "#FFFFFF", 0.55)
        for i, frac in enumerate((0.55, 0.40, 0.65)):
            ly = my1 + 26 + i * 13
            self.create_line(
                cx - mon_w / 2 + 24, ly,
                cx - mon_w / 2 + 24 + (mon_w - 48) * frac, ly,
                fill=line_col, width=3, capstyle="round",
            )
        # 底座支架
        stand_top = my1 + mon_h
        self.create_polygon(
            cx - 10, stand_top, cx + 10, stand_top,
            cx + 26, stand_top + 20, cx - 26, stand_top + 20,
            fill=theme.mix(theme.HERO_GLOW, theme.TEXT, 0.4),
            outline="", smooth=True,
        )

        # 圆形主操作按钮（光晕 + 实心圆）
        bx, by = cx, 148
        br = 29
        self._action_box = (bx, by, br)
        if not self._busy:
            for k in range(22, 0, -1):
                col = theme.mix(card_bg, theme.HERO_GLOW,
                                (1 - k / 22) * 0.70)
                rr = br + k * 1.5
                self.create_oval(
                    bx - rr, by - rr, bx + rr, by + rr,
                    outline=col, width=2, tags=("glow",),
                )
        fill = theme.BTN_PRESSED if self._busy else (
            theme.PRIMARY_DARK if self._hover_btn else theme.PRIMARY)
        text_fg = theme.TEXT_DIM if self._busy else "#FFFFFF"
        self.create_oval(
            bx - br, by - br, bx + br, by + br,
            fill=fill,
            outline=theme.mix(theme.PRIMARY, "#FFFFFF", 0.55), width=2,
            tags=("action",),
        )
        self.create_text(
            bx, by, text=self._action_text, fill=text_fg,
            font=theme.font(theme.FS_BODY, True), width=br * 2 - 2,
            justify="center", tags=("action", "action_text"),
        )

    def _in_action(self, x: float, y: float) -> bool:
        box = self._action_box
        if not box:
            return False
        cx, cy, r = box
        return (x - cx) ** 2 + (y - cy) ** 2 <= r ** 2

    def _on_click(self, event) -> None:
        if self._busy or not callable(self._command):
            return
        if self._in_action(event.x, event.y):
            self._command()

    def _on_motion(self, event) -> None:
        hover = (not self._busy) and self._in_action(event.x, event.y)
        try:
            self.configure(cursor="hand2" if hover else "")
        except tk.TclError:
            pass
        if hover != self._hover_btn:
            self._hover_btn = hover
            self._redraw()


class PageHeader:
    """页顶：左侧标题/副标题，右侧动作按钮容器。

    注意：面板里普遍写成 ``w.PageHeader(self, ...)`` 而不保存返回值。变量只由
    本对象持有时，实例一被 GC，``tk.StringVar`` 析构就删掉 Tcl 变量，标题在
    那个页面上变成空白——所以两个变量同时挂到 ``frame`` 上，让它活到控件销毁，
    且**不能用** ``frame.header = self`` 那种反向引用（循环引用会推迟到 gc 线程
    回收，反而刷出 ``main thread is not in main loop``）。
    """

    def __init__(self, master, *, title: str, subtitle: str = ""):
        self.frame = ttk.Frame(master)
        self.frame.pack(fill="x", pady=(0, theme.PAD_MD))
        left = ttk.Frame(self.frame)
        left.pack(side="left", fill="x", expand=True)
        self.title_var = tk.StringVar(value=title)
        self.subtitle_var = tk.StringVar(value=subtitle)
        self.frame.title_var = self.title_var
        self.frame.subtitle_var = self.subtitle_var
        ttk.Label(left, textvariable=self.title_var,
                  style="PageTitle.TLabel").pack(anchor="w")
        self.subtitle_lbl = ttk.Label(left, textvariable=self.subtitle_var,
                                      style="PageSub.TLabel")
        if subtitle:
            self.subtitle_lbl.pack(anchor="w", pady=(2, 0))
        self.actions = ttk.Frame(self.frame)
        self.actions.pack(side="right", padx=(theme.PAD_MD, 0))

    def set_subtitle(self, text: str) -> None:
        self.subtitle_var.set(text or "")
        if text:
            if not self.subtitle_lbl.winfo_ismapped():
                self.subtitle_lbl.pack(anchor="w", pady=(2, 0))
        else:
            self.subtitle_lbl.pack_forget()


class Toolbar:
    """工具栏：primary（Accent/Danger）→ secondary → overflow「更多」。"""

    def __init__(self, master, *, primary: Sequence[dict] | None = None,
                 secondary: Sequence[dict] | None = None,
                 overflow: Sequence[dict] | None = None,
                 overflow_label: str | None = None):
        self.frame = ttk.Frame(master)
        self.frame.pack(fill="x", pady=(0, theme.PAD_SM))
        self.buttons: list[ttk.Button] = []
        self._menu_btn: ttk.Menubutton | None = None
        self.overflow_menu: tk.Menu | None = None

        for spec in primary or ():
            self.buttons.append(self._add_button(spec, primary=True))
        for spec in secondary or ():
            self.buttons.append(self._add_button(spec, primary=False))
        if overflow:
            label = overflow_label if overflow_label is not None else t("更多")
            self._menu_btn = ttk.Menubutton(self.frame, text=label,
                                            style="Toolbar.TButton")
            self.overflow_menu = tk.Menu(self._menu_btn, tearoff=0)
            self._menu_btn["menu"] = self.overflow_menu
            for spec in overflow:
                cmd = spec.get("command")
                state = spec.get("state", "normal")
                self.overflow_menu.add_command(
                    label=spec.get("text", ""),
                    command=cmd if state != "disabled" else None,
                    state=state,
                )
            self._menu_btn.pack(side="left", padx=(0, theme.PAD_XS))

    def _add_button(self, spec: dict, *, primary: bool) -> ttk.Button:
        style = spec.get("style")
        if not style:
            kind = spec.get("kind", "accent" if primary else "normal")
            if kind == "danger":
                style = "Danger.TButton"
            elif kind == "accent" or primary:
                style = "Accent.TButton"
            else:
                style = "Toolbar.TButton"
        btn = ttk.Button(
            self.frame,
            text=spec.get("text", ""),
            command=spec.get("command"),
            style=style,
            state=spec.get("state", "normal"),
        )
        btn.pack(side="left", padx=(0, theme.PAD_XS))
        return btn


class EmptyState:
    """居中空态：短标题 + 说明 + 可选动作。"""

    # 内容用 place 居中，不参与几何请求（req 只有 1px）。给它一个最小高度，
    # 否则在没有兄弟控件撑高的容器里（总览的空列表）会塌成一条线、文字被裁掉。
    MIN_HEIGHT = 150

    def __init__(self, master, *, title: str, hint: str = "",
                 action_text: str = "", command: Callable | None = None,
                 action_style: str = "Accent.TButton"):
        self.frame = ttk.Frame(master, height=self.MIN_HEIGHT)
        inner = ttk.Frame(self.frame)
        inner.place(relx=0.5, rely=0.45, anchor="center")
        self.title_var = tk.StringVar(value=title)
        self.hint_var = tk.StringVar(value=hint)
        # 变量挂到 frame 上（理由同 PageHeader）：调用方丢弃本对象时标签不会变空
        self.frame.title_var = self.title_var
        self.frame.hint_var = self.hint_var
        # 空态徽标：柔和的圆角圆环 + 短横线，所有页面的空态视觉统一
        self._badge = tk.Canvas(inner, width=48, height=48, highlightthickness=0,
                                bd=0, bg=theme.BG)
        self._badge.pack(pady=(0, theme.PAD_SM))
        self._badge.refresh_theme = self._draw_badge
        self._draw_badge()
        ttk.Label(inner, textvariable=self.title_var,
                  style="EmptyTitle.TLabel").pack()
        self.hint_lbl = ttk.Label(inner, textvariable=self.hint_var,
                                  style="EmptyHint.TLabel",
                                  wraplength=420, justify="center")
        if hint:
            self.hint_lbl.pack(pady=(theme.PAD_XS, 0))
        self._btn: ttk.Button | None = None
        if action_text and command:
            self._btn = ttk.Button(inner, text=action_text, command=command,
                                   style=action_style)
            self._btn.pack(pady=(theme.PAD_MD, 0))

    def _draw_badge(self) -> None:
        try:
            self._badge.configure(bg=theme.BG)
            self._badge.delete("all")
        except tk.TclError:  # pragma: no cover
            return
        c = self._badge
        c.create_oval(4, 4, 44, 44, fill=theme.PANEL_ALT,
                      outline=theme.BORDER_STRONG, width=1)
        # 小卡片 / 空文档图标：圆角页 + 两条内容线
        theme.rounded_rect(c, 17, 13, 31, 35, 4, fill=theme.CARD_BG,
                           outline=theme.BORDER_STRONG, width=1)
        c.create_line(21, 21, 27, 21, fill=theme.PRIMARY, width=2,
                      capstyle="round")
        c.create_line(21, 27, 26, 27, fill=theme.TEXT_DIM, width=2,
                      capstyle="round")

    def show(self) -> None:
        self.frame.pack(fill="both", expand=True)

    def hide(self) -> None:
        self.frame.pack_forget()

    def set_text(self, title: str, hint: str = "") -> None:
        self.title_var.set(title)
        self.hint_var.set(hint or "")
        if hint:
            if not self.hint_lbl.winfo_ismapped():
                self.hint_lbl.pack(pady=(theme.PAD_XS, 0))
        else:
            self.hint_lbl.pack_forget()


class StatusPill(ttk.Label):
    """小状态胶囊（ok / warn / err / off）。"""

    def __init__(self, master, *, state: str = PILL_OFF, text: str = "", **kw):
        style = _PILL_STYLES.get(state, _PILL_STYLES[PILL_OFF])
        super().__init__(master, text=text, style=style, **kw)
        self._state = state

    def set_state(self, state: str, text: str | None = None) -> None:
        self._state = state if state in _PILL_STYLES else PILL_OFF
        self.configure(style=_PILL_STYLES[self._state])
        if text is not None:
            self.configure(text=text)


class HealthBanner:
    """一行健康结论横幅（底色随 ok/warn/err 变）。"""

    def __init__(self, master):
        self.frame = ttk.Frame(master, style="BannerOk.TFrame",
                               padding=(theme.PAD_MD, theme.PAD_SM))
        self.frame.pack(fill="x", pady=(0, theme.PAD_MD))
        self._var = tk.StringVar(value="")
        self.frame.health_var = self._var  # 同 PageHeader：让变量活到控件销毁
        self._pill = StatusPill(self.frame, state=PILL_OK, text="")
        self._pill.pack(side="left", padx=(0, theme.PAD_SM))
        self._label = ttk.Label(self.frame, textvariable=self._var,
                                style="BannerOk.TLabel")
        self._label.pack(side="left", fill="x", expand=True)

    def set(self, state: str, message: str, pill_text: str = "") -> None:
        st = state if state in _BANNER_FRAME else PILL_WARN
        self.frame.configure(style=_BANNER_FRAME[st])
        self._label.configure(style=_BANNER_LABEL[st])
        self._var.set(message)
        self._pill.set_state(st, pill_text or _default_pill_text(st))


def _default_pill_text(state: str) -> str:
    if state == PILL_OK:
        return t("健康")
    if state == PILL_ERR:
        return t("异常")
    if state == PILL_WARN:
        return t("告警")
    return t("未知")


def parse_metric_number(text: str) -> tuple[float, str] | None:
    """解析「数字 + 可选后缀」（如 ``12`` / ``12%`` / ``6.8``）。

    整串必须是「可选符号 + 数字 + 后缀」；空白会先 strip。无法解析返回 ``None``。
    """
    s = (text or "").strip()
    if not s:
        return None
    m = _METRIC_NUM_RE.match(s)
    if not m:
        return None
    try:
        num = float(m.group(1))
    except ValueError:
        return None
    return num, m.group(2)


def _format_metric_number(num: float, suffix: str, *, as_int: bool) -> str:
    if as_int:
        return f"{int(round(num))}{suffix}"
    # 保留最多 1 位小数，去掉无意义的 .0
    text = f"{num:.1f}".rstrip("0").rstrip(".")
    return f"{text}{suffix}"


class MetricCard:
    """仪表盘数字/状态卡（标签 + 大值 + 可选说明）。"""

    def __init__(self, master, *, label: str, value: str = "—",
                 hint: str = "", on_click: Callable | None = None,
                 value_var: tk.StringVar | None = None,
                 hint_var: tk.StringVar | None = None):
        self.frame = ttk.Frame(master, style="MetricCard.TFrame",
                               padding=theme.PAD_MD)
        self.label_var = tk.StringVar(value=label)
        # 可传入外部 StringVar，便于面板在 _render 里直接 .set()
        self.value_var = value_var if value_var is not None else tk.StringVar(value=value)
        self.hint_var = hint_var if hint_var is not None else tk.StringVar(value=hint)
        ttk.Label(self.frame, textvariable=self.label_var,
                  style="MetricLabel.TLabel").pack(anchor="w")
        self.value_lbl = ttk.Label(self.frame, textvariable=self.value_var,
                                   style="MetricValue.TLabel")
        self.value_lbl.pack(anchor="w", pady=(2, 0))
        self.hint_lbl = ttk.Label(self.frame, textvariable=self.hint_var,
                                  style="MetricHint.TLabel")
        # 外部 hint_var 始终占位，避免后续 .set 时还要手动 pack
        if hint or hint_var is not None:
            self.hint_lbl.pack(anchor="w", pady=(2, 0))
        self._on_click = on_click
        self._anim_after: str | None = None
        self._flash_after: str | None = None
        self._hint_flash_after: str | None = None
        if on_click:
            for widget in (self.frame, self.value_lbl, self.hint_lbl):
                widget.bind("<Button-1>", lambda e: on_click())
                try:
                    widget.configure(cursor="hand2")
                except tk.TclError:
                    pass

    def set(self, value: str, hint: str | None = None, *,
            animate: bool = True) -> None:
        """更新大值 / 说明。

        ``animate=True``（默认）时：纯数字缓动；非数字文案轻闪；hint 变化轻闪。
        值与 hint 都未变则短路，避免无意义重绘。
        """
        new_value = value if value is not None else ""
        old_value = self.value_var.get()
        hint_changed = False
        if hint is not None:
            old_hint = self.hint_var.get()
            hint_changed = (hint != old_hint)
            self._apply_hint(hint)
            if hint_changed and animate and hint:
                self._flash_hint()

        if new_value == old_value:
            return

        if not animate:
            self._cancel_anim()
            self.value_var.set(new_value)
            return

        old_num = parse_metric_number(old_value)
        new_num = parse_metric_number(new_value)
        if (old_num is not None and new_num is not None
                and old_num[1] == new_num[1]):
            self._animate_number(old_num[0], new_num[0], new_num[1],
                                 as_int=("." not in old_value
                                         and "." not in new_value))
            return

        self._cancel_anim()
        self.value_var.set(new_value)
        self._flash_value()

    def _apply_hint(self, hint: str) -> None:
        self.hint_var.set(hint)
        if hint:
            if not self.hint_lbl.winfo_ismapped():
                self.hint_lbl.pack(anchor="w", pady=(2, 0))
        else:
            self.hint_lbl.pack_forget()

    def _cancel_anim(self) -> None:
        if self._anim_after is not None:
            try:
                self.frame.after_cancel(self._anim_after)
            except (tk.TclError, ValueError):
                pass
            self._anim_after = None

    def _animate_number(self, start: float, end: float, suffix: str,
                        *, as_int: bool) -> None:
        self._cancel_anim()
        steps = max(1, _ANIM_MS // _ANIM_STEP_MS)
        state = {"i": 0}

        def tick() -> None:
            self._anim_after = None
            try:
                if not self.frame.winfo_exists():
                    return
            except tk.TclError:
                return
            state["i"] += 1
            i = state["i"]
            # ease-out：1 - (1-t)^3
            t = min(1.0, i / steps)
            eased = 1.0 - (1.0 - t) ** 3
            cur = start + (end - start) * eased
            self.value_var.set(_format_metric_number(cur, suffix, as_int=as_int))
            if i < steps:
                self._anim_after = self.frame.after(_ANIM_STEP_MS, tick)
            else:
                self.value_var.set(
                    _format_metric_number(end, suffix, as_int=as_int))
                self._flash_value()

        self._anim_after = self.frame.after(_ANIM_STEP_MS, tick)

    def _flash_value(self) -> None:
        if self._flash_after is not None:
            try:
                self.frame.after_cancel(self._flash_after)
            except (tk.TclError, ValueError):
                pass
            self._flash_after = None
        try:
            self.value_lbl.configure(style="MetricValueFlash.TLabel")
        except tk.TclError:
            return

        def restore() -> None:
            self._flash_after = None
            try:
                if self.value_lbl.winfo_exists():
                    self.value_lbl.configure(style="MetricValue.TLabel")
            except tk.TclError:
                pass

        self._flash_after = self.frame.after(_FLASH_MS, restore)

    def _flash_hint(self) -> None:
        if self._hint_flash_after is not None:
            try:
                self.frame.after_cancel(self._hint_flash_after)
            except (tk.TclError, ValueError):
                pass
            self._hint_flash_after = None
        try:
            self.hint_lbl.configure(style="MetricHintFlash.TLabel")
        except tk.TclError:
            return

        def restore() -> None:
            self._hint_flash_after = None
            try:
                if self.hint_lbl.winfo_exists():
                    self.hint_lbl.configure(style="MetricHint.TLabel")
            except tk.TclError:
                pass

        self._hint_flash_after = self.frame.after(_FLASH_MS, restore)

    def pack(self, **kw):
        return self.frame.pack(**kw)

    def grid(self, **kw):
        return self.frame.grid(**kw)

    def destroy(self) -> None:
        self._cancel_anim()
        for attr in ("_flash_after", "_hint_flash_after"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.frame.after_cancel(aid)
                except (tk.TclError, ValueError):
                    pass
                setattr(self, attr, None)
        try:
            self.frame.destroy()
        except tk.TclError:
            pass


def set_busy(widgets: Iterable[tk.Misc], busy: bool) -> None:
    """统一切换一组控件的 disabled/normal（忽略不支持 state 的控件）。"""
    state = "disabled" if busy else "normal"
    for w in widgets:
        try:
            w.configure(state=state)
        except tk.TclError:
            pass


def status_pill(master, *, state: str = PILL_OFF, text: str = "") -> StatusPill:
    """工厂：创建状态胶囊。"""
    return StatusPill(master, state=state, text=text)
