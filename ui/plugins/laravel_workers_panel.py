# -*- coding: utf-8 -*-
"""「Laravel 队列」页签：只读列出 queue / schedule 进程。"""
from tkinter import ttk

from core.i18n import t
from core.plugins.laravel_workers import scan
from .scan_table import ScanTable


class LaravelWorkersPanel(ttk.Frame):
    """Laravel 队列面板。"""

    def __init__(self, master, config, notify):
        super().__init__(master, padding=8)
        self.config = config
        self.notify = notify
        self.shell = ScanTable(
            self, t("Laravel 队列"),
            t("只读查看 artisan queue / schedule / horizon 进程，不会启动或停止它们"),
            ((t("域名"), 180), (t("队列"), 70), (t("调度"), 70),
             (t("进程"), 80), (t("说明"), 280)),
            (t("项目数"), t("有进程"), t("未运行")),
            auto_interval=30.0)
        self.refresh()

    def auto_refresh(self) -> None:
        if self.shell.due():
            self.refresh()

    def refresh(self) -> None:
        self.shell.start(lambda: scan.report(self.config))

    def refresh_theme(self) -> None:
        self.shell.refresh_theme()

    def render(self, data: dict) -> None:
        total = int(data.get("total") or 0)
        running = int(data.get("running") or 0)
        self.shell.card_vars[0].set(str(total))
        self.shell.card_vars[1].set(str(running))
        self.shell.card_vars[2].set(str(max(0, total - running)))
        self.shell.status.set(t("检查完成 · {n} 个项目 · {p} 个进程",
                                n=total, p=data.get("processes") or 0))

        def values(row):
            workers = row.get("workers") or []
            note = "；".join(
                f"{item.get('kind')}#{item.get('pid')}" for item in workers)
            if not workers:
                note = t("没有发现队列或调度进程")
            return (
                row.get("domain") or "",
                row.get("queue") or 0,
                row.get("schedule") or 0,
                len(workers),
                note,
            )

        self.shell.fill(data.get("sites") or [], values)
