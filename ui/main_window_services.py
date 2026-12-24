# -*- coding: utf-8 -*-
"""主窗口服务编排：开机将启动预览、自启策略、一键启停。"""
import threading
import tkinter as tk
from core import run_log
from core.i18n import t
from core.service_group import PHP_SCOPE_CUSTOM, PHP_SCOPE_NEWEST, PHP_SCOPES, boot_preview_text, scope_label


class ServicesMixin:
    """主窗口服务编排：开机将启动预览、自启策略、一键启停。由 MainWindow 组合使用（见 main_window.py）。"""

    def _autostart_php_scope(self) -> str:
        """自动启动服务时使用的 PHP 启动范围（取值非法/缺失时回落「仅最新版本」）。"""
        scope = self.config.get_setting("autostart_php_scope", PHP_SCOPE_NEWEST)
        return scope if scope in PHP_SCOPES else PHP_SCOPE_NEWEST

    def _refresh_php_boot_preview(self) -> None:
        """刷新设置页与 PHP 页的「开机将启动：…」预览。

        版本尚未扫描时**只显示占位文案**：``format_php_boot_preview`` 在
        ``php_mgr.versions`` 为空时会同步扫一遍 PHP（``php -v`` 子进程），
        而本方法在设置页构造阶段就会执行一次 —— 直接调用等于把首屏堵在扫描上。
        扫描完成（导航状态点那一轮）后会把 ``_php_versions_scanned`` 置真并再刷一次。
        """
        versions = getattr(self.php_mgr, "versions", None) or []
        if versions or getattr(self, "_php_versions_scanned", False):
            text = boot_preview_text(self.services, self._autostart_php_scope())
        else:
            text = t("开机将启动：（扫描版本后显示）")
        sp = getattr(self, "settings_panel", None)
        # 设置页未打开时不要为了预览文案把整页建出来
        if sp is not None and getattr(sp, "built", True):
            sp.set_boot_preview(text)
        panel = getattr(self, "php_panel", None)
        # 惰性页面未构造时不能 hasattr：那会触发 ensure() 把整页建出来
        if (panel is not None and getattr(panel, "built", True)
                and hasattr(panel, "set_boot_preview")):
            try:
                panel.set_boot_preview(text)
            except tk.TclError:
                pass

    def _on_php_autostart_change(self, names: set, switched: bool) -> None:
        """PHP 页勾选「开机自启」后：同步设置页下拉框显示并记一条日志。

        面板自身已提示用户，这里只负责让设置页不显示过期值（勾选会隐式切换策略）。
        """
        sp = getattr(self, "settings_panel", None)
        if sp is not None and getattr(sp, "built", True):
            try:
                sp.sync_service_scope()
            except tk.TclError:  # 窗口正在销毁
                pass
        self._refresh_php_boot_preview()
        run_log.info("env", t("开机自启勾选的 PHP 版本：{names}",
                              names="、".join(sorted(names)) or t("无")))
        if switched:
            run_log.info("env", t("自动启动服务的 PHP 版本：{scope}",
                                  scope=scope_label(PHP_SCOPE_CUSTOM)))

    def _maybe_start_services_on_launch(self) -> None:
        """设置里开启「启动时自动启动全部服务」时调起整套服务。

        PHP 只按 `autostart_php_scope`（默认仅最新版本）启动，不会一次拉起全部版本；
        逐项成败由 ServiceGroup 写入运行日志（core.run_log），此处只记录开始/异常。
        """
        if not self.config.get_setting("start_services_on_launch", False):
            return
        scope = self._autostart_php_scope()
        run_log.info("app", t("启动时自动启动全部服务：开始（PHP：{scope}）",
                              scope=scope_label(scope)))
        self.set_log(t("正在启动全部服务…"))

        def worker():
            try:
                msg = self.services.start_all(php_scope=scope)
            except Exception as e:  # noqa: BLE001
                msg = f"{type(e).__name__}：{e}"
                run_log.error("app", t("启动时自动启动全部服务失败：{msg}", msg=msg))
            self._tray_queue.put((msg, "info"))

        threading.Thread(target=worker, daemon=True).start()
        self._start_tray_drain()

    def _all_services(self, action: str) -> None:
        """一键启停整套服务（Nginx + 各 PHP + Redis + MySQL），后台执行。"""
        title = t("全部启动") if action == "start" else t("全部停止")
        if action == "stop":
            from .confirm import confirm_stop_all
            if not confirm_stop_all(self):
                return
        self.set_log(t("正在{title}…", title=title))

        def worker():
            try:
                msg = (self.services.start_all() if action == "start"
                       else self.services.stop_all())
            except Exception as e:  # noqa: BLE001
                msg = f"{type(e).__name__}：{e}"
                run_log.error("services", t("{title}失败：{msg}", title=title, msg=msg))
                self._tray_queue.put((msg, "error"))
                return
            self._tray_queue.put((msg, "info"))

        threading.Thread(target=worker, daemon=True).start()
        self._start_tray_drain()

    def _offer_restart_now(self, title: str, detail: str) -> None:
        """语言等「必须重启」改动：询问是否立即重启。"""
        from .confirm import offer_restart_now
        self.set_log(detail)
        if offer_restart_now(self, title=title, detail=detail):
            self._do_restart()
