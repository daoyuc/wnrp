# -*- coding: utf-8 -*-
"""PHP 页开机自启：勾选、预览与切换。"""
from core import service_group
from core.i18n import t
from core.php_manager import version_key


class PhpBootMixin:
    """PHP 页开机自启：勾选、预览与切换。由 PhpPanel 组合使用（见 php_panel.py）。"""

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
            service_group.boot_preview_text(self.services, scope))

    def _reload_autostart(self) -> None:
        """从配置重读勾选名单（渲染前调用，保证列表与配置一致）。"""
        self._autostart = set(service_group.autostart_versions(self.config))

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
