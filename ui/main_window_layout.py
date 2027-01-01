# -*- coding: utf-8 -*-
"""主窗口布局：菜单栏之外的整体页面搭建。"""
from tkinter import ttk
from core import plugins, modules
from core.config import WNRP_ROOT
from core.i18n import t
from core.vhost_manager import VhostManager
from .nav import LazyPage, SideNav
from . import theme
from . import widgets as w
from .main_window_consts import APP_TITLE, CLI_PREFIX


class LayoutMixin:
    """主窗口布局：菜单栏之外的整体页面搭建。由 MainWindow 组合使用（见 main_window.py）。"""

    def _build(self) -> None:
        # 状态栏：先 pack 到底部，窗口被压小时优先保留（不被页签内容挤出）
        bar = ttk.Frame(self, style="Status.TFrame")
        bar.pack(fill="x", side="bottom")
        ttk.Label(bar, textvariable=self._log_var, style="Status.TLabel").pack(
            side="left", fill="x", expand=True, padx=theme.PAD_MD, pady=theme.PAD_SM
        )
        self._alert_label = ttk.Label(
            bar, text="", style="Alert.Status.TLabel", cursor="hand2",
        )
        self._alert_label.pack(side="right", padx=theme.PAD_MD, pady=theme.PAD_SM)
        self._alert_label.bind("<Button-1>", lambda e: self._show_crash_detail())

        # 新版本提示（点击打开更新对话框）
        self._update_label = ttk.Label(
            bar, text="", style="Link.Status.TLabel", cursor="hand2",
        )
        self._update_label.pack(side="right", padx=(0, theme.PAD_SM), pady=theme.PAD_SM)
        self._update_label.bind("<Button-1>", lambda e: self.open_update_dialog())

        # 整机内存占用槽位（等宽字体，数字跳动时不抖；8 秒刷新一次）
        self._mem_label = ttk.Label(
            bar, textvariable=self._mem_var, style="Memory.Status.TLabel",
        )
        self._mem_label.pack(side="right", padx=(0, theme.PAD_MD),
                             pady=theme.PAD_SM)
        # 状态栏上沿细线：与内容区明确分界
        theme.divider(self).pack(fill="x", side="bottom")

        # 应用栏：渐变底 + 产品名 / 根目录 + cmd php 状态（Canvas 自绘；macOS 透明标题栏时
        # 顶部自动留出红绿灯高度，Windows 保留原生标题栏）。
        self._appbar = w.AppBar(
            self,
            title=t("PHP 版本管理器"),
            subtitle=t("环境根目录 {dir}", dir=WNRP_ROOT),
            prefix=CLI_PREFIX,
            on_switch=self._open_cli_switch,
        )
        self._appbar.pack(fill="x")

        # 左侧竖向导航：按模块开关构建（停用的模块不实例化、不导入其面板代码）。
        # 横向页签在模块/插件全开时（14 页）会溢出窗口宽度、右侧页面无法到达，
        # 竖向导航把「标题宽度」换成「行数」，页面再多也只需滚动（见 ui/nav.py）。
        nav = SideNav(self)
        nav.pack(fill="both", expand=True, padx=(theme.PAD_SM, theme.PAD_LG),
                 pady=(0, theme.PAD_SM))
        self.nav = nav
        host = nav.content          # 页面宿主：面板的 master（原 notebook 位置）
        self.vhost_mgr = VhostManager(self.config)
        # 惰性页面：只有当前页（启动时 restored 的那页）立即构造，其余页面等用户
        # 第一次点开再建 —— 各面板 __init__ 都会立刻发起数据加载，全部构造等于
        # 让首屏等所有扫描/探测排完（见 ui/nav.LazyPage 的说明）。
        self._lazy_pages: dict[str, LazyPage] = {}

        def lazy(key: str, factory):
            page = LazyPage(host, factory)
            self._lazy_pages[key] = page
            return page

        # —— 服务组：总览必须最先登记（它是导航首项，且要读各 manager 状态）——
        self.overview_panel = None
        if modules.is_enabled("overview", self.config):
            from .overview_panel import OverviewPanel
            self.overview_panel = OverviewPanel(
                host, self.set_log, self.php_mgr, self.nginx_mgr,
                self.redis_mgr, self.mysql_mgr, self.vhost_mgr,
                self.config, self.services,
                on_navigate=lambda key: self.nav.select_key(key)
                if getattr(self, "nav", None) else False)
        def _make_php(master):
            from .php_panel import PhpPanel
            return PhpPanel(
                master, self.php_mgr, self.config, self.set_log,
                on_autostart_change=self._on_php_autostart_change,
                services=self.services,
            )

        def _make_nginx(master):
            from .nginx_panel import NginxPanel
            return NginxPanel(
                master, self.nginx_mgr, self.set_log, on_new_site=self._open_site_wizard)

        def _make_redis(master):
            from .redis_panel import RedisPanel
            return RedisPanel(master, self.redis_mgr, self.set_log)

        def _make_mysql(master):
            from .mysql_panel import MysqlPanel
            return MysqlPanel(master, self.mysql_mgr, self.set_log)

        def _make_vhost(master):
            from .vhost_panel import VhostPanel
            return VhostPanel(
                master, self.vhost_mgr, self.set_log, php_mgr=self.php_mgr)

        self.php_panel = lazy("php", _make_php)
        self.nginx_panel = lazy("nginx", _make_nginx)
        self.redis_panel = None
        if self.redis_mgr is not None:
            self.redis_panel = lazy("redis", _make_redis)
        self.mysql_panel = None
        if self.mysql_mgr is not None:
            self.mysql_panel = lazy("mysql", _make_mysql)
        # —— 站点组 ——
        self.vhost_panel = lazy("vhost", _make_vhost)
        # 数据库连接 / 只读浏览（ADR 28）；停用时不 import 面板
        self.db_panel = None
        if modules.is_enabled("db", self.config):
            def _make_db(master):
                from .db_panel import DbPanel
                return DbPanel(master, self.set_log)
            self.db_panel = lazy("db", _make_db)
        self.sqlite_panel = None
        if modules.is_enabled("sqlite", self.config):
            def _make_sqlite(master):
                # 延迟导入：停用时不加载 sqlite 面板与管理器
                from core.sqlite_manager import SqliteManager
                from .sqlite_panel import SqlitePanel

                # SQLite 查询页：复用 vhost 管理器，从站点 root 里发现站点自带的数据库
                return SqlitePanel(master, SqliteManager(self.config),
                                   self.vhost_mgr, self.set_log)
            self.sqlite_panel = lazy("sqlite", _make_sqlite)
        # —— 诊断组 ——
        self.log_panel = None
        if modules.is_enabled("log", self.config):
            def _make_log(master):
                from .nginx_log_panel import LogPanel
                return LogPanel(
                    master, self.set_log, self.nginx_mgr, self.config, self.vhost_mgr)
            self.log_panel = lazy("log", _make_log)
        # 邮件页（可选模块）：查看 PHP mail() 捕获到的 .eml
        self.mail_panel = None
        if modules.is_enabled("mail", self.config):
            def _make_mail(master):
                from .mail_panel import MailPanel
                return MailPanel(master, self.set_log, self.php_mgr, self.config)
            self.mail_panel = lazy("mail", _make_mail)
        # SSH 管理（可选模块）：主机清单 / 测试连接 / 命令片段，凭据独立存放
        self.ssh_panel = None
        if modules.is_enabled("ssh", self.config):
            def _make_ssh(master):
                from .ssh_panel import SshPanel
                return SshPanel(master, self.config, self.set_log)
            self.ssh_panel = lazy("ssh", _make_ssh)
        # 运行日志：全局记录（应用启停 / 服务启停结果 / 异常），不受模块开关影响
        def _make_run(master):
            from .run_log_panel import RunLogPanel
            return RunLogPanel(master, self.set_log)
        self.run_panel = lazy("run_log", _make_run)
        def _make_settings(master):
            from .settings_panel import SettingsPanel
            return SettingsPanel(
                master, self.config,
                notify=self.set_log,
                on_theme_selected=self._on_theme_selected,
                on_lang_selected=self._on_lang_selected,
                on_open_update=self.open_update_dialog,
                on_open_update_dir=self._open_update_dir,
                on_all_services=self._all_services,
                on_export_backup=self._export_backup,
                on_restore_backup=self._restore_backup,
                on_install_adminer=self._install_adminer,
                on_open_adminer=self._open_adminer,
                on_toggle_recover=self._toggle_recover,
                on_restart=self._do_restart,
                on_refresh_boot_preview=self._refresh_php_boot_preview,
            )

        def _make_about(master):
            from .about_panel import AboutPanel
            return AboutPanel(master, self.config, app_title=APP_TITLE)

        self.settings_panel = lazy("settings", _make_settings)
        self.about_panel = lazy("about", _make_about)
        settings = self.settings_panel
        about = self.about_panel
        # 登记（顺序即同组内的显示顺序；分组由 core.modules.GROUPS 决定）
        if self.overview_panel is not None:
            nav.add(self.overview_panel, text=t("总览"), key="overview")
        nav.add(self.php_panel, text=t("PHP 版本管理"), key="php")
        nav.add(self.nginx_panel, text=t("Nginx 管理"), key="nginx")
        if self.redis_panel is not None:
            nav.add(self.redis_panel, text=t("Redis 管理"), key="redis")
        if self.mysql_panel is not None:
            nav.add(self.mysql_panel, text=t("MySQL 管理"), key="mysql")
        nav.add(self.vhost_panel, text=t("站点映射"), key="vhost")
        if self.db_panel is not None:
            nav.add(self.db_panel, text=t("数据库"), key="db")
        if self.sqlite_panel is not None:
            nav.add(self.sqlite_panel, text=t("SQLite 数据库"), key="sqlite")
        if self.log_panel is not None:
            nav.add(self.log_panel, text=t("日志"), key="log")
        if self.mail_panel is not None:
            nav.add(self.mail_panel, text=t("邮件"), key="mail")
        if self.ssh_panel is not None:
            nav.add(self.ssh_panel, text=t("SSH 管理"), key="ssh")
        # 运行日志不是模块（没有注册表条目），显式归入诊断组
        nav.add(self.run_panel, text=t("运行日志"), key="run_log", group="diag")
        # 插件页：core/plugins 只声明「模块路径 + 类名 + 导航分组」，这里延迟导入面板。
        # 同样惰性构造：插件的 refresh() 常带 git / sqlite / HTTP 探测，启动时全跑一遍
        # 会和服务扫描抢 IO；首次点开该页时才建。
        self._plugin_panels: list = []
        for spec in plugins.enabled_specs(self.config):
            def _make_plugin(master, _spec=spec):
                panel = self._create_plugin_panel(master, _spec)
                if panel is not None:
                    self._plugin_panels.append(panel)
                return panel

            panel = lazy(spec.key, _make_plugin)
            nav.add(panel, text=t(spec.name), key=spec.key,
                    group=modules.group_of(spec.key))
        # 设置在关于之前：模块开关 / 自启 / 主题等都在设置页，关于只留产品与环境信息
        nav.add(settings, text=t("设置"), key="settings", group="other")
        nav.add(about, text=t("关于"), key="about")
        # 切页：立即补一次刷新（不可见页面的自动刷新是暂停的）+ 记住当前页
        nav.bind("<<NavChanged>>", lambda e: self._on_nav_changed())
        nav.restore(self._last_page_saved)
        self._bind_global_shortcuts()

    @property
    def _settings_nb(self):
        panel = self.settings_panel
        ensure = getattr(panel, "ensure", None)
        if callable(ensure):
            panel = ensure()
        return panel.notebook
