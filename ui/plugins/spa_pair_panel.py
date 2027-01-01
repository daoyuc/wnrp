# -*- coding: utf-8 -*-
"""「SPA 接口配对」页签：静态前端是否把 /api 反代到 Laravel 后端。"""
from tkinter import ttk

from core.i18n import t
from core.plugins.spa_pair import scan
from .scan_table import ScanTable


class SpaPairPanel(ttk.Frame):
    """SPA 配对面板。"""

    def __init__(self, master, config, notify):
        super().__init__(master, padding=8)
        self.config = config
        self.notify = notify
        self.shell = ScanTable(
            self, t("SPA 接口配对"),
            t("只读检查 SPA 站点与相邻 Laravel 后端，不会改 vhost"),
            ((t("域名"), 180), (t("后端"), 160), (t("API 反代"), 90),
             (t("说明"), 280)),
            (t("站点数"), t("已配对"), t("需处理")),
            auto_interval=60.0)
        self.refresh()

    def auto_refresh(self) -> None:
        if self.shell.due():
            self.refresh()

    def refresh(self) -> None:
        only = self.shell.filter_var.get().strip()
        self.shell.start(lambda: scan.report(self.config, only=only))

    def refresh_theme(self) -> None:
        self.shell.refresh_theme()

    def render(self, data: dict) -> None:
        self.shell.card_vars[0].set(str(data.get("total") or 0))
        self.shell.card_vars[1].set(str(data.get("paired") or 0))
        self.shell.card_vars[2].set(str(data.get("issues") or 0))
        self.shell.status.set(t("检查完成 · {n} 个站点", n=data.get("total") or 0))

        def values(row):
            labels = {
                "no_backend": t("未找到同项目或相邻的 Laravel 后端"),
                "no_api_proxy": t("后端存在，但 vhost 没有把 /api 反代出去"),
            }
            issues = [labels.get(code, code) for code in (row.get("issues") or [])]
            return (
                row.get("domain") or "",
                row.get("backend") or "—",
                t("有") if row.get("api_proxy") else t("无"),
                "；".join(issues),
            )

        self.shell.fill(data.get("sites") or [], values)
