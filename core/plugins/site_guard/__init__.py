# -*- coding: utf-8 -*-
"""网站入侵检测插件：扫描可疑文件、检查访问日志，并在确认后隔离或封禁。"""
import sys

from ..base import PluginSpec

MANIFEST = PluginSpec(
    key="site_guard",
    name="入侵检测",
    panel=("ui.plugins.site_guard_panel", "SiteGuardPanel"),
    default_settings={},
    platforms=("win32", "darwin", "linux"),
    description="扫描站点可疑文件、检查访问日志，并在确认后隔离或封禁来源地址",
    nav_group="diag",
)


def supported(platform: str = "") -> bool:
    return MANIFEST.platform_supported(platform or sys.platform)


__all__ = ["MANIFEST", "supported"]
