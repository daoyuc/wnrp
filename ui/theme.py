# -*- coding: utf-8 -*-
"""界面主题：调色板（动态）+ ttk 样式 + 热切换。

用法
----
- 取颜色一律走**角色名**，且通过模块属性访问（不要 from-import 固定值）：::

      from . import theme
      tk.Label(master, background=theme.CARD_BG, foreground=theme.TEXT)

  ``theme.CARD_BG`` 由模块级 ``__getattr__``（PEP 562）按**当前**主题求值，
  因此切换主题后新建的窗口/控件自动用新色；已存在的控件由
  :func:`apply_mode` 递归刷新。

- 切换主题（立即生效，无需重启）::

      theme.apply_mode(root, "dark")     # 或 "light" / "system"

- 无法自动刷新的内容（Canvas 自绘、Treeview 的 tag 配色），由所在控件
  实现 ``refresh_theme(self)`` 方法，切换时会被自动调用。

角色一览见 ``core/theme.py`` 的 ``PALETTES``。
"""
import sys
import tkinter as tk
from tkinter import ttk

from core import theme as prefs

# 与主题无关的字体角色（直接暴露，方便静态检查）
FONT: str = prefs.FONT
MONO_FONT: str = prefs.MONO_FONT

# 字号层级（同一处定义，改这里即可整体放大/缩小）
FS_HERO = 24      # 总览欢迎区大标题
FS_DISPLAY = 20   # 仪表盘大数字（仅总览等少数位置）
FS_TITLE = 15     # 页签内主标题
FS_SECTION = 10   # 分组标题 / 表格表头
FS_BODY = 9       # 正文 / 按钮 / 表格行
FS_SMALL = 8      # 辅助说明

# 间距层级（避免各处硬编码 6/10/14 造成视觉节奏不一致）
PAD_XS = 4
PAD_SM = 6
PAD_MD = 10
PAD_LG = 14
PAD_XL = 18

# 当前生效的主题名与调色板（由 set_mode / apply_mode 更新）
_current: str = prefs.LIGHT
_pal: dict[str, str] = {}
_listeners: list = []
# macOS 透明标题栏（fullsizecontent）是否已启用；需在 geometry() 之前设置
_FULLSIZE: bool = False

# 需要随主题改写的控件选项（不存在该选项的控件会抛 TclError，跳过即可）
_COLOR_OPTS = (
    "background", "foreground", "activebackground", "activeforeground",
    "disabledforeground", "highlightbackground", "highlightcolor",
    "selectcolor", "insertbackground", "readonlybackground", "troughcolor",
)
# 这些选项在 ttk 上是「空字符串 = 未设置」，不做替换
_TEXT_TAGS = ("foreground", "background")


def __getattr__(name: str):
    """按当前主题返回色板角色值（PEP 562 模块级属性钩子）。"""
    key = name.lower()
    if key in _pal:
        return _pal[key]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def mono(size: int = 9, bold: bool = False):
    """等宽字体元组（日志 / 配置预览统一用它，避免硬编码 Consolas/Menlo）。"""
    return (MONO_FONT, size, "bold") if bold else (MONO_FONT, size)


def font(size: int = FS_BODY, bold: bool = False):
    """正文字体元组（界面各处统一走它，便于整体调节字号）。"""
    return (FONT, size, "bold") if bold else (FONT, size)


def divider(master, orient: str = "horizontal"):
    """1px 分隔线（颜色随主题；切换时由颜色映射自动刷新）。"""
    if orient == "horizontal":
        return ttk.Frame(master, style="Divider.TFrame", height=1)
    return ttk.Frame(master, style="Divider.TFrame", width=1)


def accent_bar(master):
    """左侧强调色竖条（卡片/标题区用它做视觉锚点）。"""
    return ttk.Frame(master, style="Accent.TFrame", width=4)


def current_mode() -> str:
    """当前主题名（``light`` / ``dark``）。"""
    return _current


def is_dark() -> bool:
    return _current in (prefs.DARK, prefs.AURORA)


def is_aurora() -> bool:
    return _current == prefs.AURORA


def is_fullsize() -> bool:
    """macOS 透明标题栏是否生效（Windows 保留原生标题栏，恒为 False）。"""
    return _FULLSIZE


def titlebar_inset() -> int:
    """窗口顶部需要为透明标题栏红绿灯让出的高度（非 macOS 为 0）。"""
    return 28 if _FULLSIZE else 0


def window_inset(win: tk.Misc) -> int:
    """按控件所在顶层窗口判断是否需要透明标题栏留白（避免全局状态串窗口）。"""
    try:
        top = win.winfo_toplevel()
    except tk.TclError:  # pragma: no cover
        return 0
    return 28 if getattr(top, "_fullsize", False) else 0


def enable_fullsize(win: tk.Misc) -> bool:
    """macOS：透明标题栏、内容延伸到标题栏下方、保留系统圆角。

    必须在 ``geometry()`` 之前调用（否则窗口会被 Tk 重置成 200x200）。
    只在 macOS + Tk 9+ 且属性可用时启用；Windows / Linux 与旧版 Tk 静默跳过，
    保留原生标题栏（观感分叉是已接受的取舍）。
    """
    global _FULLSIZE
    _FULLSIZE = False
    if sys.platform != "darwin":
        return False
    try:
        major = int(str(win.tk.eval("info patchlevel")).split(".")[0])
    except Exception:  # noqa: BLE001
        major = 0
    if major < 9:
        return False
    try:
        win.wm_attributes(
            "-stylemask",
            "titled fullsizecontent closable miniaturizable resizable",
        )
    except tk.TclError:
        return False
    _FULLSIZE = True
    return True


def mix(color_a: str, color_b: str, ratio: float) -> str:
    """线性混合两个 ``#RRGGBB`` 颜色（ratio=0 取 a，1 取 b）。"""
    f = max(0.0, min(1.0, float(ratio)))
    try:
        a = (int(color_a[1:3], 16), int(color_a[3:5], 16), int(color_a[5:7], 16))
        b = (int(color_b[1:3], 16), int(color_b[3:5], 16), int(color_b[5:7], 16))
    except (ValueError, TypeError):
        return color_a
    return "#%02x%02x%02x" % (
        int(round(a[0] + (b[0] - a[0]) * f)),
        int(round(a[1] + (b[1] - a[1]) * f)),
        int(round(a[2] + (b[2] - a[2]) * f)),
    )


def rounded_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float,
                 r: float, **kw):
    """Canvas 圆角矩形（光滑多边形近似；无描边时 outline="")。"""
    r = max(0.0, min(r, abs(x2 - x1) / 2, abs(y2 - y1) / 2))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1, x1 + r, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kw)


def draw_gradient(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float,
                  top: str, bottom: str, *, tags=("gradient",)) -> None:
    """在 Canvas 上画竖直线性渐变（逐像素线段，实测量级 ~20ms/860px）。"""
    height = max(1, int(round(y2 - y1)))
    for i in range(height):
        f = i / max(1, height - 1)
        canvas.create_line(x1, y1 + i, x2, y1 + i, tags=tags,
                           fill=mix(top, bottom, f))


def palette() -> dict[str, str]:
    """返回当前调色板副本。"""
    return dict(_pal)


def on_change(callback) -> None:
    """注册主题切换回调（签名 ``cb(mode: str)``）。"""
    if callback not in _listeners:
        _listeners.append(callback)


def set_mode(mode=None) -> str:
    """只切换内部调色板（不刷新界面）；返回生效的主题名。"""
    global _current, _pal
    _current = prefs.resolve(mode if mode is not None else _current)
    _pal = prefs.palette(_current)
    return _current


# --------------------------------------------------------------------------- #
# ttk 样式
# --------------------------------------------------------------------------- #
def setup_style(root: tk.Misc) -> ttk.Style:
    """把当前调色板应用到 ``root`` 的 ttk 样式上（可重复调用）。"""
    p = _pal or set_mode()
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", font=font(FS_BODY), background=p["bg"], foreground=p["text"])
    style.configure("TFrame", background=p["bg"])
    style.configure("TLabel", background=p["bg"], foreground=p["text"])

    # 结构类：分隔线 / 强调竖条 / 描边卡片
    style.configure("Divider.TFrame", background=p["border"], borderwidth=0)
    style.configure("Accent.TFrame", background=p["primary"], borderwidth=0)
    style.configure("Card.TFrame", background=p["card_bg"])
    style.configure("Panel.TFrame", background=p["card_bg"], borderwidth=1,
                    relief="solid", bordercolor=p["border"])

    # 标题 / 说明 / 分区 / 状态栏
    style.configure("Title.TLabel", font=font(FS_TITLE, True),
                    foreground=p["text"], background=p["card_bg"])
    style.configure("SubTitle.TLabel", font=font(FS_BODY),
                    foreground=p["text_dim"], background=p["card_bg"])
    style.configure("Section.TLabel", font=font(FS_SECTION, True),
                    foreground=p["text"], background=p["bg"])
    style.configure("Status.TLabel", font=font(FS_BODY),
                    foreground=p["text_dim"], background=p["bg"])
    style.configure("Status.TFrame", background=p["bg"])
    # 状态栏内的可点击徽标（崩溃告警 / 新版本提示）
    style.configure("Alert.Status.TLabel", font=font(FS_BODY, True),
                    foreground=p["err"], background=p["bg"])
    style.configure("Link.Status.TLabel", font=font(FS_BODY, True),
                    foreground=p["primary"], background=p["bg"])
    # 状态栏整机内存槽位：等宽字体避免数值跳动时抖动，弱化色不抢告警徽标
    style.configure("Memory.Status.TLabel", font=mono(FS_SMALL),
                    foreground=p["text_dim"], background=p["bg"])
    # 卡片上的强调/弱化文本（标题区、分组内）
    style.configure("Card.TLabel", background=p["card_bg"], foreground=p["text"])
    style.configure("CardBold.TLabel", font=font(FS_BODY, True),
                    background=p["card_bg"], foreground=p["text"])
    style.configure("CardDim.TLabel", font=font(FS_BODY),
                    background=p["card_bg"], foreground=p["text_dim"])
    style.configure("Dot.TLabel", font=font(12), background=p["card_bg"],
                    foreground=p["gray"])
    style.configure("Mono.TLabel", font=mono(FS_BODY), background=p["card_bg"],
                    foreground=p["text"])
    style.configure("Display.TLabel", font=font(FS_DISPLAY, True),
                    background=p["card_bg"], foreground=p["text"])
    # 应用栏（主窗口顶部）：刻意比「页面标题」弱一级 —— 产品名与根目录只做定位，
    # 每屏的焦点应是页面标题（PageTitle）。原先这里是白卡片 + 强调竖条 + 15px 粗标题，
    # 与页面标题同级抢焦点，看起来像一屏有两个标题。
    style.configure("AppTitle.TLabel", font=font(12, True),
                    background=p["bg"], foreground=p["text_dim"])
    style.configure("BarDot.TLabel", font=font(12), background=p["bg"],
                    foreground=p["gray"])
    style.configure("BarText.TLabel", font=font(FS_SMALL, True), background=p["bg"],
                    foreground=p["text_dim"])
    style.configure("PageTitle.TLabel", font=font(FS_TITLE, True),
                    background=p["bg"], foreground=p["text"])
    style.configure("PageSub.TLabel", font=font(FS_BODY),
                    background=p["bg"], foreground=p["text_dim"])
    style.configure("EmptyTitle.TLabel", font=font(FS_SECTION, True),
                    background=p["bg"], foreground=p["text"])
    style.configure("EmptyHint.TLabel", font=font(FS_BODY),
                    background=p["bg"], foreground=p["text_dim"])
    # 状态胶囊（ok / warn / err / off）
    style.configure("PillOk.TLabel", font=font(FS_SMALL, True),
                    background=p["success_bg"], foreground=p["ok"],
                    padding=(8, 3))
    style.configure("PillWarn.TLabel", font=font(FS_SMALL, True),
                    background=p["warn_bg"], foreground=p["warn"],
                    padding=(8, 3))
    style.configure("PillErr.TLabel", font=font(FS_SMALL, True),
                    background=p["err_bg"], foreground=p["err"],
                    padding=(8, 3))
    style.configure("PillOff.TLabel", font=font(FS_SMALL, True),
                    background=p["panel_alt"], foreground=p["text_dim"],
                    padding=(8, 3))
    style.configure("MetricCard.TFrame", background=p["card_bg"],
                    borderwidth=1, relief="solid", bordercolor=p["border"])
    style.configure("MetricLabel.TLabel", font=font(FS_SMALL),
                    background=p["card_bg"], foreground=p["text_dim"])
    style.configure("MetricValue.TLabel", font=font(FS_TITLE, True),
                    background=p["card_bg"], foreground=p["text"])
    # 数值/状态更新时的短暂高亮（MetricCard 动画用，约 180ms）
    style.configure("MetricValueFlash.TLabel", font=font(FS_TITLE, True),
                    background=p["card_bg"], foreground=p["primary"])
    style.configure("MetricHint.TLabel", font=font(FS_SMALL),
                    background=p["card_bg"], foreground=p["text_dim"])
    style.configure("MetricHintFlash.TLabel", font=font(FS_SMALL),
                    background=p["card_bg"], foreground=p["primary"])
    style.configure("BannerOk.TFrame", background=p["success_bg"])
    style.configure("BannerWarn.TFrame", background=p["warn_bg"])
    style.configure("BannerErr.TFrame", background=p["err_bg"])
    style.configure("BannerOk.TLabel", font=font(FS_BODY, True),
                    background=p["success_bg"], foreground=p["ok"])
    style.configure("BannerWarn.TLabel", font=font(FS_BODY, True),
                    background=p["warn_bg"], foreground=p["warn"])
    style.configure("BannerErr.TLabel", font=font(FS_BODY, True),
                    background=p["err_bg"], foreground=p["err"])
    # 数据库访问模式徽标：读写 = 红色强调（有写入风险）；只读 = 中性胶囊
    style.configure("ModeRW.TLabel", font=font(FS_SMALL, True),
                    background=p["err_bg"], foreground=p["err"], padding=(8, 3))
    style.configure("ModeRO.TLabel", font=font(FS_SMALL, True),
                    background=p["card_bg"], foreground=p["text_dim"], padding=(8, 3))

    # 按钮：常规按钮带细描边，主/危按钮为实心（层级更清楚）
    style.configure("TButton", font=font(FS_BODY), padding=(12, 6),
                    background=p["btn_bg"], foreground=p["text"],
                    borderwidth=1, bordercolor=p["border_strong"],
                    focuscolor=p["primary_light"])
    style.map("TButton",
              background=[("active", p["btn_active"]), ("pressed", p["btn_pressed"]),
                          ("disabled", p["btn_pressed"])],
              foreground=[("disabled", p["text_dim"])],
              bordercolor=[("focus", p["primary"])])
    # 密集工具栏（按钮超过 8 个的操作条）用更紧凑的内边距
    style.configure("Toolbar.TButton", padding=(9, 4))

    # 实心按钮的禁用态：必须同时指定背景与前景色。此前只把背景映射成 gray，
    # 前景落到 clam 默认 #999999 —— 灰底灰字（对比度 1.1:1），PHP 页未选中版本时
    # 「启动/停止/重启」看起来就是三个没有文字的空灰块。
    style.configure("Accent.TButton", font=font(FS_BODY, True), padding=(18, 8),
                    background=p["primary"], foreground="#FFFFFF", borderwidth=0,
                    focuscolor=p["primary_light"])
    style.map("Accent.TButton",
              background=[("active", p["primary_dark"]),
                          ("pressed", p["primary_dark"]),
                          ("disabled", p["btn_pressed"])],
              foreground=[("disabled", p["text_dim"])])

    style.configure("Danger.TButton", font=font(FS_BODY, True), padding=(18, 8),
                    background=p["err"], foreground="#FFFFFF", borderwidth=0,
                    focuscolor=p["primary_light"])
    style.map("Danger.TButton",
              background=[("active", p["err"]), ("pressed", p["err"]),
                          ("disabled", p["btn_pressed"])],
              foreground=[("disabled", p["text_dim"])])

    # 影响面大但不必常驻抢眼的危险操作（总览「全部停止」）：描边红字，
    # 不给它和主操作（「全部启动」实心）同等的视觉权重，hover 才出淡红底。
    style.configure("DangerOutline.TButton", font=font(FS_BODY, True), padding=(18, 8),
                    background=p["btn_bg"], foreground=p["err"],
                    borderwidth=1, bordercolor=p["err"], focuscolor=p["err_bg"])
    style.map("DangerOutline.TButton",
              background=[("active", p["err_bg"]), ("pressed", p["err_bg"]),
                          ("disabled", p["btn_pressed"])],
              foreground=[("active", p["err"]), ("pressed", p["err"]),
                          ("disabled", p["text_dim"])],
              bordercolor=[("disabled", p["border_strong"]),
                           ("active", p["err"])])

    # 页签：选中项用强调色描边 + 卡片底色（未选中压暗，减少噪声）
    style.configure("TNotebook", background=p["bg"], borderwidth=1,
                    bordercolor=p["border"], tabmargins=(8, 6, 8, 0))
    style.configure("TNotebook.Tab", font=font(FS_BODY), padding=(18, 8),
                    background=p["tab_bg"], foreground=p["text_dim"],
                    borderwidth=1, bordercolor=p["border"], lightcolor=p["bg"])
    style.map("TNotebook.Tab",
              background=[("selected", p["card_bg"]), ("active", p["hover"])],
              foreground=[("selected", p["primary"])],
              bordercolor=[("selected", p["primary"])],
              lightcolor=[("selected", p["card_bg"])])

    # 左侧竖向导航（自绘侧栏见 ui/nav.py）：保留 Nav.* 样式供兼容与未迁移控件使用，
    # 颜色统一走调色板的 sidebar_* 角色。
    style.configure("Nav.TFrame", background=p["sidebar_bg"])
    style.configure("Nav.TLabel", font=font(FS_SMALL), background=p["sidebar_bg"],
                    foreground=p["text_dim"])
    style.configure("NavGroup.TLabel", font=font(FS_SMALL, True),
                    background=p["sidebar_bg"], foreground=p["sidebar_group"])
    style.configure("Nav.Treeview", font=font(FS_BODY), rowheight=30,
                    background=p["sidebar_bg"], fieldbackground=p["sidebar_bg"],
                    foreground=p["sidebar_text"], borderwidth=0, relief="flat")
    style.map("Nav.Treeview",
              background=[("selected", p["sidebar_item"])],
              foreground=[("selected", p["sidebar_text_active"])])
    # 分组行更弱：小字 + 弱化色，让页面项成为视觉主体
    style.configure("NavGroup.Treeview", font=font(FS_SMALL, True),
                    rowheight=26, background=p["sidebar_bg"],
                    fieldbackground=p["sidebar_bg"], foreground=p["sidebar_group"],
                    borderwidth=0, relief="flat")

    # 表格：表头独立底色 + 底部描边，行高略放宽；斑马纹由各面板用 odd/even tag 实现
    style.configure("Treeview", font=font(FS_BODY), rowheight=30,
                    background=p["card_bg"], fieldbackground=p["card_bg"],
                    foreground=p["text"], borderwidth=0, relief="flat")
    style.configure("Treeview.Heading", font=font(FS_SECTION, True),
                    background=p["header_bg"], foreground=p["text_dim"],
                    padding=(10, 7), borderwidth=0, relief="flat")
    style.map("Treeview",
              background=[("selected", p["select_bg"])],
              foreground=[("selected", p["text"])])
    style.map("Treeview.Heading", background=[("active", p["hover"])])

    # 分帧容器：分组标题用正文色 + 强调色左侧留白
    style.configure("TLabelframe", background=p["bg"], bordercolor=p["border_strong"],
                    relief="solid", borderwidth=1, padding=12)
    style.configure("TLabelframe.Label", font=font(FS_SECTION, True),
                    foreground=p["text"], background=p["bg"])
    # 卡片底色的分组框（关于页：整页为卡片，分组框需与卡片同色）
    style.configure("Card.TLabelframe", background=p["card_bg"],
                    bordercolor=p["border"], relief="solid", borderwidth=1, padding=12)
    style.configure("Card.TLabelframe.Label", font=font(FS_SECTION, True),
                    foreground=p["text"], background=p["card_bg"])

    # 输入类：统一描边 + 聚焦时强调色
    style.configure("TEntry", fieldbackground=p["card_bg"], foreground=p["text"],
                    padding=(10, 6), insertcolor=p["text"],
                    bordercolor=p["border_strong"], lightcolor=p["card_bg"], borderwidth=1)
    style.map("TEntry", bordercolor=[("focus", p["primary"])],
              lightcolor=[("focus", p["card_bg"])])
    style.configure("TCombobox", fieldbackground=p["card_bg"], foreground=p["text"],
                    background=p["card_bg"], arrowcolor=p["text"],
                    bordercolor=p["border_strong"], lightcolor=p["card_bg"],
                    padding=(6, 4))
    style.map("TCombobox", fieldbackground=[("readonly", p["card_bg"])],
              foreground=[("readonly", p["text"])],
              selectbackground=[("readonly", p["select_bg"])],
              selectforeground=[("readonly", p["text"])],
              bordercolor=[("focus", p["primary"])])
    style.configure("TSpinbox", fieldbackground=p["card_bg"], foreground=p["text"],
                    background=p["card_bg"], bordercolor=p["border_strong"],
                    arrowcolor=p["text"], padding=(6, 4))
    style.map("TSpinbox", bordercolor=[("focus", p["primary"])])
    style.configure("Card.TCheckbutton", background=p["card_bg"], foreground=p["text"],
                    indicatorcolor=p["card_bg"], focuscolor=p["card_bg"])
    style.map("Card.TCheckbutton",
              background=[("active", p["card_bg"])],
              indicatorcolor=[("selected", p["primary"])])
    style.configure("TCheckbutton", background=p["bg"], foreground=p["text"],
                    indicatorcolor=p["card_bg"], focuscolor=p["bg"])
    style.map("TCheckbutton",
              background=[("active", p["bg"])],
              indicatorcolor=[("selected", p["primary"])])
    style.configure("TRadiobutton", background=p["bg"], foreground=p["text"],
                    indicatorcolor=p["card_bg"], focuscolor=p["bg"])
    style.map("TRadiobutton",
              background=[("active", p["bg"])],
              indicatorcolor=[("selected", p["primary"])])
    style.configure("TProgressbar", background=p["primary"], troughcolor=p["panel_alt"],
                    bordercolor=p["border"], thickness=8, lightcolor=p["primary"])

    # 滚动条：细条 + 无描边（不与内容抢视觉）
    for orient in ("Vertical", "Horizontal"):
        style.configure(f"{orient}.TScrollbar", background=p["btn_bg"],
                        troughcolor=p["panel_alt"], bordercolor=p["panel_alt"],
                        arrowcolor=p["text_dim"], borderwidth=0,
                        width=10, arrowsize=12)
        style.map(f"{orient}.TScrollbar",
                  background=[("active", p["btn_active"]), ("pressed", p["btn_pressed"])])
    try:
        # 原生下拉列表（Combobox 的 popdown 是原生 Listbox，只能用 option 数据库设置）
        root.option_add("*TCombobox*Listbox.background", p["card_bg"])
        root.option_add("*TCombobox*Listbox.foreground", p["text"])
        root.option_add("*TCombobox*Listbox.selectBackground", p["select_bg"])
        root.option_add("*TCombobox*Listbox.selectForeground", p["text"])
        if sys.platform.startswith("win"):
            # macOS 的菜单是系统原生绘制，设置无效也无副作用
            root.option_add("*Menu.background", p["card_bg"])
            root.option_add("*Menu.foreground", p["text"])
            root.option_add("*Menu.activeBackground", p["select_bg"])
            root.option_add("*Menu.activeForeground", p["text"])
    except tk.TclError:
        pass

    return style


# --------------------------------------------------------------------------- #
# 热切换
# --------------------------------------------------------------------------- #
def _iter_widgets(w: tk.Misc):
    yield w
    try:
        children = list(w.winfo_children())
    except Exception:  # noqa: BLE001
        return
    for child in children:
        yield from _iter_widgets(child)


def _refresh_widget(w: tk.Misc, mapping: dict[str, str]) -> None:
    """把控件上命中「旧主题色」的颜色选项改写成新主题色。"""
    for opt in _COLOR_OPTS:
        try:
            val = w.cget(opt)  # type: ignore[arg-type]
        except (tk.TclError, TypeError, AttributeError):
            continue
        if isinstance(val, str) and val in mapping:
            try:
                w.configure({opt: mapping[val]})  # type: ignore[arg-type]
            except tk.TclError:
                pass
    # Text 的 tag 配色（日志高亮等）无法从控件选项推断，单独处理
    if isinstance(w, tk.Text):
        for tag in w.tag_names():
            if tag == "sel":
                continue
            for opt in _TEXT_TAGS:
                try:
                    val = w.tag_cget(tag, opt)
                except tk.TclError:
                    continue
                if isinstance(val, str) and val in mapping:
                    try:
                        w.tag_configure(tag, **{opt: mapping[val]})
                    except tk.TclError:
                        pass


def apply_mode(root: tk.Misc, mode=None) -> str:
    """切换主题并立即刷新界面（含已打开的 Toplevel）。

    步骤：更新调色板 → 重建 ttk 样式 → 递归改写原生控件颜色 →
    调用各控件的 ``refresh_theme()`` 钩子（Canvas 自绘 / Treeview tag）。
    """
    old = dict(_pal)
    new_mode = set_mode(mode)
    setup_style(root)

    mapping: dict[str, str] = {}
    if old:
        cur = prefs.palette(new_mode)
        for key, old_val in old.items():
            new_val = cur.get(key)
            if new_val and new_val != old_val:
                mapping[old_val] = new_val
    if mapping:
        for w in _iter_widgets(root):
            try:
                _refresh_widget(w, mapping)
            except Exception:  # noqa: BLE001
                continue

    # 自绘内容（Canvas / Treeview tag）由控件自己重绘
    for w in _iter_widgets(root):
        hook = getattr(w, "refresh_theme", None)
        if callable(hook):
            try:
                hook()
            except Exception:  # noqa: BLE001
                pass

    for cb in list(_listeners):
        try:
            cb(new_mode)
        except Exception:  # noqa: BLE001
            pass
    return new_mode


# 导入即按默认（跟随系统）初始化
set_mode(prefs.DEFAULT_MODE)

THEME_MODES = (prefs.LIGHT, prefs.DARK, prefs.AURORA, prefs.SYSTEM)


def theme_label(mode: str) -> str:
    """外观模式的展示名（经 i18n 翻译）。主窗口菜单用它，不必为此加载设置页。"""
    from core.i18n import t
    return t(prefs.MODE_LABELS.get(prefs.normalize(mode), "跟随系统"))
