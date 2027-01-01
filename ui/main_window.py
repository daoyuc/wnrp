# -*- coding: utf-8 -*-
"""主窗口：左侧导航（PHP / Nginx / Redis / 站点 / 日志 / 插件 / 设置 / 关于）+ 顶部 cmd php 状态 + 底部状态栏。"""
import gc
import queue
import tkinter as tk
from core import app_paths, autostart, run_log, theme as theme_prefs, modules
from core.config import Config
from core.i18n import t
from core.health_monitor import HealthMonitor
from core.mysql_manager import MysqlManager
from core.nginx_manager import NginxManager
from core.php_manager import PhpManager
from core.redis_manager import RedisManager
from core.service_group import ServiceGroup, scope_label
from . import theme
from .theme import theme_label
from .update_dialog import UpdateBanner
from .window_utils import QueueDrainer, fit_window
from .main_window_consts import APP_TITLE
from .main_window_layout import LayoutMixin
from .main_window_menu import MenuMixin
from .main_window_nav import NavMixin
from .main_window_tools import ToolsMixin
from .main_window_services import ServicesMixin
from .main_window_monitor import MonitorMixin
from .main_window_tray import TrayMixin


class MainWindow(LayoutMixin, MenuMixin, NavMixin, ToolsMixin, ServicesMixin, MonitorMixin, TrayMixin, tk.Tk):
    settings_panel: object
    about_panel: object

    def __init__(self, php_mgr: PhpManager, nginx_mgr: NginxManager,
                 redis_mgr: RedisManager, mysql_mgr: MysqlManager, config: Config):
        super().__init__()
        # Tk 对象只能在主线程析构。循环 GC 若落在 worker 线程（总览探测、
        # ThreadPoolExecutor）会在非主线程跑 Variable.__del__，Aqua 下直接崩溃。
        # 关掉自动回收，由主线程定时 collect。
        gc.disable()
        # macOS：透明标题栏、内容延伸到标题栏下（须在 geometry()/minsize 之前设置，
        # 否则 Tk 会把窗口重置成 200x200）；Windows / Linux / 旧版 Tk 静默跳过。
        self._fullsize = theme.enable_fullsize(self)
        self.php_mgr = php_mgr
        self.nginx_mgr = nginx_mgr
        self.redis_mgr = redis_mgr
        self.mysql_mgr = mysql_mgr
        self.config = config
        self.services = ServiceGroup(php_mgr, nginx_mgr, redis_mgr, mysql_mgr)

        self.title("" if self._fullsize else APP_TITLE)
        # 主题：先按配置（默认跟随系统）载入调色板，再建样式与界面
        theme.set_mode(theme_prefs.get_mode(self.config))
        self.configure(bg=theme.BG)
        theme.setup_style(self)
        self._build_menubar()

        self._log_var = tk.StringVar(value=t("就绪"))
        # 状态栏整机内存槽位（worker 采集 → _post 回主线程）
        self._mem_var = tk.StringVar(value=t("内存 —"))
        self._mem_busy = False
        self._cli_queue: queue.Queue = queue.Queue()
        self._crash_queue: queue.Queue = queue.Queue()
        self._crash_drainer = QueueDrainer(
            self, self._crash_queue, self._on_crash_item,
            active_ms=120, idle_ms=400, use_mapped=False,
            on_error=lambda e: run_log.error(
                "ui", t("界面回调异常：{name}：{msg}", name=type(e).__name__, msg=e)),
        )
        self._tray_queue: queue.Queue = queue.Queue()
        self._tray_drainer = QueueDrainer(
            self, self._tray_queue, self._on_tray_batch,
            active_ms=100, idle_ms=400, batch=True, use_mapped=False,
        )
        # 通用「回主线程执行」队列：worker 线程一律 _post(fn)，不直接碰 Tk
        self._ui_queue: queue.Queue = queue.Queue()
        self._ui_drainer = QueueDrainer(
            self, self._ui_queue, self._run_ui_callback,
            active_ms=80, idle_ms=400, use_mapped=False,
            on_error=lambda e: run_log.error(
                "ui", t("界面回调异常：{name}：{msg}", name=type(e).__name__, msg=e)),
        )
        self.health = HealthMonitor()
        self._crash_alert_active = False
        self._crash_tick = 0
        # 上次停留的页面（导航 restore 用）：先取旧值，避免启动时把默认页写回配置
        self._last_page_saved = str(config.get_setting("last_page", "") or "")
        self._page_save_job = None
        self._nav_states_busy = False   # 上一轮状态探测是否还在跑（避免堆积）
        self._build()
        # 按屏幕可用工作区收敛窗口尺寸：保证底部状态栏与各页操作按钮不被 Dock/任务栏遮挡。
        # 左侧导航固定占 184px，故比原来的纯页签布局整体加宽 100px（内容区不变窄）
        fit_window(self, None, width=1180, height=720, min_width=1040, min_height=600)
        self._refresh_cli()
        self.after(8000, self._tick)
        # 启动后稍作延迟，回溯最近 24h 的 php-cgi 崩溃（不弹窗，仅状态栏/托盘提示）
        self.after(1500, self._check_crash_startup)
        # 启动静默检查更新（可在「设置」页关闭；发现新版本只做状态栏提示）
        self._update_banner = UpdateBanner(self, self.config, self._on_update_found)
        self._update_banner.start()

        self._tray = None
        self._init_tray()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # 点最小化按钮 → 直接隐藏到系统托盘（恢复：托盘菜单/双击「显示 Gearbox」）
        self.bind("<Unmap>", self._on_unmap)
        # 运行日志：启动快照 + 托盘/操作结果队列的唯一消费者
        self._log_startup_snapshot()
        self._start_tray_drain()
        self._start_crash_drain()
        # 「启动时自动启动全部服务」开启时延迟调起（结果写入运行日志）
        self.after(1200, self._maybe_start_services_on_launch)
        # 插件后台进程（键鼠记录等）：稍后拉起，避免和主界面首屏抢 IO
        self.after(2600, self._start_plugin_backgrounds)
        # 通用回调队列的唯一消费者：常驻自循环（空闲时自动降频）。
        # 必须在主线程挂 —— worker 侧的 _post 只入队，不碰 Tk。
        self._start_ui_drain()
        # 首屏立刻取一次整机内存，不必等第一个 8 秒 tick
        self._refresh_memory()
        # 导航状态圆点：稍后取一次（避开首屏构建与首轮面板刷新的 IO 高峰）
        self.after(1200, self._refresh_nav_states)
        # 启动期关掉了循环 GC：首屏之后再在主线程收，避免把回收算进首屏耗时
        self.after(2000, self._collect_gc)

    # ------------------------------------------------------------------ #
    def _collect_gc(self) -> None:
        """在主线程回收循环垃圾，避免 worker 线程析构 Tk 对象。"""
        gc.collect()
        try:
            self.after(2000, self._collect_gc)
        except tk.TclError:
            pass

    def set_log(self, msg: str, level: str = "info") -> None:
        """状态栏消息；同时写入全局运行日志（「运行日志」页签可查历史）。"""
        self._log_var.set(msg)
        run_log.log(level, "ui", msg)

    def report_callback_exception(self, exc, val, tb) -> None:
        """Tk 回调内的未捕获异常：写运行日志（默认只打印到 stderr，容易被漏看）。"""
        run_log.error("ui", t("界面回调异常：{name}：{msg}", name=exc.__name__, msg=val))
        super().report_callback_exception(exc, val, tb)

    def _log_startup_snapshot(self) -> None:
        """启动快照写入运行日志，便于事后对照「当时是什么环境、哪些开关开着」。"""
        mods = [t(str(m["name"])) for m in modules.MODULES
                if modules.is_enabled(str(m["key"]), self.config)]

        def state(value: bool) -> str:
            return t("已开启") if value else t("已关闭")

        run_log.info("env", t("数据目录：{dir}", dir=app_paths.data_dir()))
        run_log.info("env", t("界面语言：{lang} · 外观主题：{theme}",
                              lang=self.config.get_lang(),
                              theme=theme_label(theme_prefs.get_mode(self.config))))
        run_log.info("env", t("已启用模块：{mods}", mods="、".join(mods) or t("无")))
        run_log.info("env", t(
            "开机自启 Gearbox：{a} · 开机自启服务：{b} · 崩溃自愈：{c} · 启动时自动启动服务：{d}",
            a=state(autostart.is_enabled()),
            b=state(autostart.services_enabled()),
            c=state(bool(self.config.get_setting("auto_recover_crash", False))),
            d=state(bool(self.config.get_setting("start_services_on_launch", False)))))
        run_log.info("env", t("自动启动服务的 PHP 版本：{scope}",
                              scope=scope_label(self._autostart_php_scope())))

    def _panel_visible(self, panel) -> bool:
        """面板是否可见（导航未选中该页 / 窗口最小化时 widget 未映射）。"""
        try:
            return bool(panel.winfo_ismapped())
        except Exception:  # noqa: BLE001
            return False

    def _refresh_panels(self) -> None:
        """刷新已启用的面板（停用的模块不刷新、不触碰其代码）。

        只刷新当前可见的页面：不可见面板的状态扫描纯属白跑子进程/线程，
        切回时由 <<NavChanged>> 立即补一次，不会看到陈旧数据。
        """
        # vhost_panel 必在列：新建站点 / Adminer 托管后要靠它把新站点刷出来
        # 插件面板也在列（不登记就会「命令成功但界面没变」，见 AGENTS.md）
        for panel in (self.overview_panel, self.php_panel, self.nginx_panel,
                      self.redis_panel, self.log_panel, self.mail_panel,
                      self.ssh_panel, self.db_panel, self.vhost_panel,
                      *getattr(self, "_plugin_panels", [])):
            if panel is None or not self._panel_visible(panel):
                continue
            # 惰性页未构造时 auto_refresh 会经 __getattr__ 把整页建出来；
            # 当前页在 select 时已经 ensure，这里只刷新已构造的页面。
            if not getattr(panel, "built", True):
                continue
            try:
                panel.auto_refresh()
            except Exception:  # noqa: BLE001
                pass
