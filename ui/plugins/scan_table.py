# -*- coding: utf-8 -*-
"""只读巡检面板的共用壳：工具条、指标卡、表格、worker 队列。

各插件面板自己实现 ``auto_refresh()`` / ``refresh_theme()``（契约按类体检查），
这里只复用布局与轮询，不发网络请求、不写文件。
"""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from core import process_utils as pu
from core import run_log
from core.i18n import t
from .. import theme
from .. import widgets as w
from ..window_utils import rearm_poll


class ScanTable:
    """挂在 ttk.Frame 上的表格巡检壳。panel 必须有 config / notify。"""

    def __init__(self, panel, title: str, hint: str, columns, cards,
                 auto_interval: float = 60.0):
        self.panel = panel
        self.title = title
        self.hint = hint
        self.columns = columns
        self.cards = cards
        self.auto_interval = auto_interval
        self.queue: queue.Queue = queue.Queue()
        self.busy = False
        self.data: dict = {}
        self.rows: dict[str, dict] = {}
        self.last_scan = 0.0
        self.status = tk.StringVar(value=t("就绪"))
        self.filter_var = tk.StringVar()
        self.card_vars = [tk.StringVar(value="—") for _ in cards]
        self._build()
        # 首次 refresh 必须由面板在 ``self.shell = ScanTable(...)`` 赋值完成后再调，
        # 否则 refresh() 读 self.shell 会 AttributeError，惰性页工厂吞掉异常后右侧空白。
        self._poll()

    def _build(self) -> None:
        panel = self.panel
        header = w.PageHeader(panel, title=self.title, subtitle=t("就绪"))
        self.status = header.subtitle_var
        w.Toolbar(panel, secondary=[{"text": t("刷新"), "command": panel.refresh}])

        frow = ttk.Frame(panel)
        frow.pack(fill="x", pady=(0, theme.PAD_SM))
        ttk.Label(frow, text=t("域名过滤"),
                  style="PageSub.TLabel").pack(side="left")
        entry = ttk.Entry(frow, textvariable=self.filter_var, width=18)
        entry.pack(side="left", padx=(theme.PAD_SM, 0))
        entry.bind("<Return>", lambda e: panel.refresh())
        entry.bind("<Escape>", lambda e: (self.filter_var.set(""), panel.refresh()))

        cards = ttk.Frame(panel)
        cards.pack(fill="x", pady=(0, theme.PAD_SM))
        for title, var in zip(self.cards, self.card_vars):
            w.MetricCard(cards, label=title, value_var=var).pack(
                side="left", fill="x", expand=True, padx=(0, theme.PAD_SM))

        wrap = ttk.Frame(panel)
        wrap.pack(fill="both", expand=True)
        body = ttk.Frame(wrap)
        body.pack(side="top", fill="both", expand=True)
        heads = tuple(col[0] for col in self.columns)
        self.tree = ttk.Treeview(body, columns=heads, show="headings",
                                 selectmode="browse")
        for col in self.columns:
            self.tree.heading(col[0], text=col[0])
            self.tree.column(col[0], width=col[1], anchor="w", stretch=False)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(xscrollcommand=hsb.set)
        hsb.pack(side="bottom", fill="x")
        self.tree.bind("<Double-1>", self._on_open)
        ttk.Label(panel, text=self.hint, style="CardDim.TLabel").pack(
            anchor="w", pady=(theme.PAD_SM, 0))
        self.refresh_theme()

    def due(self) -> bool:
        if self.busy:
            return False
        return time.monotonic() - self.last_scan >= self.auto_interval

    def start(self, worker) -> None:
        if self.busy:
            return
        self.busy = True
        self.last_scan = time.monotonic()
        self.status.set(t("正在检查…"))
        threading.Thread(target=self._run, args=(worker,), daemon=True).start()

    def _run(self, worker) -> None:
        try:
            self.queue.put(("data", worker()))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("error", f"{type(exc).__name__}: {exc}"))

    def _poll(self) -> None:
        while True:
            try:
                msg = self.queue.get_nowait()
            except queue.Empty:
                break
            if msg[0] == "data":
                self.busy = False
                self.data = msg[1] or {}
                try:
                    self.panel.render(self.data)
                except Exception as exc:  # noqa: BLE001
                    run_log.error("plugin", t("{title}渲染失败：{err}",
                                              title=self.title, err=exc))
            else:
                self.busy = False
                self.status.set(t("检查失败"))
                run_log.error("plugin", t("{title}失败：{err}",
                                          title=self.title, err=msg[1]))
        rearm_poll(self.panel, self._poll, 200)

    def refresh_theme(self) -> None:
        tree = getattr(self, "tree", None)
        if tree is None:
            return
        tree.tag_configure("odd", background=theme.ROW_ALT)
        tree.tag_configure("even", background=theme.CARD_BG)
        tree.tag_configure("ok", foreground=theme.OK)
        tree.tag_configure("warn", foreground=theme.WARN)
        tree.tag_configure("skip", foreground=theme.TEXT_DIM)

    def fill(self, rows, values_of) -> None:
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for i, row in enumerate(rows or []):
            level = str(row.get("level") or "ok")
            item_id = self.tree.insert(
                "", "end", values=values_of(row),
                tags=("odd" if i % 2 else "even",
                      level if level in ("ok", "warn", "skip") else "warn"))
            self.rows[item_id] = row

    def _on_open(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        row = self.rows.get(selection[0]) or {}
        path = str(row.get("project") or row.get("root") or "")
        if not path:
            return
        try:
            pu.open_path(path)
        except Exception as exc:  # noqa: BLE001
            run_log.error("plugin", t("打开目录失败：{err}", err=exc))
            return
        self.panel.notify(t("已打开目录：{path}", path=path))
