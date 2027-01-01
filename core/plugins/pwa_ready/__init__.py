# -*- coding: utf-8 -*-
"""PWA 就绪插件：检查 manifest、Service Worker、安全上下文与缓存头。"""
import sys

from ..base import PluginSpec

MANIFEST = PluginSpec(
    key="pwa_ready",
    name="PWA 就绪",
    panel=("ui.plugins.pwa_ready_panel", "PwaReadyPanel"),
    default_settings={"scheme": "http"},
    platforms=("win32", "darwin", "linux"),
    description="检查站点的 manifest、Service Worker 与缓存策略",
    nav_group="diag",
)


def supported(platform: str = "") -> bool:
    return MANIFEST.platform_supported(platform or sys.platform)


__all__ = ["MANIFEST", "supported", "scan"]


def __getattr__(name: str):
    # 发现阶段只读 MANIFEST；扫描实现等面板 / CLI 真正用到再导入。
    if name == "scan":
        import importlib
        return importlib.import_module(__name__ + ".scan")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
