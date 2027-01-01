# -*- coding: utf-8 -*-
"""「前端开发态」页签：站点当前走 Vite 热更新还是已构建产物。

只读 ``public/hot``、构建清单与本机端口，不启动 npm / Vite。
"""
from tkinter import ttk

from core.i18n import t
from core.plugins.front_dev import scan
from .scan_table import ScanTable


class FrontDevPanel(ttk.Frame):
    """前端开发态面板。"""

    def __init__(self, master, config, notify):
        super().__init__(master, padding=8)
        self.config = config
        self.notify = notify
        self.shell = ScanTable(
            self, t("前端开发态"),
            t("只读检查 public/hot、构建清单和本机端口，不会启动 Vite 或 npm"),
            ((t("域名"), 180), (t("模式"), 110), (t("Livewire"), 80),
             (t("端口"), 70), (t("清单"), 70), (t("说明"), 280)),
            (t("站点数"), t("热更新"), t("需处理")),
            auto_interval=30.0)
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
        self.shell.card_vars[1].set(str(data.get("vite_dev") or 0))
        self.shell.card_vars[2].set(str(data.get("issues") or 0))
        self.shell.status.set(t("检查完成 · {n} 个站点", n=data.get("total") or 0))

        def values(row):
            mode = row.get("mode") or ""
            note = {
                "vite_stale": t("public/hot 还在，但对应端口没有在听"),
                "missing_assets": t("有前端工程，但既没有 hot 也没有构建清单"),
            }.get(mode, "")
            labels = {
                "vite_dev": t("Vite 热更新"),
                "vite_stale": t("hot 文件残留"),
                "built": t("已构建"),
                "missing_assets": t("缺少前端产物"),
                "no_vite": t("未使用 Vite"),
                "static": t("静态站点"),
            }
            return (
                row.get("domain") or "",
                labels.get(mode, mode),
                t("是") if row.get("livewire") else "—",
                row.get("hot_port") or "—",
                t("有") if row.get("manifest") else "—",
                note,
            )

        self.shell.fill(data.get("sites") or [], values)
