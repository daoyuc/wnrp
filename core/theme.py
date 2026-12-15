# -*- coding: utf-8 -*-
"""主题偏好：模式（浅色 / 深色 / 暗紫 / 跟随系统）与调色板。

设计要点
--------
- **不 import tkinter**：CLI、后台线程、崩溃守护进程都可安全使用；
  只有 ``ui/theme.py`` 负责把它应用到 ttk 样式与控件上。
- 模式持久化在 ``config.json`` 的 ``settings.theme``：
  ``light`` / ``dark`` / ``aurora`` / ``system``（默认 ``system`` = 跟随系统外观）。
- 调色板按「角色」命名（primary / bg / card_bg / text …），界面代码一律
  引用角色而不是具体色值，这样新增主题只需再给一份字典。
- 除表格 / 卡片等既有角色外，还包含外壳与总览插画角色（``gradient_top`` /
  ``gradient_bottom`` / ``sidebar_*`` / ``hero_*``）：浅色与深色也各自有一组，
  保证三套主题切换时外壳与页面视觉一起变。

新增主题：往 :data:`PALETTES` 加一份与 ``light`` 同键的字典即可。
"""
import os
import subprocess
import sys

LIGHT = "light"
DARK = "dark"
AURORA = "aurora"
SYSTEM = "system"
MODES = (LIGHT, DARK, AURORA, SYSTEM)
DEFAULT_MODE = SYSTEM

SETTING_KEY = "theme"


def _default_font() -> str:
    if sys.platform.startswith("win"):
        return "Microsoft YaHei"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


def _mono_font() -> str:
    if sys.platform.startswith("win"):
        return "Consolas"
    if sys.platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


FONT = _default_font()
MONO_FONT = _mono_font()

#: 每个主题的色板（键 = 角色名，界面代码只认角色）
#: 新增主题时保持两套键完全一致（tests/test_theme.py 有校验）。
#: ``border`` 为常规描边、``border_strong`` 用于分组框等需要更清晰边界的地方；
#: ``header_bg`` 为表头底色、``hover`` 为行/项悬停底色。
PALETTES: dict[str, dict[str, str]] = {
    LIGHT: {
        "primary": "#2563EB",
        "primary_dark": "#1D4ED8",
        "primary_light": "#EAF1FE",
        "bg": "#F4F6FA",
        "card_bg": "#FFFFFF",
        "text": "#1F2937",
        "text_dim": "#6B7280",
        "ok": "#15803D",
        "err": "#DC2626",
        "warn": "#D97706",
        "gray": "#9CA3AF",
        "log_bg": "#1B1F27",
        "log_fg": "#C9D1D9",
        "log_accent": "#79C0FF",
        "border": "#E3E8EF",
        "border_strong": "#CBD5E1",
        "row_alt": "#F8FAFC",
        "panel_alt": "#EDF1F7",
        "hl_bg": "#FFF3C4",
        "select_bg": "#DCE9FF",
        "btn_bg": "#FFFFFF",
        "btn_active": "#F1F5F9",
        "btn_pressed": "#E2E8F0",
        "tab_bg": "#E9EEF6",
        "header_bg": "#F1F5F9",
        "hover": "#F1F5F9",
        "success_bg": "#ECFDF5",
        "warn_bg": "#FFFBEB",
        "err_bg": "#FEF2F2",
        # 外壳（窗口顶栏 / 侧栏 / 渐变底）：底部与 bg 同色，内容区可无缝衔接
        "gradient_top": "#E9EEF9",
        "gradient_bottom": "#F4F6FA",
        "sidebar_bg": "#FFFFFF",
        "sidebar_outline": "#E3E8EF",
        "sidebar_group": "#6B7280",
        "sidebar_text": "#334155",
        "sidebar_item": "#DCE9FF",
        "sidebar_text_active": "#1D4ED8",
        # 总览欢迎区插画（显示器 + 光晕）
        "hero_monitor": "#2563EB",
        "hero_monitor_inner": "#60A5FA",
        "hero_glow": "#93B8FF",
    },
    DARK: {
        "primary": "#5B9BFF",
        "primary_dark": "#3D7FE8",
        "primary_light": "#26303F",
        "bg": "#1B1D21",
        "card_bg": "#24272C",
        "text": "#E6E9EF",
        # 次要文字与「禁用/未激活」在深底上需保持可读：原 #A0A7B4（5.6:1）与
        # #6E747D（3.4:1）用于 8~9px 小字时偏暗，整体上调一档。
        "text_dim": "#B4BBC7",
        "ok": "#57C777",
        "err": "#FF7B72",
        "warn": "#E3B341",
        "gray": "#8A929E",
        "log_bg": "#14161A",
        "log_fg": "#C8C8C8",
        "log_accent": "#79C0FF",
        "border": "#33383F",
        "border_strong": "#464C55",
        "row_alt": "#2A2E34",
        "panel_alt": "#202328",
        "hl_bg": "#4A3B00",
        "select_bg": "#33507E",
        "btn_bg": "#303439",
        "btn_active": "#3A3F46",
        "btn_pressed": "#464B53",
        "tab_bg": "#212429",
        "header_bg": "#21252B",
        "hover": "#2F333A",
        "success_bg": "#1A2E24",
        "warn_bg": "#2E2A1A",
        "err_bg": "#2E1F1F",
        "gradient_top": "#262B36",
        "gradient_bottom": "#1B1D21",
        "sidebar_bg": "#212429",
        "sidebar_outline": "#33383F",
        "sidebar_group": "#9AA3B0",
        "sidebar_text": "#D6DBE4",
        "sidebar_item": "#33507E",
        "sidebar_text_active": "#FFFFFF",
        "hero_monitor": "#5B9BFF",
        "hero_monitor_inner": "#7FB4FF",
        "hero_glow": "#6AA8FF",
    },
    # 第三套：暗紫（Aurora）—— 紫罗兰渐变 + 粉紫插画 + 柔和光晕按钮
    AURORA: {
        "primary": "#8C72E8",
        "primary_dark": "#7660CC",
        "primary_light": "#2E2748",
        "bg": "#1C1A30",
        "card_bg": "#252238",
        "text": "#F0ECFA",
        "text_dim": "#B9B0D4",
        "ok": "#6FD69A",
        "err": "#FF7E92",
        "warn": "#F2C14E",
        "gray": "#8E86A8",
        "log_bg": "#15131F",
        "log_fg": "#D6D0E8",
        "log_accent": "#C9B3FF",
        "border": "#3A3552",
        "border_strong": "#514A70",
        "row_alt": "#2A263E",
        "panel_alt": "#211E35",
        "hl_bg": "#4A3A12",
        "select_bg": "#4B3F7A",
        "btn_bg": "#2E2A46",
        "btn_active": "#383356",
        "btn_pressed": "#443E66",
        "tab_bg": "#201D33",
        "header_bg": "#262239",
        "hover": "#2D2945",
        "success_bg": "#1F3A2E",
        "warn_bg": "#3A311B",
        "err_bg": "#3D2230",
        "gradient_top": "#472F6B",
        "gradient_bottom": "#1C1A30",
        "sidebar_bg": "#332A52",
        "sidebar_outline": "#5A4D86",
        "sidebar_group": "#B3A7D8",
        "sidebar_text": "#E6DFF7",
        "sidebar_item": "#6A589C",
        "sidebar_text_active": "#FFFFFF",
        "hero_monitor": "#E44FA8",
        "hero_monitor_inner": "#F06BB8",
        "hero_glow": "#9F7CD8",
    },
}

# 与色板无关、所有主题共享的字体角色
_SHARED = {"font": FONT, "mono_font": MONO_FONT}


def normalize(mode, default: str = DEFAULT_MODE) -> str:
    """把任意输入（含别名）规整为 ``light`` / ``dark`` / ``aurora`` / ``system``。"""
    m = str(mode or "").strip().lower()
    if m in ("system", "auto", "os", "follow", ""):
        return SYSTEM
    if m in ("dark", "black", "night"):
        return DARK
    if m in ("light", "white", "day"):
        return LIGHT
    if m in ("aurora", "purple", "violet", "midnight", "dark_purple", "暗紫"):
        return AURORA
    return default


def system_prefers_dark() -> bool | None:
    """系统当前是否为深色外观；无法判断返回 ``None``（此时按浅色处理）。

    - macOS：``defaults read -g AppleInterfaceStyle``（浅色时该键不存在）；
    - Windows：注册表 ``AppsUseLightTheme``（0 = 深色）；
    - Linux：``gsettings`` 的 ``color-scheme`` / ``GTK_THEME`` 环境变量。
    """
    if sys.platform == "darwin":
        try:
            cp = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=3,
            )
            if cp.returncode != 0:
                return False  # 键不存在 = 浅色
            return cp.stdout.strip().lower().startswith("dark")
        except (OSError, subprocess.SubprocessError):
            return None
    if sys.platform.startswith("win"):
        try:
            import winreg

            with winreg.OpenKey(  # type: ignore[attr-defined]
                winreg.HKEY_CURRENT_USER,  # type: ignore[attr-defined]
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")  # type: ignore[attr-defined]
                return int(value) == 0
        except Exception:  # noqa: BLE001
            return None
    env = os.environ.get("GTK_THEME", "")
    if "dark" in env.lower():
        return True
    try:
        cp = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
            capture_output=True, text=True, timeout=3,
        )
        if cp.returncode == 0 and "dark" in cp.stdout.lower():
            return True
        if cp.returncode == 0:
            return False
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def resolve(mode=None, system_dark: bool | None = None) -> str:
    """把模式解析为实际生效的主题名（``light`` / ``dark``）。"""
    m = normalize(mode or DEFAULT_MODE)
    if m != SYSTEM:
        return m
    dark = system_dark if system_dark is not None else system_prefers_dark()
    return DARK if dark else LIGHT


def palette(mode=None) -> dict[str, str]:
    """返回（已解析的）调色板副本，含 ``font`` / ``mono_font``。"""
    name = resolve(mode)
    out = dict(PALETTES.get(name, PALETTES[LIGHT]))
    out.update(_SHARED)
    out["name"] = name
    return out


def role_values(mode=None) -> set[str]:
    """返回该主题用到的全部色值（用于切换时建立 旧色 → 新色 映射）。"""
    return {v for k, v in palette(mode).items() if k not in ("name",)}


def get_mode(config=None) -> str:
    """读取当前主题模式（未保存时返回默认 ``system``）。"""
    if config is None:
        return DEFAULT_MODE
    return normalize(config.get_setting(SETTING_KEY, DEFAULT_MODE))


def set_mode(config, mode) -> str:
    """持久化主题模式，返回规整后的模式名。"""
    m = normalize(mode)
    config.set_setting(SETTING_KEY, m)
    return m


# 主题名（供 UI 下拉/菜单展示；键为英文稳定值，展示名由 i18n 翻译）
MODE_LABELS = {
    LIGHT: "浅色",
    DARK: "深色",
    AURORA: "暗紫",
    SYSTEM: "跟随系统",
}
