# -*- coding: utf-8 -*-
"""PHP 版本管理页：版本列表（状态灯/版本号/端口/PID/配置）+ 启停/重启/端口/配置操作。

所有耗时操作（扫描、php -v 解析、启停、状态刷新）均在后台线程执行，
通过 queue 回传 UI 线程，避免界面卡死。
"""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from core.config import Config
from core.i18n import t
from core.php_manager import PhpManager, PhpVersion, PortConflictError
from . import theme, widgets as w
from .window_utils import QueueDrainer
from .php_panel_consts import COLUMNS
from .php_panel_table import PhpTableMixin
from .php_panel_metrics import PhpMetricsMixin
from .php_panel_tools import PhpToolsMixin
from .php_panel_boot import PhpBootMixin


class PhpPanel(PhpTableMixin, PhpMetricsMixin, PhpToolsMixin, PhpBootMixin, ttk.Frame):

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
        self._drainer = QueueDrainer(self, self._queue, lambda item: self._dispatch(*item))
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
        self._drainer.start()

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
            from core import crash_watchdog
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
