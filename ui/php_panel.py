# -*- coding: utf-8 -*-
"""PHP 版本管理页：版本列表（状态灯/版本号/端口/PID/配置）+ 启停/重启/端口/配置操作。

所有耗时操作（扫描、php -v 解析、启停、状态刷新）均在后台线程执行，
通过 queue 回传 UI 线程，避免界面卡死。
"""
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from core import crash_watchdog
from core import process_utils as pu
from core import run_log
from core import service_group
from core import xdebug
from core.config import Config, IS_WIN
from core.health_monitor import HealthMonitor
from core.i18n import t
from core.php_manager import PhpManager, PhpVersion, PortConflictError, version_key
from .dialogs import IniDialog, IniEditDialog, PortDialog, SelfCheckDialog
from .download_dialog import DownloadDialog
from .extension_dialog import ExtensionDialog
from .tuning_dialog import TuningDialog
from .xdebug_dialog import XdebugDialog
from . import theme
from . import widgets as w

#: 列表列：状态 / 标识 / 端口进程 + 4 项最常用的 ini 指标 + 扩展数 / 调试开关。
#: 完整指标与路径放在下方「常用指标」栏，避免列过宽挤占比较视图。
#: 列宽按「默认窗口（1080）下不出现横向截断」取值：新增勾选列后收窄了指标列与
#: 配置文件列（标题实测 48px、典型值 「128M」33px / 「8.5/php.ini」61px）
COLUMNS = [
    ("status", t("状态"), 64, "center"),
    ("name", t("版本目录"), 105, "w"),
    ("ver", t("PHP 版本"), 85, "center"),
    ("autostart", t("开机自启"), 60, "center"),
    ("port", t("端口"), 68, "center"),
    ("pid", "PID", 78, "center"),
    ("mem", t("内存上限"), 76, "center"),
    ("upload", t("上传上限"), 76, "center"),
    ("maxtime", t("执行时限"), 76, "center"),
    ("ext", t("扩展"), 68, "center"),
    ("debug", t("调试"), 64, "center"),
    ("ini", t("配置文件"), 140, "w"),
]

#: 「开机自启」列的序号（Treeview 的 identify_column 用 #N 表示，从 1 起算）
_AUTOSTART_COL = [c[0] for c in COLUMNS].index("autostart") + 1
#: 勾选 / 未勾选的字形（Tk 默认字体均可渲染，与状态列的 ●○ 风格一致）
_CHECKED, _UNCHECKED = "☑", "☐"
#: 重复点击同一版本的抑制窗口（双击会触发两次 Button-1，避免来回翻转）
_TOGGLE_DEBOUNCE = 0.4

#: 详情栏「常用指标」展示的 ini 项（key, 展示名），按 4 列网格排布
METRIC_ITEMS = [
    ("memory_limit", t("内存上限")),
    ("post_max_size", t("提交上限")),
    ("upload_max_filesize", t("上传上限")),
    ("max_file_uploads", t("最大上传文件数")),
    ("max_execution_time", t("执行时限")),
    ("max_input_time", t("输入超时")),
    ("display_errors", t("显示错误")),
    ("error_reporting", t("错误级别")),
    ("date.timezone", t("时区")),
    ("default_charset", t("默认字符集")),
    ("opcache.enable", t("OPcache")),
    ("extension_dir", t("扩展目录")),
]

#: 关键扩展（与「版本自检」的 9 项一致）：详情栏给出命中统计
KEY_EXTS = ("redis", "pdo_mysql", "mysqli", "openssl",
            "curl", "mbstring", "gd", "fileinfo", "zip")

#: 配置文件列前缀：该版本还没有生效的 php.ini（需先「初始化 php.ini」）
_MISSING_MARK = "⚠ "

#: 指标列占位：指标由后台线程读取，首帧先显示占位而不是阻塞界面
_PENDING = "…"


class PhpPanel(ttk.Frame):
    def __init__(self, master, php_mgr: PhpManager, config: Config, notify,
                 on_autostart_change=None, services=None):
        """on_autostart_change(names, switched)：开机自启勾选变更回调（可省略）。

        勾选框切换启动策略时，由主窗口借此同步「设置」页的下拉框显示。
        services：用于「开机将启动：…」预览（与设置页共用 format_php_boot_preview）。
        """
        super().__init__(master, padding=8)
        self.php_mgr = php_mgr
        self.config = config
        self.notify = notify
        self.services = services
        self._on_autostart_change = on_autostart_change

        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._versions: list[PhpVersion] = []
        self._name_to_iid: dict[str, str] = {}
        self._pending_row_refresh = False
        self._draining = False  # 队列 drain 是否已启动（唯一消费者）
        #: 常用指标缓存：{版本名: 指标}，按 ini 的 (mtime, size) 失效
        self._metrics: dict[str, dict] = {}
        #: 正在后台计算的版本名（同一版本不重复排队）
        self._metrics_pending: set[str] = set()
        #: 勾选了「开机自启」的版本名（渲染前从配置重读，见 _reload_autostart）
        self._autostart: set[str] = set()
        self._last_toggle: tuple[str, float] | None = None  # 防双击重复翻转
        self._filter_var = tk.StringVar()

        self._build()
        self.refresh_versions()
        self._start_drain()

    # ------------------------------------------------------------------ #
    # 界面构建
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        w.PageHeader(
            self, title=t("PHP 版本管理"),
            subtitle=t("选中版本后操作 · 双击行查看配置 · 点击「开机自启」列切换勾选"),
        )
        self._boot_preview_var = tk.StringVar(
            value=t("开机将启动：（扫描版本后显示）"))
        ttk.Label(
            self, textvariable=self._boot_preview_var,
            style="CardBold.TLabel",
        ).pack(anchor="w", pady=(0, theme.PAD_SM))
        self._refresh_boot_preview()
        tb = w.Toolbar(
            self,
            primary=[
                {"text": t("启动"), "kind": "accent",
                 "command": lambda: self._operate("start")},
                {"text": t("停止"), "kind": "danger",
                 "command": lambda: self._operate("stop")},
                {"text": t("重启"), "command": lambda: self._operate("restart")},
            ],
            secondary=[
                {"text": t("编辑端口"), "command": self._edit_port},
                {"text": t("查看配置"), "command": self._view_ini},
                {"text": t("编辑配置"), "command": self._edit_ini},
                {"text": t("自检"), "command": self._self_check},
                {"text": t("调试"), "command": self._open_xdebug},
                {"text": t("刷新"), "command": self.refresh_versions},
            ],
            overflow=[
                {"text": t("安装扩展"), "command": self._manage_ext},
                {"text": t("推荐设置"), "command": self._recommend_settings},
                {"text": t("初始化 php.ini"), "command": self._init_ini},
                {"text": t("下载新版本"), "command": self._download_version},
                {"text": t("打开终端"), "command": self._open_terminal},
                {"text": t("Composer"), "command": self._composer},
            ],
        )
        (self.btn_start, self.btn_stop, self.btn_restart,
         self.btn_port, self.btn_ini, self.btn_edit, self.btn_check,
         self.btn_debug, self.btn_refresh) = tb.buttons
        self._overflow_menu = tb.overflow_menu
        self._overflow_init_idx = 2  # 「初始化 php.ini」在 overflow 中的位置
        # 兼容旧逻辑：扩展/推荐等仍挂在「更多」里，保留属性供测试或外部引用
        self.btn_ext = self.btn_tune = self.btn_init_ini = self.btn_download = None
        self.btn_terminal = self.btn_composer = None

        frow = ttk.Frame(self)
        frow.pack(fill="x", pady=(0, theme.PAD_SM))
        ttk.Label(frow, text=t("搜索"), style="PageSub.TLabel").pack(side="left")
        ent = ttk.Entry(frow, textvariable=self._filter_var)
        ent.pack(side="left", fill="x", expand=True, padx=(theme.PAD_SM, theme.PAD_SM))
        ent.bind("<Escape>", lambda e: self._filter_var.set(""))
        self._filter_var.trace_add("write", lambda *_: self._apply_filter())
        self._filter_count = ttk.Label(frow, text="", style="PageSub.TLabel")
        self._filter_count.pack(side="right")

        # 常用指标栏（选中版本）：先按 bottom 占位，表格再 fill 剩余空间
        self._build_metrics_bar().pack(side="bottom", fill="x", pady=(6, 0))

        # 表格 + 空态
        self._list_host = ttk.Frame(self)
        self._list_host.pack(fill="both", expand=True)
        wrap = ttk.Frame(self._list_host)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            wrap, columns=[c[0] for c in COLUMNS], show="headings", selectmode="browse"
        )
        for col, text, width, anchor in COLUMNS:
            self.tree.heading(col, text=text)
            self.tree.column(
                col, width=width, anchor=anchor,
                stretch=(col == "ini"), minwidth=60,
            )
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._empty = w.EmptyState(
            self._list_host,
            title=t("未发现 PHP 版本"),
            hint=t("将 PHP 放进环境根目录，或使用「更多 → 下载新版本」"),
            action_text=t("下载新版本"),
            command=self._download_version,
        )

        self.tree.tag_configure("dot_run", foreground=theme.OK)
        self.tree.tag_configure("dot_stop", foreground=theme.GRAY)
        self.tree.tag_configure("dot_err", foreground=theme.ERR)
        self.tree.tag_configure("odd", background=theme.ROW_ALT)
        self.tree.tag_configure("even", background=theme.CARD_BG)
        self.tree.bind("<Double-1>", self._on_double_click)
        # 点击「开机自启」列切换勾选（add="+" 保留原有的选中行行为）
        self.tree.bind("<Button-1>", self._on_tree_click, add="+")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_buttons())

    # ------------------------------------------------------------------ #
    # 数据加载 / 渲染
    # ------------------------------------------------------------------ #
    def refresh_theme(self) -> None:
        """主题切换钩子：重设 Treeview 标记色（ttk 不会自动刷新 tag 配色）。"""
        self.tree.tag_configure("dot_run", foreground=theme.OK)
        self.tree.tag_configure("dot_stop", foreground=theme.GRAY)
        self.tree.tag_configure("dot_err", foreground=theme.ERR)
        self.tree.tag_configure("odd", background=theme.ROW_ALT)
        self.tree.tag_configure("even", background=theme.CARD_BG)

    def refresh_versions(self) -> None:
        """全量扫描 + 版本解析 + 状态刷新（后台线程）。"""
        if self._busy:
            return
        self._set_busy(True)
        self.notify(t("正在扫描 PHP 版本…"))

        def worker():
            try:
                versions = self.php_mgr.scan_versions()
                versions = self.php_mgr.resolve(refresh_status=True, fast=True)
                self._queue.put(("versions", versions))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("error", ("", t("扫描失败：{err}", err=e))))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    # ------------------------------------------------------------------ #
    # 队列分发：worker 线程只负责 put，所有 UI 操作收敛到主线程的
    # drain 循环（唯一消费者）。此前 scan / 操作 / 自动刷新 / 单行刷新各有
    # 一个 after 轮询抢同一个队列，会互相吞掉消息，导致状态永久刷不出来。
    # ------------------------------------------------------------------ #
    def _start_drain(self) -> None:
        if self._draining:
            return
        self._draining = True
        self.after(80, self._drain)

    def _drain(self) -> None:
        # 整个循环包在 try 里：窗口销毁 / after 失败时必须停摆，不能让异常冒出
        # Tk 回调 —— 否则末尾的重排不执行，drain 链断裂、_draining 永为 True，
        # 队列消息被永久静默丢弃（busy 不复位、自动刷新停摆）
        try:
            if not self.winfo_exists():
                self._draining = False
                return
            while True:
                try:
                    self._dispatch(*self._queue.get_nowait())
                except queue.Empty:
                    break
                except Exception as e:  # noqa: BLE001 - 单条消息失败只丢这一条
                    run_log.error("ui", t("内部错误：{err}", err=e))
            # 不可见页签降频：drain 只是空转取消息，不必跟着 80ms 跑
            self.after(80 if self.winfo_ismapped() else 400, self._drain)
        except tk.TclError:  # 窗口已销毁：排不了定时器，永久停摆
            self._draining = False

    def _dispatch(self, kind: str, payload) -> None:
        if kind == "versions":
            self._set_busy(False)
            self._render(payload)
            self._refresh_boot_preview()
            self.notify(t("已发现 {count} 个 PHP 版本", count=len(payload)))
        elif kind in ("op", "conflict"):
            self._set_busy(False)
            self._on_op_done(kind, payload)
        elif kind == "error":
            self._set_busy(False)
            name, msg = payload
            self.notify(msg)
            messagebox.showerror(t("操作失败") if name else t("错误"), msg, parent=self)
            if name:
                self._refresh_row(name)
        elif kind == "status":
            self._pending_row_refresh = False
            self._apply_status(payload)
        elif kind == "row":
            self._update_rows()
        elif kind == "metrics":
            # 后台指标回填：更新缓存后重刷行与详情栏（不会再触发补算）
            payload = payload or {}
            self._metrics.update(payload)
            for name in payload:
                self._metrics_pending.discard(name)
            self._update_rows()

    def _row(self, v: PhpVersion, i: int) -> tuple[tuple, list[str]]:
        """单行数据 + 标记：指标取自该版本 ini（按 mtime 缓存，心跳刷新只做 stat）。

        指标不在主线程读取：缓存未命中时先显示占位（…），由后台线程补算后
        再刷新这一行 —— 否则首屏要为每个版本同步读一次 ini / 探测 xdebug。
        配置文件缺失时路径前加 ⚠（该行需先「初始化 php.ini」），指标列显示 —。
        """
        if v.running:
            dot, tag = "●", "dot_run"
        elif v.error:
            dot, tag = "!", "dot_err"  # 二进制跑不起来（如 Homebrew 升级后缺动态库）
        else:
            dot, tag = "○", "dot_stop"
        disp = t("不可用") if v.error else (v.display or "—")
        target = self.php_mgr.ini_target(v)
        cell = self._ini_cell(target)
        ready = self.php_mgr.ini_ready(v)
        m = self._cached_metrics(v) if ready else None
        if not ready:
            ini = _MISSING_MARK + cell
            keys = {}
            ext_cell = debug_cell = "—"
        elif m is None:
            ini = cell
            keys = {}
            ext_cell = debug_cell = _PENDING
        else:
            ini = cell
            keys = m.get("keys") or {}
            ext_cell = str(len(m.get("exts") or []))
            debug_cell = t("开") if m.get("xdebug") else t("关")
        mark = _CHECKED if v.name in self._autostart else _UNCHECKED
        return (
            (dot, v.name, disp, mark, v.port, v.pid if v.pid else "—",
             keys.get("memory_limit") or "—",
             keys.get("upload_max_filesize") or "—",
             keys.get("max_execution_time") or "—",
             ext_cell, debug_cell, ini),
            [tag, "odd" if i % 2 else "even"],
        )

    # ------------------------------------------------------------------ #
    # 常用指标：底部详情栏 + 列表行（按 ini 的 mtime 缓存，避免心跳重复读盘）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _ini_cell(target: str) -> str:
        """配置文件列的紧凑显示：末两级（如 ``8.5/php.ini`` / ``php82/php.ini``）。"""
        parent = os.path.basename(os.path.dirname(target or ""))
        name = os.path.basename(target or "")
        return f"{parent}/{name}" if parent else name

    def _bind_metrics_refresh(self, dlg):
        """配置类对话框关闭后刷新指标（这些对话框没有完成回调，靠 Destroy 事件）。

        ini 的 (mtime, size) 已变 → 缓存失效重算，列表与详情栏随即反映修改结果。
        """
        def on_destroy(event):
            if event.widget is dlg and self.winfo_exists():
                self._update_rows()

        dlg.bind("<Destroy>", on_destroy, add="+")
        return dlg

    def _build_metrics_bar(self) -> ttk.LabelFrame:
        """底部「常用指标」栏：选中版本的常用 ini 值 + 扩展 / 调试 + 关键路径。"""
        box = ttk.LabelFrame(self, text=t("常用指标"), padding=(10, 6))
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(fill="x")
        self._metric_vars: dict[str, tk.StringVar] = {}
        cols = 4
        for idx, (key, label) in enumerate(METRIC_ITEMS):
            row, col = divmod(idx, cols)
            var = tk.StringVar(value="—")
            self._metric_vars[key] = var
            ttk.Label(grid, text=label + "：", style="SubTitle.TLabel").grid(
                row=row, column=col * 2, sticky="e", padx=(0, 2), pady=1)
            ttk.Label(grid, textvariable=var, style="Card.TLabel").grid(
                row=row, column=col * 2 + 1, sticky="w", padx=(0, 14), pady=1)
        r = (len(METRIC_ITEMS) + cols - 1) // cols
        span = cols * 2 - 1
        self._ext_var = tk.StringVar(value="—")
        ttk.Label(grid, text=t("扩展") + "：", style="SubTitle.TLabel").grid(
            row=r, column=0, sticky="e", padx=(0, 2), pady=(4, 1))
        ttk.Label(grid, textvariable=self._ext_var, style="Card.TLabel").grid(
            row=r, column=1, columnspan=span, sticky="w", pady=(4, 1))
        # 运行依赖异常（如缺动态库）：仅在确有原因时显示
        self._dep_var = tk.StringVar(value="")
        self._dep_label = ttk.Label(grid, text=t("运行依赖") + "：", style="SubTitle.TLabel")
        self._dep_value = ttk.Label(grid, textvariable=self._dep_var, style="Card.TLabel",
                                    wraplength=760, justify="left")
        self._dep_label.grid(row=r + 1, column=0, sticky="e", padx=(0, 2), pady=1)
        self._dep_value.grid(row=r + 1, column=1, columnspan=span, sticky="w", pady=1)
        self._set_dep_error("")
        self._path_var = tk.StringVar(value="—")
        ttk.Label(grid, text=t("配置文件") + "：", style="SubTitle.TLabel").grid(
            row=r + 2, column=0, sticky="e", padx=(0, 2), pady=1)
        ttk.Label(grid, textvariable=self._path_var, style="Card.TLabel",
                  wraplength=760, justify="left").grid(
            row=r + 2, column=1, columnspan=span, sticky="w", pady=1)
        self._cgi_var = tk.StringVar(value="—")
        ttk.Label(grid, text="php-cgi：", style="SubTitle.TLabel").grid(
            row=r + 3, column=0, sticky="e", padx=(0, 2), pady=1)
        ttk.Label(grid, textvariable=self._cgi_var, style="Card.TLabel",
                  wraplength=760, justify="left").grid(
            row=r + 3, column=1, columnspan=span, sticky="w", pady=1)
        return box

    def _set_dep_error(self, reason: str) -> None:
        """显示 / 隐藏「运行依赖」行（空原因时整行隐藏，不占视觉噪音）。"""
        self._dep_var.set(reason)
        if reason:
            self._dep_value.configure(foreground=theme.ERR)
            self._dep_label.grid()
            self._dep_value.grid()
        else:
            self._dep_label.grid_remove()
            self._dep_value.grid_remove()

    def _ini_sig(self, v: PhpVersion):
        """生效 ini 的 (mtime_ns, size)；用来判断缓存指标是否过期。"""
        try:
            st = os.stat(self.php_mgr.ini_target(v))
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _cached_metrics(self, v: PhpVersion) -> dict | None:
        """只读缓存：ini 未变（mtime + size 相同）才算命中，未命中返回 None。

        未命中时由 :meth:`_request_metrics` 在后台补算；调用方先渲染占位。
        """
        cached = self._metrics.get(v.name)
        if cached is not None and cached.get("_sig") == self._ini_sig(v):
            return cached
        return None

    def _request_metrics(self, versions: list[PhpVersion]) -> None:
        """后台补算缺失 / 过期的常用指标，结果回到主线程刷新列表与详情栏。

        指标读取是纯本地文件解析，但要按版本各读一次 ini，版本多时在主线程
        同步做会明显拖慢首屏 —— 这是本页启动耗时的主要来源，统一挪到 worker。
        """
        todo: list[PhpVersion] = []
        for v in versions:
            if v.name in self._metrics_pending:
                continue
            if not self.php_mgr.ini_ready(v):
                continue
            if self._cached_metrics(v) is not None:
                continue
            self._metrics_pending.add(v.name)
            todo.append(v)
        if not todo:
            return

        def worker():
            out: dict[str, dict] = {}
            try:
                for v in todo:
                    try:
                        m = self._compute_metrics(v)
                    except Exception:  # noqa: BLE001 - 单个版本失败不影响其它
                        m = {"ok": False, "keys": {}, "exts": [], "xdebug": False}
                    m["_sig"] = self._ini_sig(v)
                    out[v.name] = m
            finally:
                self._queue.put(("metrics", out))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    def _compute_metrics(self, v: PhpVersion) -> dict:
        """读取该版本生效 php.ini 的常用指标（无生效配置时 ``ok=False``）。"""
        info = self.php_mgr.read_key_ini(v)
        if "__error__" in info:
            return {"ok": False, "keys": {}, "exts": [], "xdebug": False}
        keys = {k: val for k, val in info.items() if not str(k).startswith("__")}
        exts = [str(e).strip().strip('"').strip("'")
                for e in info.get("__extensions__", [])]
        try:
            xdebug_on = xdebug.loader_enabled(v)
        except Exception:  # noqa: BLE001 —— 指标展示不应影响面板
            xdebug_on = False
        return {"ok": True, "keys": keys, "exts": exts, "xdebug": xdebug_on}

    def _update_metrics_bar(self) -> None:
        """把选中版本的常用指标刷到详情栏；未选中 / 无配置时给出提示。"""
        v = self._selected()
        if v is None:
            for var in self._metric_vars.values():
                var.set("—")
            self._ext_var.set(t("选中一个版本查看常用指标"))
            self._set_dep_error("")
            self._path_var.set("—")
            self._cgi_var.set("—")
            return
        m = self._cached_metrics(v)
        if m is None:
            # 指标还没算出来：先给占位，后台补算后再刷（不阻塞选中操作）
            for var in self._metric_vars.values():
                var.set(_PENDING)
            self._ext_var.set(_PENDING)
            self._set_dep_error(v.error)
            self._path_var.set(self.php_mgr.ini_target(v))
            self._cgi_var.set(v.cgi or "—")
            self._request_metrics([v])
            return
        keys = m.get("keys") or {}
        for key, _label in METRIC_ITEMS:
            self._metric_vars[key].set(keys.get(key) or "—")
        if not m.get("ok"):
            self._ext_var.set(t("（无生效配置文件，请先「初始化 php.ini」）"))
        else:
            exts = m.get("exts") or []
            stems = {os.path.splitext(e)[0].lower() for e in exts}
            hit = sum(1 for k in KEY_EXTS if k in stems)
            self._ext_var.set(
                t("共 {n} 个", n=len(exts)) + "  ·  "
                + t("关键扩展 {hit}/{total}", hit=hit, total=len(KEY_EXTS))
                + "  ·  " + t("Xdebug {state}",
                              state=t("开") if m.get("xdebug") else t("关")))
        self._set_dep_error(v.error)
        self._path_var.set(self.php_mgr.ini_target(v))
        self._cgi_var.set(v.cgi or "—")

    def _render(self, versions: list[PhpVersion]) -> None:
        self._versions = versions
        self._reload_autostart()
        self._apply_filter()

    def _apply_filter(self) -> None:
        """按搜索框过滤版本列表；空列表显示空态。"""
        q = (self._filter_var.get() or "").strip().lower()
        if q:
            shown = [v for v in self._versions
                     if q in v.name.lower()
                     or q in (v.display or "").lower()
                     or q in str(v.port)]
        else:
            shown = list(self._versions)
        self._name_to_iid.clear()
        self.tree.delete(*self.tree.get_children())
        if not shown:
            self.tree.master.pack_forget()
            if self._versions and q:
                self._empty.set_text(
                    t("无匹配版本"),
                    t("试试清空搜索，或换个关键字"),
                )
            else:
                self._empty.set_text(
                    t("未发现 PHP 版本"),
                    t("将 PHP 放进环境根目录，或使用「更多 → 下载新版本」"),
                )
            self._empty.show()
            self._filter_count.configure(
                text=t("显示 {n} / {total}", n=0, total=len(self._versions))
                if q else "")
            self._update_buttons()
            return
        self._empty.hide()
        if not self.tree.master.winfo_ismapped():
            self.tree.master.pack(fill="both", expand=True)
        for i, v in enumerate(shown):
            values, tags = self._row(v, i)
            iid = self.tree.insert("", "end", values=values, tags=tags)
            self._name_to_iid[v.name] = iid
        # 指标列先占位，后台补算（首屏不在这里读 ini）
        self._request_metrics(shown)
        self._filter_count.configure(
            text=t("显示 {n} / {total}", n=len(shown), total=len(self._versions))
            if q else "")
        self._update_buttons()

    # ------------------------------------------------------------------ #
    # 启停 / 重启
    # ------------------------------------------------------------------ #
    def _operate(self, action: str) -> None:
        v = self._selected()
        if v is None:
            messagebox.showinfo(t("提示"), t("请先在列表中选择一个 PHP 版本。"), parent=self)
            return
        if self._busy:
            return
        action_text = {"start": t("启动"), "stop": t("停止"), "restart": t("重启")}[action]
        if action == "stop" and not messagebox.askyesno(
                t("停止 PHP"),
                t("停止 [{name}] 后使用该版本的站点会无法访问（502），确定继续？", name=v.name),
                parent=self):
            return
        self._set_busy(True)
        self.notify(t("正在{action} [{name}] …", action=action_text, name=v.name))

        def worker():
            try:
                if action == "start":
                    msg = self.php_mgr.start(v)
                    # 启动/已在运行 → 纳入守护进程看护（失联自动恢复）
                    crash_watchdog.watch_version(v.name)
                elif action == "stop":
                    msg = self.php_mgr.stop(v)
                    # stop() 未抛异常说明版本已停止或本未运行 → 解除守护进程看护，
                    # 避免失联探测将其重新拉起。依据执行结果判定，不依赖消息文案。
                    crash_watchdog.unwatch(v.name)
                else:
                    msg = self.php_mgr.restart(v)
                    crash_watchdog.watch_version(v.name)
                self._queue.put(("op", (v.name, msg)))
            except PortConflictError as e:
                self._queue.put(("conflict", (v.name, str(e))))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("error", (v.name, t("{action}失败：{err}",
                                                     action=action_text, err=e))))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    def _on_op_done(self, kind: str, payload: tuple[str, str]) -> None:
        """启停/重启结果（kind 为 op 正常完成、conflict 端口冲突）。"""
        name, msg = payload
        self.notify(msg)
        if kind == "conflict":
            messagebox.showwarning(t("端口冲突"), msg, parent=self)
        else:
            messagebox.showinfo(t("操作完成"), msg, parent=self)
        self._refresh_row(name)

    # ------------------------------------------------------------------ #
    # 开机自启勾选（列表「开机自启」列）
    # ------------------------------------------------------------------ #
    def set_boot_preview(self, text: str) -> None:
        """主窗口同步「开机将启动：…」文案（设置页改策略时调用）。"""
        var = getattr(self, "_boot_preview_var", None)
        if var is None:
            return
        var.set(text or "")

    def _refresh_boot_preview(self) -> None:
        """按当前 scope / 勾选名单刷新预览（扫描完成与勾选切换后调用）。

        版本尚未扫描时只给占位：``format_php_boot_preview`` 在版本为空时
        会同步扫一遍 PHP，本方法又在面板构造阶段就被调用，直接算会把首屏
        堵在 ``php -v`` 上。扫描完成后 ``_dispatch`` 会再调一次。
        """
        if self.services is None:
            return
        if not (self.php_mgr.versions or []):
            self.set_boot_preview(t("开机将启动：（扫描版本后显示）"))
            return
        scope = self.config.get_setting(
            "autostart_php_scope", service_group.PHP_SCOPE_NEWEST)
        self.set_boot_preview(
            service_group.format_php_boot_preview(self.services, scope))

    def _reload_autostart(self) -> None:
        """从配置重读勾选名单（渲染前调用，保证列表与配置一致）。"""
        self._autostart = set(service_group.autostart_versions(self.config))

    def _on_tree_click(self, event) -> str | None:
        """点击「开机自启」列 → 切换该版本标记；其它列交给默认行为。"""
        if self.tree.identify_region(event.x, event.y) != "cell":
            return None
        if self.tree.identify_column(event.x) != f"#{_AUTOSTART_COL}":
            return None
        iid = self.tree.identify_row(event.y)
        name = next((n for n, i in self._name_to_iid.items() if i == iid), "")
        if not name:
            return None
        now = time.monotonic()
        # 双击会触发两次 Button-1：同一版本的重复点击只认第一次，避免来回翻转
        if (self._last_toggle and self._last_toggle[0] == name
                and now - self._last_toggle[1] < _TOGGLE_DEBOUNCE):
            return "break"
        self._last_toggle = (name, now)
        self._toggle_autostart(name)
        return "break"  # 勾选与选中行是两件事：不改变当前选中

    def _on_double_click(self, event) -> None:
        """双击行为不变（查看配置）；落在勾选列上时不弹窗。"""
        if (self.tree.identify_region(event.x, event.y) == "cell"
                and self.tree.identify_column(event.x) == f"#{_AUTOSTART_COL}"):
            return
        self._view_ini()

    def _toggle_autostart(self, name: str) -> None:
        """切换某版本的开机自启标记，并把启动策略切到「按 PHP 页勾选」。

        勾选框只在 scope=custom 时生效，因此首次勾选/取消时自动切换策略并提示，
        避免「勾了但开机没按它来」这种无反馈的落差。
        """
        names = set(service_group.autostart_versions(self.config))
        if name in names:
            names.discard(name)
            msg = t("已取消 [{name}] 的开机自启", name=name)
        else:
            names.add(name)
            msg = t("已勾选 [{name}] 的开机自启", name=name)
        order = {v.name: i for i, v in
                 enumerate(sorted(self._versions, key=version_key))}
        service_group.set_autostart_versions(
            self.config, sorted(names, key=lambda n: (order.get(n, len(order)), n)))
        self._autostart = names
        scope = self.config.get_setting("autostart_php_scope",
                                        service_group.PHP_SCOPE_NEWEST)
        switched = scope != service_group.PHP_SCOPE_CUSTOM
        if switched:
            self.config.set_setting("autostart_php_scope",
                                    service_group.PHP_SCOPE_CUSTOM)
        if not names:
            msg += " · " + t("未勾选任何版本，开机时按「仅最新版本」处理")
        elif switched:
            msg += " · " + t("「自动启动服务的 PHP 版本」已切换为：按 PHP 页勾选")
        self.notify(msg)
        self._refresh_row(name)
        self._refresh_boot_preview()
        if callable(self._on_autostart_change):
            try:
                self._on_autostart_change(set(names), switched)
            except Exception:  # noqa: BLE001 —— 回调异常不影响勾选本身
                pass

    # ------------------------------------------------------------------ #
    # 轻量状态刷新（定时器）
    # ------------------------------------------------------------------ #
    def auto_refresh(self) -> None:
        if self._busy or not self._versions or self._pending_row_refresh:
            return
        self._pending_row_refresh = True

        def worker():
            # 批量刷新：一次 TCP 快照 + 一次进程快照内完成全部版本状态判定
            try:
                self.php_mgr.refresh_all_status(self._versions, fast=True)
                results = {v.name: (v.running, v.pid) for v in self._versions}
            except Exception:  # noqa: BLE001
                results = {}
            self._queue.put(("status", results))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    def _apply_status(self, results: dict) -> None:
        changed = False
        by_name = {x.name: x for x in self._versions}  # 一次建表，避免逐条线性查找
        for name, (running, pid) in results.items():
            v = by_name.get(name)
            if v and (v.running != running or v.pid != pid):
                v.running, v.pid = running, pid
                changed = True
        if changed:
            self._update_rows()

    def _refresh_row(self, name: str) -> None:
        def worker():
            v = next((x for x in self._versions if x.name == name), None)
            if v is None:
                return
            try:
                v.running, v.pid = self.php_mgr.get_status(v, fast=True)
            except Exception:  # noqa: BLE001
                pass
            self._queue.put(("row", v))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    def _update_rows(self) -> None:
        self._reload_autostart()
        for i, v in enumerate(self._versions):
            iid = self._name_to_iid.get(v.name)
            if not iid:
                continue
            values, tags = self._row(v, i)
            self.tree.item(iid, values=values, tags=tags)
        self._request_metrics(self._versions)
        self._update_buttons()

    # ------------------------------------------------------------------ #
    # 辅助
    # ------------------------------------------------------------------ #
    def _selected(self) -> PhpVersion | None:
        sel = self.tree.selection()
        if not sel:
            return None
        for v in self._versions:
            if self._name_to_iid.get(v.name) == sel[0]:
                return v
        return None

    def _update_buttons(self) -> None:
        has_sel = self._selected() is not None and not self._busy
        for b in (self.btn_start, self.btn_stop, self.btn_restart, self.btn_port,
                  self.btn_ini, self.btn_edit, self.btn_check, self.btn_debug):
            b.configure(state="normal" if has_sel else "disabled")
        # 「初始化 php.ini」在「更多」菜单里：仅选中且缺 ini 时可用
        v = self._selected()
        need_ini = v is not None and not self.php_mgr.ini_ready(v)
        if self._overflow_menu is not None:
            try:
                self._overflow_menu.entryconfigure(
                    self._overflow_init_idx,
                    state="normal" if (need_ini and not self._busy) else "disabled")
            except tk.TclError:
                pass
        # 选中项变化 / 状态刷新后，同步底部常用指标
        self._update_metrics_bar()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.btn_refresh.configure(state="disabled" if busy else "normal")
        if busy:
            self.notify(t("进行中…"))
        self._update_buttons()

    # ------------------------------------------------------------------ #
    # 端口 / 配置
    # ------------------------------------------------------------------ #
    def _edit_port(self) -> None:
        v = self._selected()
        if v is None:
            return
        PortDialog(self, v, self.config, on_saved=self.refresh_versions)

    def _view_ini(self) -> None:
        v = self._selected()
        if v is None:
            return
        IniDialog(self, v, self.php_mgr)

    def _edit_ini(self) -> None:
        v = self._selected()
        if v is None:
            return
        if not self.php_mgr.ini_ready(v):
            messagebox.showwarning(
                t("无独立配置文件"),
                t("[{name}] 还没有生效的 php.ini：{path}\n"
                  "请先点「初始化 php.ini」生成配置，再使用该功能。",
                  name=v.name, path=self.php_mgr.ini_target(v)),
                parent=self,
            )
            return
        self._bind_metrics_refresh(IniEditDialog(
            self, v, self.php_mgr,
            on_restart=lambda: self._operate("restart"),
        ))

    def _recommend_settings(self) -> None:
        """按本机硬件给出 php.ini 的开发环境推荐值，由用户勾选后写入。"""
        v = self._selected()
        if v is None:
            return
        if not self.php_mgr.ini_ready(v):
            messagebox.showwarning(
                t("无独立配置文件"),
                t("[{name}] 还没有生效的 php.ini：{path}\n"
                  "请先点「初始化 php.ini」生成配置，再使用该功能。",
                  name=v.name, path=self.php_mgr.ini_target(v)),
                parent=self,
            )
            return
        from core import tuning

        profile = tuning.detect_machine()
        items = tuning.php_suggestions(v.ini, profile, v.display)
        if not items:
            messagebox.showinfo(
                t("推荐设置"),
                t("[{name}] 的 php.ini 已经符合开发环境推荐值，无需改动。", name=v.name),
                parent=self,
            )
            return
        self._bind_metrics_refresh(TuningDialog(
            self,
            t("PHP 推荐设置 · {name}", name=v.name),
            t("配置文件：{file}", file=v.ini),
            profile, items, tuning.php_notes(),
            lambda picked: self._apply_tuning(v, picked),
            php_name=v.name,
            php_running=bool(v.running),
            on_restart=lambda: self._operate("restart"),
        ))

    def _apply_tuning(self, v, items) -> tuple[bool, str]:
        """写入勾选的推荐项；返回 (是否成功, 提示文本)。"""
        from core import tuning

        res = tuning.apply_php(v.ini, items)
        self.notify(t("已按推荐值更新 {count} 项配置（{name}）",
                      count=res.get("changed", 0), name=v.name))
        return True, t("已更新 {count} 项配置，备份保留于：\n{backup}",
                       count=res.get("changed", 0), backup=res.get("backup", ""))

    def _init_ini(self) -> None:
        """为没有生效配置的 PHP 版本生成 php.ini（官方模板优先，其次内置骨架）。"""
        v = self._selected()
        if v is None:
            return
        target = self.php_mgr.ini_target(v)
        if os.path.exists(target):
            messagebox.showinfo(
                t("初始化 php.ini"),
                t("[{name}] 已有配置文件：{path}", name=v.name, path=target),
                parent=self,
            )
            self._update_buttons()
            return
        src, src_desc = self.php_mgr.ini_template(v)
        if not messagebox.askyesno(
                t("初始化 php.ini"),
                t("[{name}] 当前没有生效的 php.ini，「编辑配置 / 推荐设置」不可用。\n\n"
                  "将生成：{path}\n来源：{src}\n\n生成后需重启该版本生效。是否继续？",
                  name=v.name, path=target, src=src_desc),
                parent=self):
            return
        ok, msg = self.php_mgr.init_ini(v)
        if not ok:
            self.notify(msg)
            messagebox.showerror(t("初始化 php.ini"), msg, parent=self)
            return
        self.notify(msg)
        messagebox.showinfo(t("初始化 php.ini"), msg, parent=self)
        # v.ini 已同步：直接重绘本行，无需重新扫描
        self._update_rows()

    def _open_xdebug(self) -> None:
        """Xdebug 调试开关（写 php.ini，自动备份 + 自检，失败还原）。"""
        v = self._selected()
        if v is None:
            return
        self._bind_metrics_refresh(
            XdebugDialog(self, v, on_restart=lambda: self._operate("restart"),
                         notify=lambda msg: self.notify(msg)))

    def _self_check(self) -> None:
        v = self._selected()
        if v is None:
            return
        SelfCheckDialog(self, v, HealthMonitor())

    def _download_version(self) -> None:
        """macOS 引导 Homebrew；Windows 打开官方下载安装对话框。"""
        if not IS_WIN:
            messagebox.showinfo(
                t("macOS 安装 PHP 版本"),
                t("macOS 下请用 Homebrew 安装，phpvm 会自动发现已安装的 keg：\n\n"
                  "  brew install php@8.1        # 示例：PHP 8.1\n"
                  "  brew install php@7.4 php@5.6\n\n"
                  "安装完成回到本页点「刷新」即出现新版本。\n"
                  "也可以自行放置官方二进制到 ~/wnrp/phpNN/（含 bin/php-cgi）后刷新。"),
                parent=self,
            )
            return

        def on_installed():
            self.notify(t("新版本已安装，正在刷新列表…"))
            self.refresh_versions()

        DownloadDialog(self, self.php_mgr, self.config, on_installed=on_installed)

    def _manage_ext(self) -> None:
        v = self._selected()
        if v is None:
            return
        if not IS_WIN:
            messagebox.showinfo(
                t("macOS 扩展管理"),
                t("[{name}] 运行于 macOS，扩展不再使用 Windows .dll 安装页：\n\n"
                  "已随 brew 公式编译的扩展（redis/memcached/imap 等）装好即默认加载；\n"
                  "其它 PECL 扩展请在终端安装（默认装到当前 brew 默认 PHP，多版本并存时\n"
                  "建议先切 keg：brew link php@8.1 --force）：\n"
                  "  pecl install redis\n\n"
                  "启用/禁用请点上方「编辑配置」改对应 php.ini：\n"
                  "  extension=redis.so\n"
                  "brew 的 ini 一般在 /opt/homebrew/etc/php/<版本>/php.ini"
                  "（Intel 前缀为 /usr/local）。",
                  name=v.name),
                parent=self,
            )
            return
        self._bind_metrics_refresh(ExtensionDialog(
            self, v, self.php_mgr,
            on_restart=lambda: self._operate("restart"),
        ))

    def _composer(self) -> None:
        """检测 Composer，并在所选 PHP 版本的 PATH 下打开终端查看版本。"""
        v = self._selected()
        if v is None:
            return
        from core import tool_manager

        info = tool_manager.info()
        if not info["ok"]:
            messagebox.showinfo(t("Composer"), info["message"], parent=self)
            self.notify(t("未检测到 Composer"))
            return
        if tool_manager.open_composer_terminal(php_dir=v.dir):
            self.notify(t("Composer（{ver}）已在终端打开 · PHP 版本：{name}",
                          ver=info["version"], name=v.name))
        else:
            messagebox.showinfo(
                t("Composer"),
                t("已检测到 Composer：{path}\n{ver}\n\n"
                  "无法自动打开终端，可手动执行：\n"
                  "  set PATH={dir};%PATH%\n  composer -V",
                  path=info["path"], ver=info["version"], dir=v.dir),
                parent=self,
            )

    def _open_terminal(self) -> None:
        """新开终端，PATH 前置所选 PHP 版本目录（新窗口生效）。"""
        v = self._selected()
        if v is None:
            return
        if pu.open_terminal(cwd=v.dir, path_prepend=v.dir):
            self.notify(t("已打开终端：{name}（PATH 已前置该版本目录）", name=v.name))
        else:
            messagebox.showwarning(
                t("无法打开终端"),
                t("未找到可用的终端程序。可手动执行：\n  set PATH={dir};%PATH%", dir=v.dir),
                parent=self,
            )
