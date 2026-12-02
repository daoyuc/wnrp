# -*- coding: utf-8 -*-
"""内置插件发现器（无模块开关依赖，消除 core.modules ↔ core.plugins 循环）。

仅负责遍历 ``core/plugins/*`` 子包并读取其 ``MANIFEST``（:class:`PluginSpec`）；
按模块开关过滤由上层 ``core/plugins/__init__.py::enabled_specs`` 完成。
"""
import importlib
import os
import pkgutil

from .. import run_log
from ..i18n import t
from .base import PluginSpec

_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
_PKG_NAME = __name__.rsplit(".", 1)[0]
_SCOPE = "plugin"

_cache: list[PluginSpec] | None = None


def discover(refresh: bool = False) -> list[PluginSpec]:
    """返回全部内置插件声明（按 key 排序，结果缓存）。

    单个插件导入异常 → 记 warn 并跳过；同名 key 只保留第一个。
    """
    global _cache
    if _cache is not None and not refresh:
        return list(_cache)

    found: list[PluginSpec] = []
    seen: set[str] = set()
    for info in sorted(pkgutil.iter_modules([_PLUGIN_DIR]), key=lambda i: i.name):
        if not info.ispkg or info.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module(f"{_PKG_NAME}.{info.name}")
        except Exception as e:  # noqa: BLE001 - 单个插件坏了不该拖垮启动
            run_log.warn(_SCOPE, t("插件 {name} 加载失败：{err}",
                                   name=info.name, err=f"{type(e).__name__}: {e}"))
            continue
        spec = getattr(mod, "MANIFEST", None)
        if not isinstance(spec, PluginSpec) or not spec.key:
            run_log.warn(_SCOPE, t("插件 {name} 缺少有效的 MANIFEST，已跳过",
                                   name=info.name))
            continue
        if spec.key in seen:
            run_log.warn(_SCOPE, t("插件 key 重复：{key}（{name} 已跳过）",
                                   key=spec.key, name=info.name))
            continue
        seen.add(spec.key)
        found.append(spec)

    found.sort(key=lambda s: s.key)
    _cache = found
    return list(found)


def reload() -> list[PluginSpec]:
    """丢弃缓存重新发现（测试 / 插件开关变化后强制刷新用）。"""
    global _cache
    _cache = None
    return discover()


def get(key: str) -> PluginSpec | None:
    """按 key 取插件声明；未知 key 返回 None。"""
    for spec in discover():
        if spec.key == key:
            return spec
    return None
