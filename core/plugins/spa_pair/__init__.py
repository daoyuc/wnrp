# -*- coding: utf-8 -*-
"""SPA 配对插件：检查静态前端是否把 /api 反代到 Laravel 后端。"""
import sys

from ..base import PluginSpec
from . import scan

MANIFEST = PluginSpec(
    key="spa_pair",
    name="SPA 接口配对",
    panel=("ui.plugins.spa_pair_panel", "SpaPairPanel"),
    platforms=("win32", "darwin", "linux"),
    description="检查 SPA 站点是否把 /api 反代到对应后端",
    nav_group="diag",
)


def supported(platform: str = "") -> bool:
    return MANIFEST.platform_supported(platform or sys.platform)


__all__ = ["MANIFEST", "supported", "scan"]
