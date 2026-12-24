# -*- coding: utf-8 -*-
"""设置页：页签切换「功能模块」与「常规」（自启 / 自愈 / 语言 / 主题 / 更新 / 编排 / 备份 / Adminer）。"""
import tkinter as tk
from tkinter import messagebox, ttk

from core import adminer, autostart, modules, updater
from core import theme as theme_prefs
from core.config import Config, IS_WIN
from core.i18n import available_languages, t
from core.service_group import PHP_SCOPE_NEWEST, PHP_SCOPES, scope_label
from . import theme
from . import widgets as w
from .layout import auto_wrap

THEME_MODES = (theme_prefs.LIGHT, theme_prefs.DARK, theme_prefs.AURORA, theme_prefs.SYSTEM)
WRAP_PAD_PAGE = 44
WRAP_PAD_HALF = 56


def theme_label(mode: str) -> str:
    """外观模式的展示名（经 i18n 翻译）。"""
    return t(theme_prefs.MODE_LABELS.get(theme_prefs.normalize(mode), "跟随系统"))


class SettingsPanel(ttk.Frame):
    """「设置」导航页：自包含模块开关与常规设置，通过回调与主窗口协作。"""

    def __init__(
        self,
        master,
        config: Config,
        *,
        notify,
        on_theme_selected,
        on_lang_selected,
        on_open_update,
        on_open_update_dir,
        on_all_services,
        on_export_backup,
        on_restore_backup,
        on_install_adminer,
        on_open_adminer,
        on_toggle_recover,
        on_restart,
        on_refresh_boot_preview,
    ):
        super().__init__(master, style="Card.TFrame", padding=theme.PAD_XL)
        self.config = config
        self._notify = notify
        self._on_theme_selected = on_theme_selected
        self._on_lang_selected = on_lang_selected
        self._on_open_update = on_open_update
        self._on_open_update_dir = on_open_update_dir
        self._on_all_services = on_all_services
        self._on_export_backup = on_export_backup
        self._on_restore_backup = on_restore_backup
        self._on_install_adminer = on_install_adminer
        self._on_open_adminer = on_open_adminer
        self._on_toggle_recover = on_toggle_recover
        self._on_restart = on_restart
        self._on_refresh_boot_preview = on_refresh_boot_preview

        w.PageHeader(
            self, title=t("设置"),
            subtitle=t("模块开关、开机自启、外观与环境维护"),
        )
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        self.notebook = nb

        mods_tab = ttk.Frame(nb, padding=theme.PAD_MD, style="Card.TFrame")
        gen_tab = ttk.Frame(nb, padding=theme.PAD_MD, style="Card.TFrame")
        nb.add(mods_tab, text=f"  {t('功能模块')}  ")
        nb.add(gen_tab, text=f"  {t('常规')}  ")
        self._fill_modules(mods_tab)
        self._fill_general(gen_tab)

    # ------------------------------------------------------------------ #
    # 功能模块页签
    # ------------------------------------------------------------------ #
    def _fill_modules(self, host) -> None:
        """功能模块页签：两列勾选；改完需重启，页内提供「立即重启」而不反复弹窗。"""
        auto_wrap(
            ttk.Label(
                host,
                text=t("刚需默认开启。「SQLite 数据库」已并入「数据库」，新装默认关闭；"
                       "取消勾选后对应页面下次启动不再加载，改完点「立即重启」即可。"),
                style="SubTitle.TLabel",
            ),
            host, pad=WRAP_PAD_PAGE,
        ).pack(anchor="w", pady=(0, theme.PAD_SM))

        self._module_restart_bar = ttk.Frame(host)
        self._module_restart_hint = tk.StringVar(value="")
        ttk.Label(self._module_restart_bar,
                  textvariable=self._module_restart_hint,
                  style="SubTitle.TLabel").pack(side="left", fill="x", expand=True)
        ttk.Button(
            self._module_restart_bar, text=t("立即重启"),
            style="Accent.TButton", command=self._on_restart,
        ).pack(side="right", padx=(theme.PAD_SM, 0))

        self._module_grid = ttk.Frame(host, style="Card.TFrame")
        self._module_grid.pack(fill="both", expand=True)
        self._module_grid.columnconfigure(0, weight=1)
        self._module_grid.columnconfigure(1, weight=1)

        self._module_vars: dict[str, tk.BooleanVar] = {}
        self._modules_at_start = set(modules.disabled_modules(self.config))
        disabled = self._modules_at_start
        for i, meta in enumerate(modules.MODULES):
            key = str(meta["key"])
            required = bool(meta["required"])
            var = tk.BooleanVar(value=(key not in disabled))
            self._module_vars[key] = var
            cb = ttk.Checkbutton(
                self._module_grid, text=modules.label(meta), variable=var,
                style="Card.TCheckbutton",
                state="disabled" if required else "normal",
                command=lambda k=key: self._toggle_module(k),
            )
            auto_wrap(cb, host, fraction=0.5, pad=WRAP_PAD_HALF)
            cb.grid(row=i // 2, column=i % 2, sticky="nw",
                    pady=1, padx=(0, theme.PAD_MD))
        self._refresh_module_restart_bar()

    def _toggle_module(self, key: str) -> None:
        """模块开关：写入 settings.disabled_modules（刚需模块不可取消）。"""
        if key in modules.REQUIRED_KEYS:
            self._module_vars[key].set(True)
            return
        disabled = [k for k, v in self._module_vars.items()
                    if not v.get() and k not in modules.REQUIRED_KEYS]
        modules.set_disabled(self.config, disabled)
        state = t("停用") if key in disabled else t("启用")
        name = next((str(m["name"]) for m in modules.MODULES if str(m["key"]) == key), key)
        self._notify(t("模块 {name} 已设为{state}", name=t(name), state=state))
        self._refresh_module_restart_bar()

    def _refresh_module_restart_bar(self) -> None:
        """有未生效的模块改动时显示「立即重启」条，并列出将隐藏的模块。"""
        now = {k for k, v in self._module_vars.items()
               if not v.get() and k not in modules.REQUIRED_KEYS}
        if now == set(self._modules_at_start):
            self._module_restart_bar.pack_forget()
            return
        labels = [
            t(str(meta["name"]))
            for meta in modules.MODULES
            if str(meta["key"]) in now
        ]
        if labels:
            text = t("将隐藏：{names}。点「立即重启」生效。", names="、".join(labels))
        else:
            text = t("模块改动尚未生效。点「立即重启」加载新页面。")
        self._module_restart_hint.set(text)
        kwargs: dict = {"fill": "x", "pady": (0, theme.PAD_SM)}
        if self._module_grid.winfo_manager() == "pack":
            kwargs["before"] = self._module_grid
        self._module_restart_bar.pack(**kwargs)

    # ------------------------------------------------------------------ #
    # 常规页签
    # ------------------------------------------------------------------ #
    def _fill_general(self, host) -> None:
        """常规页签：自启 / 主题 / 更新 / 服务编排 / 备份 / Adminer（左右两列）。"""
        cols = ttk.Frame(host, style="Card.TFrame")
        cols.pack(fill="both", expand=True)
        cols.columnconfigure(0, weight=1, uniform="settings")
        cols.columnconfigure(1, weight=1, uniform="settings")
        left = ttk.Frame(cols, style="Card.TFrame")
        right = ttk.Frame(cols, style="Card.TFrame")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, theme.PAD_MD))
        right.grid(row=0, column=1, sticky="nsew")
        half = dict(fraction=0.5, pad=WRAP_PAD_HALF)

        # —— 左列：自启 / 自愈 / 语言 / 主题 ——
        self._autostart_var = tk.BooleanVar(value=autostart.is_enabled())
        auto_wrap(
            ttk.Checkbutton(
                left, text=t("开机自动启动 Gearbox（当前用户）"), style="Card.TCheckbutton",
                variable=self._autostart_var, command=self._toggle_autostart,
            ),
            host, **half,
        ).pack(anchor="w", pady=(0, theme.PAD_SM))

        self._svc_autostart_var = tk.BooleanVar(value=autostart.services_enabled())
        self._cb_svc_autostart = ttk.Checkbutton(
            left, text=t("开机自动启动全部服务（Nginx + PHP + Redis + MySQL）"),
            style="Card.TCheckbutton",
            variable=self._svc_autostart_var, command=self._toggle_service_autostart,
            state="normal" if IS_WIN else "disabled",
        )
        auto_wrap(self._cb_svc_autostart, host, **half)
        self._cb_svc_autostart.pack(anchor="w", pady=(0, theme.PAD_SM))
        if not IS_WIN:
            auto_wrap(
                ttk.Label(
                    left,
                    text=t("该能力当前仅支持 Windows（写入用户「启动」目录）。"),
                    style="SubTitle.TLabel",
                ),
                host, **half,
            ).pack(anchor="w", pady=(0, theme.PAD_SM))

        self._svc_launch_var = tk.BooleanVar(
            value=bool(self.config.get_setting("start_services_on_launch", False)))
        auto_wrap(
            ttk.Checkbutton(
                left, text=t("启动 Gearbox 时自动启动全部服务（PHP / Redis / MySQL / Nginx）"),
                style="Card.TCheckbutton",
                variable=self._svc_launch_var, command=self._toggle_service_launch,
            ),
            host, **half,
        ).pack(anchor="w", pady=(0, theme.PAD_SM))

        scope_row = ttk.Frame(left, style="Card.TFrame")
        scope_row.pack(anchor="w", pady=(0, theme.PAD_XS))
        ttk.Label(scope_row, text=t("自动启动服务的 PHP 版本："),
                  style="CardBold.TLabel").pack(side="left")
        self._svc_scope_box = ttk.Combobox(
            scope_row, state="readonly", width=18,
            values=[scope_label(s) for s in PHP_SCOPES],
        )
        self.sync_service_scope()
        self._svc_scope_box.pack(side="left", padx=(theme.PAD_XS, 0))
        self._svc_scope_box.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._apply_service_scope_box(),
        )
        self._php_boot_preview_var = tk.StringVar()
        auto_wrap(
            ttk.Label(
                left, textvariable=self._php_boot_preview_var,
                style="CardBold.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(0, theme.PAD_XS))
        self._refresh_php_boot_preview()
        auto_wrap(
            ttk.Label(
                left,
                text=t("默认「仅最新版本」：开机自启/启动时不会一次拉起全部 PHP 版本，"
                       "其它版本可在 PHP 页手动启动。选「按 PHP 页勾选」时，"
                       "在 PHP 页点「开机自启」列即可切换。"),
                style="SubTitle.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(0, theme.PAD_SM))

        # 并发 worker：同一 PHP 版本的 php-cgi 同时处理多少个请求（ADR 41）
        worker_row = ttk.Frame(left, style="Card.TFrame")
        worker_row.pack(anchor="w", pady=(0, theme.PAD_XS))
        ttk.Label(worker_row, text=t("每个 PHP 版本的并发 worker 数："),
                  style="CardBold.TLabel").pack(side="left")
        self._workers_box = ttk.Combobox(
            worker_row, width=6, values=[str(n) for n in range(1, 9)],
            state="disabled" if IS_WIN else "readonly",
        )
        self._workers_box.set(str(self._worker_value()))
        self._workers_box.pack(side="left", padx=(theme.PAD_XS, 0))
        self._workers_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_workers_box())
        auto_wrap(
            ttk.Label(
                left,
                text=(t("Windows 版 php-cgi 不支持多 worker，始终为单进程。")
                      if IS_WIN else
                      t("1 = 单进程（旧行为）；2–8 = 同一端口同时处理的请求数。"
                        "修改后需重启对应 PHP 版本。")),
                style="SubTitle.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(0, theme.PAD_SM))

        self._recover_var = tk.BooleanVar(
            value=bool(self.config.get_setting("auto_recover_crash", False)))
        auto_wrap(
            ttk.Checkbutton(
                left, text=t("php-cgi 崩溃后自动重启（自愈，默认关闭）"),
                style="Card.TCheckbutton",
                variable=self._recover_var, command=self._handle_recover_toggle,
            ),
            host, **half,
        ).pack(anchor="w")
        auto_wrap(
            ttk.Label(
                left,
                text=t("自愈防抖 60 秒、每版本每小时最多 3 次，防止崩溃循环刷进程。"),
                style="SubTitle.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(theme.PAD_XS, theme.PAD_SM))

        lang_row = ttk.Frame(left, style="Card.TFrame")
        lang_row.pack(anchor="w", pady=(0, theme.PAD_SM))
        ttk.Label(lang_row, text=t("界面语言："), style="CardBold.TLabel").pack(side="left")
        self._lang_choices: list[tuple[str, str]] = []
        self._lang_box = ttk.Combobox(lang_row, state="readonly", width=18)
        self._refresh_language_choices()
        self._lang_box.pack(side="left", padx=(theme.PAD_XS, 0))
        self._lang_box.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._apply_lang_box(),
        )
        ttk.Button(
            lang_row, text=t("下载语言包…"), style="Toolbar.TButton",
            command=self._open_langpack_dialog,
        ).pack(side="left", padx=(theme.PAD_XS, 0))

        theme_row = ttk.Frame(left, style="Card.TFrame")
        theme_row.pack(anchor="w")
        ttk.Label(theme_row, text=t("外观主题："), style="CardBold.TLabel").pack(side="left")
        self._theme_box = ttk.Combobox(
            theme_row, state="readonly", width=16,
            values=[theme_label(m) for m in THEME_MODES],
        )
        self._theme_box.pack(side="left", padx=(theme.PAD_XS, 0))
        self.sync_theme()
        self._theme_box.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._apply_theme_box(),
        )
        auto_wrap(
            ttk.Label(
                left,
                text=t("浅色、深色、暗紫切换立即生效；「跟随系统」会随系统外观自动切换。"),
                style="SubTitle.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(theme.PAD_XS, 0))

        # —— 右列：更新 / 服务编排 / 备份 / Adminer ——
        upd_row = ttk.Frame(right, style="Card.TFrame")
        upd_row.pack(anchor="w", fill="x")
        ttk.Label(upd_row, text=t("软件更新："), style="CardBold.TLabel").pack(side="left")
        ttk.Label(upd_row, text=t("当前版本 {ver}", ver=f"v{updater.current_version()}"),
                  style="CardDim.TLabel").pack(side="left",
                                               padx=(theme.PAD_XS, theme.PAD_MD))
        ttk.Button(upd_row, text=t("检查更新"),
                   command=self._on_open_update).pack(side="left")
        ttk.Button(upd_row, text=t("打开下载缓存目录"),
                   command=self._on_open_update_dir).pack(side="left", padx=(theme.PAD_SM, 0))
        self._update_autocheck_var = tk.BooleanVar(
            value=bool(self.config.get_setting("check_update_on_start", True)))
        auto_wrap(
            ttk.Checkbutton(
                right,
                text=t("启动时自动检查更新（发现新版本时仅状态栏提示）"),
                style="Card.TCheckbutton",
                variable=self._update_autocheck_var,
                command=self._toggle_update_autocheck,
            ),
            host, **half,
        ).pack(anchor="w", pady=(theme.PAD_XS, theme.PAD_MD))

        group_row = ttk.Frame(right, style="Card.TFrame")
        group_row.pack(anchor="w", fill="x")
        ttk.Label(group_row, text=t("服务编排："), style="CardBold.TLabel").pack(side="left")
        ttk.Button(group_row, text=t("全部启动"), style="Accent.TButton",
                   command=lambda: self._on_all_services("start")).pack(side="left", padx=(4, 6))
        ttk.Button(group_row, text=t("全部停止"), style="Danger.TButton",
                   command=lambda: self._on_all_services("stop")).pack(side="left")
        auto_wrap(
            ttk.Label(
                right,
                text=t("启动顺序 PHP → Redis → MySQL → Nginx，停止反之；已运行的服务自动跳过。"),
                style="SubTitle.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(theme.PAD_XS, theme.PAD_MD))

        bak_row = ttk.Frame(right, style="Card.TFrame")
        bak_row.pack(anchor="w", fill="x")
        ttk.Label(bak_row, text=t("环境备份："), style="CardBold.TLabel").pack(side="left")
        ttk.Button(bak_row, text=t("导出配置…"), command=self._on_export_backup).pack(
            side="left", padx=(4, 6))
        ttk.Button(bak_row, text=t("从备份恢复…"), command=self._on_restore_backup).pack(side="left")
        auto_wrap(
            ttk.Label(
                right,
                text=t("导出 config.json / 站点配置 / nginx.conf / 各版本 php.ini 为 zip；"
                       "恢复会先备份现有文件，nginx -t 失败整体回滚。不含数据库数据。"),
                style="SubTitle.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(theme.PAD_XS, theme.PAD_MD))

        adm_row = ttk.Frame(right, style="Card.TFrame")
        adm_row.pack(anchor="w", fill="x")
        ttk.Label(adm_row, text=t("数据库 GUI："), style="CardBold.TLabel").pack(side="left")
        ttk.Button(adm_row, text=t("安装 / 更新 Adminer…"),
                   command=self._on_install_adminer).pack(side="left", padx=(4, 6))
        ttk.Button(adm_row, text=t("打开 Adminer"),
                   command=self._on_open_adminer).pack(side="left")
        auto_wrap(
            ttk.Label(
                right,
                text=t("下载 Adminer 单文件并托管为 http://{domain}（零驱动依赖）。"
                       "Adminer 具备写库能力，仅供本地开发使用。",
                       domain=adminer.DEFAULT_DOMAIN),
                style="SubTitle.TLabel",
            ),
            host, **half,
        ).pack(anchor="w", pady=(theme.PAD_XS, 0))

    # ------------------------------------------------------------------ #
    # 同步与交互回调
    # ------------------------------------------------------------------ #
    def _autostart_php_scope(self) -> str:
        scope = self.config.get_setting("autostart_php_scope", PHP_SCOPE_NEWEST)
        return scope if scope in PHP_SCOPES else PHP_SCOPE_NEWEST

    def sync_service_scope(self) -> None:
        """下拉框跟随配置（取值非法时按默认项显示）。"""
        self._svc_scope_box.current(PHP_SCOPES.index(self._autostart_php_scope()))

    def _apply_service_scope_box(self) -> None:
        idx = self._svc_scope_box.current()
        if idx < 0 or idx >= len(PHP_SCOPES):
            return
        scope = PHP_SCOPES[idx]
        self.config.set_setting("autostart_php_scope", scope)
        self._notify(t("自动启动服务的 PHP 版本已设为：{scope}", scope=scope_label(scope)))
        self._refresh_php_boot_preview()

    def _refresh_php_boot_preview(self) -> None:
        self._on_refresh_boot_preview()

    def _worker_value(self) -> int:
        """并发 worker 数（1–8；越界或非法值按默认 4）。"""
        try:
            n = int(self.config.get_setting("php_workers", 4) or 0)
        except (TypeError, ValueError):
            n = 4
        return max(1, min(n, 8))

    def _apply_workers_box(self) -> None:
        try:
            n = int(self._workers_box.get())
        except (TypeError, ValueError):
            return
        n = max(1, min(n, 8))
        self.config.set_setting("php_workers", n)
        self._notify(t("PHP 并发 worker 数已设为 {n}（重启对应 PHP 版本后生效）", n=n))

    def set_boot_preview(self, text: str) -> None:
        try:
            self._php_boot_preview_var.set(text)
        except tk.TclError:
            pass

    def sync_theme(self) -> None:
        mode = theme_prefs.get_mode(self.config)
        if mode in THEME_MODES:
            self._theme_box.current(THEME_MODES.index(mode))

    def _apply_theme_box(self) -> None:
        idx = self._theme_box.current()
        if 0 <= idx < len(THEME_MODES):
            self._on_theme_selected(THEME_MODES[idx])

    def _refresh_language_choices(self) -> None:
        """重建语言下拉项（内置语言 + 已安装语言包），并选中当前语言。"""
        langs = available_languages()
        self._lang_choices = list(langs.items())
        self._lang_box.configure(
            values=[f"{name}（{code}）" for code, name in self._lang_choices])
        codes = [c for c, _ in self._lang_choices]
        cur = self.config.get_lang()
        self._lang_box.current(codes.index(cur) if cur in codes else 0)

    def _open_langpack_dialog(self) -> None:
        """打开语言包管理对话框；安装/卸载后刷新语言下拉。"""
        from .langpack_dialog import LangPackDialog

        LangPackDialog(self, self.config, on_changed=self._refresh_language_choices)

    def _apply_lang_box(self) -> None:
        codes = [c for c, _ in self._lang_choices]
        idx = self._lang_box.current()
        if 0 <= idx < len(codes):
            self._on_lang_selected(codes[idx])

    def _toggle_autostart(self) -> None:
        target = self._autostart_var.get()
        ok = autostart.enable() if target else autostart.disable()
        if not ok:
            self._autostart_var.set(autostart.is_enabled())
            messagebox.showerror(t("开机自启"), t("修改注册表失败，请检查权限"), parent=self)
            return
        self._notify(t("开机自启已启用") if target else t("开机自启已关闭"))

    def _toggle_service_autostart(self) -> None:
        target = self._svc_autostart_var.get()
        ok = autostart.enable_services() if target else autostart.disable_services()
        if not ok:
            self._svc_autostart_var.set(autostart.services_enabled())
            messagebox.showerror(
                t("开机启动服务"),
                t("写入启动项失败：{path}", path=autostart.services_script_path()),
                parent=self,
            )
            return
        self._notify(t("已开启开机启动全部服务") if target else t("已关闭开机启动全部服务"))

    def _toggle_service_launch(self) -> None:
        enabled = self._svc_launch_var.get()
        self.config.set_setting("start_services_on_launch", enabled)
        self._notify(t("启动时自动启动全部服务已开启（下次启动生效）") if enabled
                     else t("启动时自动启动全部服务已关闭"))

    def _toggle_update_autocheck(self) -> None:
        enabled = self._update_autocheck_var.get()
        self.config.set_setting("check_update_on_start", enabled)
        self._notify(t("启动时自动检查更新已开启") if enabled else t("启动时自动检查更新已关闭"))

    def _handle_recover_toggle(self) -> None:
        self._on_toggle_recover(self._recover_var.get())
