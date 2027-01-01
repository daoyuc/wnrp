# -*- coding: utf-8 -*-
"""总览仪表盘页。

顶栏主操作 + 健康横幅；下方服务 metric 卡网格、告警 / 崩溃 / 近日志卡片。
数据异步聚合（core.overview），渲染在主线程；点击服务卡可跳转对应导航页。
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from core import i18n, overview as ovmod
from core.resource_monitor import format_rss as _format_rss

from . import theme
from . import widgets as w
from .window_utils import QueueDrainer

t = i18n.t


class OverviewPanel(ttk.Frame):
    def __init__(self, master, notify, php_mgr, nginx_mgr, redis_mgr,
                 mysql_mgr, vhost_mgr, config, services, on_navigate=None):
        super().__init__(master, padding=theme.PAD_MD)
        self.notify = notify
        self.php_mgr = php_mgr
        self.nginx_mgr = nginx_mgr
        self.redis_mgr = redis_mgr
        self.mysql_mgr = mysql_mgr
        self.vhost_mgr = vhost_mgr
        self.config = config
        self.services = services
        self.on_navigate = on_navigate  # callable(key: str) -> None
        self._busy = False
        self._action_busy = False
        self._queue: queue.Queue = queue.Queue()
        self._drainer = QueueDrainer(
            self, self._queue, lambda item: self._dispatch_one(*item), active_ms=120,
        )
        # 按 (kind, rname) 复用 MetricCard，避免 8s 刷新 destroy/重建闪动
        self._svc_cards: dict[tuple[str, str], w.MetricCard] = {}
        self._svc_foot_var = tk.StringVar(value="")
        self._svc_foot: ttk.Label | None = None
        self._list_cache: dict[int, tuple] = {}
        self._build()
        self.auto_refresh()
        self._drainer.start()

    def _build(self) -> None:
        # 顶部欢迎区（大标题 / 插画 / 发光圆形「全部启动」主操作）
        self._hero = w.HeroBanner(
            self,
            title=t("欢迎使用 Gearbox"),
            subtitle=t("服务健康、站点告警与最近运行"),
            action_text=t("全部启动"),
            command=self._start_all,
        )
        self._hero.pack(fill="x", pady=(0, theme.PAD_SM))
        self._toolbar = w.Toolbar(
            self,
            primary=[
                # 批量停止影响面大、误点成本高：描边红字，不与主操作同为实心
                # （同权重并排会让最危险的操作看起来最显眼、最容易误触）。
                {"text": t("全部停止"), "style": "DangerOutline.TButton",
                 "command": self._stop_all},
            ],
            secondary=[
                {"text": t("体检全部"), "command": self._diagnose_all},
                {"text": t("刷新"), "command": self.auto_refresh},
            ],
        )
        self._action_btns = list(self._toolbar.buttons)
        self._banner = w.HealthBanner(self)
        self._banner.set(w.PILL_OFF, t("加载中…"), t("…"))

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)

        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True, padx=(0, theme.PAD_SM))
        right = ttk.Frame(body)
        right.pack(side="right", fill="both", expand=True, padx=(theme.PAD_SM, 0))

        svc_box = ttk.LabelFrame(left, text=t("服务状态"), padding=theme.PAD_SM)
        svc_box.pack(fill="both", expand=True, pady=(0, theme.PAD_SM))
        self._svc_host = ttk.Frame(svc_box)
        self._svc_host.pack(fill="both", expand=True)
        for c in range(4):  # 预置 4 列，实际每行几列由服务个数决定（见 _fill_services）
            self._svc_host.columnconfigure(c, weight=0)
        self._svc_foot = ttk.Label(self._svc_host, textvariable=self._svc_foot_var,
                                   style="PageSub.TLabel")
        self._svc_empty = w.EmptyState(
            svc_box, title=t("暂无服务数据"),
            hint=t("刷新或检查环境根目录后重试"),
        )

        alert_box = ttk.LabelFrame(left, text=t("告警"), padding=theme.PAD_SM)
        alert_box.pack(fill="both", expand=True)
        self._alert_list = self._make_list(alert_box)
        self._alert_empty = w.EmptyState(
            alert_box, title=t("无告警"), hint=t("站点与 hosts 当前看起来正常"),
        )

        crash_box = ttk.LabelFrame(right, text=t("最近崩溃"), padding=theme.PAD_SM)
        crash_box.pack(fill="both", expand=True, pady=(0, theme.PAD_SM))
        self._crash_list = self._make_list(crash_box)
        # 空态给一个出口：崩溃明细在运行日志页，比只写一行「无崩溃记录」有用
        self._crash_empty = w.EmptyState(
            crash_box, title=t("无崩溃记录"), hint=t("近期没有 php-cgi 崩溃事件"),
            action_text=t("运行日志"), command=self._goto_run_log,
            action_style="Toolbar.TButton",
        )

        log_box = ttk.LabelFrame(right, text=t("最近运行日志"), padding=theme.PAD_SM)
        log_box.pack(fill="both", expand=True)
        self._log_list = self._make_list(log_box)
        self._log_list.bind("<Double-1>", self._goto_run_log)
        self._log_empty = w.EmptyState(
            log_box, title=t("暂无日志"), hint=t("操作服务后会在此显示最近记录"),
            action_text=t("刷新"), command=self.auto_refresh,
            action_style="Toolbar.TButton",
        )

    def _make_list(self, parent) -> ttk.Treeview:
        tree = ttk.Treeview(parent, columns=("text",), show="tree",
                            height=6, selectmode="browse")
        tree.column("#0", width=0, stretch=False)
        tree.column("text", stretch=True)
        tree.pack(fill="both", expand=True)
        return tree

    def _goto(self, key: str) -> None:
        if callable(self.on_navigate):
            try:
                self.on_navigate(key)
            except Exception:  # noqa: BLE001
                pass

    def _goto_run_log(self, _event=None) -> None:
        self._goto("run_log")

    # ------------------------------------------------------------------ #
    def auto_refresh(self) -> None:
        if self._busy:
            return
        self._busy = True

        def worker():
            ov = None
            metrics = None
            err = None
            try:
                # 状态探测只跑一轮（原先 build_overview + collect_metrics 各扫一遍）
                ov, metrics = ovmod.build_dashboard(
                    self.config, self.php_mgr, self.nginx_mgr,
                    self.redis_mgr, self.mysql_mgr, self.vhost_mgr)
            except Exception as e:  # noqa: BLE001
                err = e
            self._queue.put(("data", (ov, metrics, err)))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    def _start_drain(self) -> None:
        self._drainer.start()

    def _dispatch_one(self, kind: str, payload) -> None:
        if kind == "data":
            ov, metrics, err = payload
            if err is not None:
                self._busy = False
                self.notify(t("总览聚合失败：{err}", err=err))
            else:
                self._render(ov, metrics)
        elif kind == "diag_error":
            self._set_action_busy(False)
            self.notify(payload)
        else:  # diag_result
            self._set_action_busy(False)
            err, warn, total = payload
            messagebox.showinfo(
                t("体检结果"),
                t("共 {n} 个站点，错误 {e} 项，警告 {w} 项",
                  n=total, e=err, w=warn), parent=self)

    def refresh_theme(self) -> None:
        """主题热切换：metric 卡样式由 ttk 重建；列表无需自绘。"""
        return

    def _render(self, ov, metrics=None) -> None:
        self._busy = False
        if ov is None:
            return
        if ov.health == "err":
            self._banner.set(
                w.PILL_ERR, t("关键服务未运行，请检查 Nginx / PHP"), t("异常"))
        elif ov.health == "warn":
            self._banner.set(
                w.PILL_WARN,
                t("存在 {n} 项告警", n=len(ov.alerts)),
                t("告警"))
        else:
            self._banner.set(
                w.PILL_OK,
                t("环境正常 · 全部在线 · 共 {n} 个站点", n=ov.site_count),
                t("健康"))

        self._fill_services(ov, metrics)
        self._fill_list(self._alert_list, self._alert_empty,
                        self._group_lines(ov.alerts), empty_ok=True)
        self._fill_list(self._crash_list, self._crash_empty,
                        ov.crashes, empty_ok=True)
        self._fill_list(self._log_list, self._log_empty,
                        ov.recent_logs, empty_ok=True)

    def _fill_services(self, ov, metrics=None) -> None:
        res_map: dict = {}
        if metrics:
            for s in metrics.get("services", []):
                res_map[(s["kind"], s["name"])] = s

        def res_hint(kind, name, running: bool) -> str:
            if not running:
                return t("已停止")
            s = res_map.get((kind, name))
            if not s or not s["running"]:
                return ""
            mem = _format_rss(s["rss_bytes"])
            cpu = (f"{s['cpu_percent']:.0f}%" if s["cpu_percent"] >= 0
                   else t("未知"))
            return t("{mem} · CPU {cpu}", mem=mem, cpu=cpu)

        rows = []
        rows.append(("Nginx", ov.nginx.running, ov.nginx.detail or "",
                     "nginx", "Nginx", "nginx"))
        if ov.php:
            for s in ov.php:
                rows.append((self._svc_title(t("PHP"), s.name), s.running, s.detail,
                             "php", s.name, "php"))
        else:
            rows.append((t("PHP"), False, t("未检测到版本"), "php", "", "php"))
        for s in ov.redis:
            rows.append((self._svc_title(t("Redis"), s.name), s.running, s.detail,
                         "redis", s.name, "redis"))
        for s in ov.mysql:
            rows.append((self._svc_title(t("MySQL"), s.name), s.running, s.detail,
                         "mysql", s.name, "mysql"))

        if not rows:
            if self._svc_host.winfo_ismapped():
                self._svc_host.pack_forget()
            self._svc_empty.show()
            return
        self._svc_empty.hide()
        if not self._svc_host.winfo_ismapped():
            self._svc_host.pack(fill="both", expand=True)

        # 4 个服务以内用 2 列；更多服务用 3 列，保证默认窗口里能看到全部卡片。
        # hint 按卡片宽度换行，避免 3 列时把左栏撑出横向滚动条。
        cols = 2 if len(rows) <= 4 else 3
        for c in range(4):
            self._svc_host.columnconfigure(c, weight=1 if c < cols else 0)
        wanted: set[tuple[str, str]] = set()
        for i, (label, running, detail, kind, rname, nav_key) in enumerate(rows):
            key = (kind, rname)
            wanted.add(key)
            value = t("运行中") if running else t("已停止")
            hint_parts = [p for p in (detail, res_hint(kind, rname, running)) if p]
            hint = " · ".join(hint_parts)
            card = self._svc_cards.get(key)
            if card is None:
                card = w.MetricCard(
                    self._svc_host, label=label, value=value, hint=hint,
                    on_click=(lambda k=nav_key: self._goto(k)),
                )
                self._svc_cards[key] = card
            else:
                card.label_var.set(label)
                card.set(value, hint, animate=True)
            r, c = divmod(i, cols)
            card.grid(row=r, column=c, sticky="nsew",
                      padx=theme.PAD_XS, pady=theme.PAD_XS)

        for key in list(self._svc_cards):
            if key not in wanted:
                self._svc_cards.pop(key).destroy()

        summary = ""
        if metrics:
            tot = metrics.get("totals") or {}
            if tot:
                mem = _format_rss(tot.get("rss_bytes", 0))
                cpu = (f"{tot['cpu_percent']:.0f}%"
                       if tot.get("cpu_percent", -1) >= 0 else t("未知"))
                summary = t("合计 · {n} 个服务运行中 · 内存 {mem} · CPU {cpu}",
                            n=tot.get("service_count", 0), mem=mem, cpu=cpu)
        self._svc_foot_var.set(summary)
        if self._svc_foot is not None:
            if summary:
                foot_row = (len(rows) + cols - 1) // cols
                self._svc_foot.grid(row=foot_row, column=0, columnspan=cols,
                                   sticky="w", pady=(theme.PAD_SM, 0))
            else:
                self._svc_foot.grid_forget()
        self._wrap_service_hints(cols)

    def _wrap_service_hints(self, cols: int) -> None:
        """按当前列宽给服务卡 hint 换行。首屏返回后再排版，避免卡住启动。"""
        self._svc_wrap_cols = cols
        if not getattr(self, "_svc_wrap_bound", False):
            self._svc_host.bind("<Configure>", self._on_svc_host_configure, add="+")
            self._svc_wrap_bound = True
        if not getattr(self, "_svc_wrap_ready", False):
            self.after(120, self._arm_service_hint_wrap)
            return
        self._apply_service_hint_wrap()

    def _arm_service_hint_wrap(self) -> None:
        self._svc_wrap_ready = True
        self._apply_service_hint_wrap()

    def _on_svc_host_configure(self, _event=None) -> None:
        if getattr(self, "_svc_wrap_ready", False):
            self._apply_service_hint_wrap()

    def _apply_service_hint_wrap(self) -> None:
        cols = int(getattr(self, "_svc_wrap_cols", 0) or 0)
        host_w = int(self._svc_host.winfo_width() or 0)
        if host_w <= 1 or cols <= 0:
            return
        # 网格 padx + 卡片内边距之后，hint 才能按列宽换行而不撑出横向滚动。
        card_w = max(96, host_w // cols - 2 * theme.PAD_XS - theme.PAD_MD)
        if card_w == getattr(self, "_svc_wrap_width", None):
            return
        self._svc_wrap_width = card_w
        for card in self._svc_cards.values():
            try:
                card.hint_lbl.configure(wraplength=card_w)
            except tk.TclError:
                pass

    @staticmethod
    def _svc_title(prefix: str, name: str) -> str:
        """服务卡标题：实例名与服务名相同时不重复。

        总览的服务名来自目录名（PHP → ``php``，Redis 默认实例 → ``Redis``），
        直接拼成「PHP php」「Redis Redis」既重复又呆板。
        """
        n = str(name or "").strip()
        if not n or n.lower() == str(prefix).lower():
            return str(prefix)
        return f"{prefix} · {n}"

    @staticmethod
    def _group_lines(items: list) -> list:
        """把重复的告警合并成「文案 ×N」。

        告警是按站点逐条生成的：同一个端口被 6 个站点引用就会连出 6 行完全
        相同的「端口未映射：9000（php82）」，把真正不同的告警淹掉。
        """
        counts: dict[str, int] = {}
        order: list[str] = []
        for line in items or ():
            text = str(line)
            if text not in counts:
                counts[text] = 0
                order.append(text)
            counts[text] += 1
        return [f"{k} ×{counts[k]}" if counts[k] > 1 else k for k in order]

    def _fill_list(self, tree: ttk.Treeview, empty: w.EmptyState,
                   items: list, *, empty_ok: bool) -> None:
        cache_key = id(tree)
        snapshot = tuple(items or ())
        changed = self._list_cache.get(cache_key) != snapshot
        now_empty = not snapshot

        # 显隐校正必须每次都做，且不能以 winfo_ismapped() 作为前提：首帧页面
        # 尚未映射时它是 False，会跳过 pack_forget，之后快照相同就再没人纠正 ——
        # 空 Treeview 一直占着 184px，把空态文字挤到下半部分（总览右列曾如此）。
        # pack_forget()/pack() 本身对已隐藏/已显示的控件都是幂等的。
        if now_empty:
            if changed:
                self._list_cache[cache_key] = snapshot
                if tree.get_children():
                    tree.delete(*tree.get_children())
            tree.pack_forget()
            empty.show()
            return

        if changed:
            self._list_cache[cache_key] = snapshot
            tree.delete(*tree.get_children())
            for line in snapshot:
                tree.insert("", "end", values=(line,))
        empty.hide()
        tree.pack(fill="both", expand=True)

    def _set_action_busy(self, busy: bool) -> None:
        self._action_busy = busy
        w.set_busy(self._action_btns, busy)
        self._hero.set_busy(busy)
        if busy:
            self.notify(t("进行中…"))

    def _start_all(self) -> None:
        if self._action_busy:
            return
        self._set_action_busy(True)
        try:
            msg = self.services.start_all()
        except Exception as e:  # noqa: BLE001
            self._set_action_busy(False)
            self.notify(t("全部启动失败：{err}", err=e))
            return
        self._set_action_busy(False)
        self.notify(msg)
        self.auto_refresh()

    def _stop_all(self) -> None:
        if self._action_busy:
            return
        from .confirm import confirm_stop_all
        if not confirm_stop_all(self.winfo_toplevel()):
            return
        self._set_action_busy(True)
        try:
            msg = self.services.stop_all()
        except Exception as e:  # noqa: BLE001
            self._set_action_busy(False)
            self.notify(t("全部停止失败：{err}", err=e))
            return
        self._set_action_busy(False)
        self.notify(msg)
        self.auto_refresh()

    def _diagnose_all(self) -> None:
        if self._action_busy:
            return
        self._set_action_busy(True)

        def worker():
            try:
                err, warn, total = ovmod.diagnose_all(
                    self.config, self.vhost_mgr, self.php_mgr, self.nginx_mgr)
            except Exception as e:  # noqa: BLE001
                self._queue.put(("diag_error", t("体检失败：{err}", err=e)))
                return
            self._queue.put(("diag_result", (err, warn, total)))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()
