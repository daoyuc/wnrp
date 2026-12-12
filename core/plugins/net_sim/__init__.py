# -*- coding: utf-8 -*-
"""弱网模拟插件：站点模式中继，以及需确认的系统级出口整形。"""
import sys

from ..base import PluginSpec

MANIFEST = PluginSpec(
    key="net_sim",
    name="弱网模拟",
    panel=("ui.plugins.net_sim_panel", "NetSimPanel"),
    default_settings={"preset": "cable-fault", "mode": "sites", "duration": 600},
    platforms=("win32", "darwin", "linux"),
    description="模拟低带宽、高延迟与丢包（站点模式，或需确认的系统模式）",
    nav_group="diag",
)


def supported(platform: str = "") -> bool:
    return MANIFEST.platform_supported(platform or sys.platform)


__all__ = ["MANIFEST", "supported"]
