# -*- coding: utf-8 -*-
"""「PWA 就绪」页签：manifest / Service Worker / 安全上下文 / 缓存头。

探测地址只由 vhost 域名和文档根里实际存在的文件名拼出。
"""
from tkinter import ttk

from core.i18n import t
from core.plugins.pwa_ready import scan
from .scan_table import ScanTable


class PwaReadyPanel(ttk.Frame):
    """PWA 就绪面板。"""

    def __init__(self, master, config, notify):
        super().__init__(master, padding=8)
        self.config = config
        self.notify = notify
        self.shell = ScanTable(
            self, t("PWA 就绪"),
            t("只探测 vhost 域名上已存在的 manifest 与 Service Worker，不跟随重定向"),
            ((t("域名"), 180), (t("Manifest"), 150), (t("Worker"), 140),
             (t("安全上下文"), 90), (t("说明"), 280)),
            (t("站点数"), t("就绪"), t("需处理")),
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
        self.shell.card_vars[1].set(str(data.get("ready") or 0))
        self.shell.card_vars[2].set(str(data.get("issues") or 0))
        self.shell.status.set(t("检查完成 · {n} 个站点", n=data.get("total") or 0))

        def values(row):
            labels = {
                "not_pwa": t("未发现 manifest 或 Service Worker"),
                "no_manifest": t("缺少 Web App Manifest"),
                "no_worker": t("缺少 Service Worker"),
                "insecure_context": t("当前不是安全上下文（需要 HTTPS 或 localhost）"),
                "manifest_unreachable": t("manifest 探测失败"),
                "manifest_http": t("manifest 返回错误状态"),
                "worker_http": t("Service Worker 无法读取"),
                "worker_cached": t("Service Worker 被长缓存，更新可能不生效"),
                "no_start_url": t("manifest 没有 start_url"),
            }
            issues = [labels.get(code, code) for code in (row.get("issues") or [])]
            return (
                row.get("domain") or "",
                row.get("manifest") or "—",
                ", ".join(row.get("workers") or []) or "—",
                t("是") if row.get("secure_context") else t("否"),
                "；".join(issues),
            )

        self.shell.fill(data.get("sites") or [], values)
