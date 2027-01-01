# -*- coding: utf-8 -*-
"""主窗口菜单栏与主题 / 语言切换。"""
import tkinter as tk
from core import theme as theme_prefs
from core.i18n import available_languages, t
from . import theme
from .theme import THEME_MODES, theme_label


class MenuMixin:
    """主窗口菜单栏与主题 / 语言切换。由 MainWindow 组合使用（见 main_window.py）。"""

    # ------------------------------------------------------------------ #
    def _build_menubar(self) -> None:
        """顶部菜单栏：外观主题（立即生效）+ 界面语言（重启后生效）。"""
        menubar = tk.Menu(self)
        # 外观：浅色 / 深色 / 暗紫 / 跟随系统 —— 切换后立即重刷整个界面
        theme_menu = tk.Menu(menubar, tearoff=0)
        self._theme_var = tk.StringVar(value=theme_prefs.get_mode(self.config))
        for mode in THEME_MODES:
            theme_menu.add_radiobutton(
                label=theme_label(mode), value=mode, variable=self._theme_var,
                command=lambda m=mode: self._on_theme_selected(m),
            )
        menubar.add_cascade(label=t("外观"), menu=theme_menu)
        lang_menu = tk.Menu(menubar, tearoff=0)
        self._lang_var = tk.StringVar(value=self.config.get_lang())
        for code, name in available_languages().items():
            lang_menu.add_radiobutton(
                label=name, value=code, variable=self._lang_var,
                command=lambda c=code: self._on_lang_selected(c),
            )
        menubar.add_cascade(label=t("语言"), menu=lang_menu)
        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label=t("检查更新"), command=self.open_update_dialog)
        help_menu.add_command(label=t("下载缓存目录"), command=self._open_update_dir)
        menubar.add_cascade(label=t("帮助"), menu=help_menu)
        # 注意：实例属性 self.config 是 Config 对象（覆盖了 tk 的 .config 别名），
        # 这里必须用 .configure 才能给根窗口挂上菜单栏。
        self.configure(menu=menubar)

    # ------------------------------------------------------------------ #
    # 外观主题
    # ------------------------------------------------------------------ #
    def _on_theme_selected(self, mode: str) -> None:
        """切换外观：写入配置并立即应用到主窗口与所有已打开的对话框。"""
        mode = theme_prefs.normalize(mode)
        self._theme_var.set(mode)
        if mode != theme_prefs.get_mode(self.config):
            theme_prefs.set_mode(self.config, mode)
        theme.apply_mode(self, mode)
        self._sync_theme_box()
        self.set_log(t("外观已切换为{name}", name=theme_label(mode)))

    def _sync_theme_box(self) -> None:
        """设置页的主题下拉与当前模式保持一致。"""
        panel = getattr(self, "settings_panel", None)
        if panel is not None and getattr(panel, "built", True):
            panel.sync_theme()

    def _check_system_theme(self) -> None:
        """「跟随系统」时：系统外观变化后自动重刷主题（低频探测）。"""
        if theme_prefs.get_mode(self.config) != theme_prefs.SYSTEM:
            return
        dark = theme_prefs.system_prefers_dark()
        if dark is None:
            return
        want = theme_prefs.DARK if dark else theme_prefs.LIGHT
        if want != theme.current_mode():
            theme.apply_mode(self, theme_prefs.SYSTEM)
            self.set_log(t("外观已跟随系统切换为{name}", name=theme_label(want)))

    def _on_lang_selected(self, code: str) -> None:
        """保存语言选择；需重启才切换界面文本，并提供立即重启。"""
        self._lang_var.set(code)
        if code == self.config.get_lang():
            return
        self.config.set_lang(code)
        label = available_languages().get(code, code)
        self._offer_restart_now(
            t("语言已切换"),
            t("界面语言已保存为 {name}。", name=label),
        )
