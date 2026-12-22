# -*- coding: utf-8 -*-
"""Laravel 队列插件：只读列出 queue / schedule 进程。"""
import sys

from ..base import PluginSpec
from . import scan

MANIFEST = PluginSpec(
    key="laravel_workers",
    name="Laravel 队列",
    panel=("ui.plugins.laravel_workers_panel", "LaravelWorkersPanel"),
    platforms=("win32", "darwin", "linux"),
    description="只读查看 Laravel 队列与调度进程是否在跑",
    nav_group="diag",
)


def supported(platform: str = "") -> bool:
    return MANIFEST.platform_supported(platform or sys.platform)


__all__ = ["MANIFEST", "supported", "scan"]
