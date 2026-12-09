# -*- coding: utf-8 -*-
"""PHP 页顶部指标条（内存 / 扩展依赖状态）。"""
import os
import threading
import tkinter as tk
from tkinter import ttk
from core import xdebug
from core.i18n import t
from core.php_manager import PhpVersion
from . import theme
from .php_panel_consts import _PENDING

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


class PhpMetricsMixin:
    """PHP 页顶部指标条（内存 / 扩展依赖状态）。由 PhpPanel 组合使用（见 php_panel.py）。"""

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
        # 未选中版本时只留一行提示：否则十几个格子全显示「—」，整块看起来像
        # 没加载完（占 178px 却没有任何信息）。
        self._metrics_hint = ttk.Label(box, text=t("选中一个版本查看常用指标"),
                                       style="SubTitle.TLabel")
        grid = ttk.Frame(box, style="Card.TFrame")
        self._metrics_grid = grid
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

    def _show_metrics_body(self, show: bool) -> None:
        """指标网格显隐：未选中版本时收起网格，只显示一行提示。"""
        if show:
            self._metrics_hint.pack_forget()
            if not self._metrics_grid.winfo_ismapped():
                self._metrics_grid.pack(fill="x")
        else:
            self._metrics_grid.pack_forget()
            if not self._metrics_hint.winfo_ismapped():
                self._metrics_hint.pack(anchor="w")

    def _update_metrics_bar(self) -> None:
        """把选中版本的常用指标刷到详情栏；未选中 / 无配置时给出提示。"""
        v = self._selected()
        self._show_metrics_body(v is not None)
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
