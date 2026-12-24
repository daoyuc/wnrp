# -*- coding: utf-8 -*-
"""前端开发态插件：站点当前是 Vite 热更新、已构建，还是产物缺失。"""
import sys

from ..base import PluginSpec

MANIFEST = PluginSpec(
    key="front_dev",
    name="前端开发态",
    panel=("ui.plugins.front_dev_panel", "FrontDevPanel"),
    platforms=("win32", "darwin", "linux"),
    description="检查站点当前走 Vite 热更新还是已构建产物",
    nav_group="diag",
)


def supported(platform: str = "") -> bool:
    return MANIFEST.platform_supported(platform or sys.platform)


__all__ = ["MANIFEST", "supported", "scan"]


def __getattr__(name: str):
    if name == "scan":
        import importlib
        return importlib.import_module(__name__ + ".scan")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
