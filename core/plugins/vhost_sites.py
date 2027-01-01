# -*- coding: utf-8 -*-
"""从 nginx vhost 展开站点，并定位对应的项目根（只读）。

站点来源与巡检插件相同：只认 ``VhostManager.scan()`` 的 ``server_name``，
跳过泛解析、非法域名和已禁用站点。项目根只看文档根及其上一级的标志文件，
不读 ``.phpvm.json``，不把项目内文本当命令。
"""
from __future__ import annotations

import os

_MARKERS = ("artisan", "composer.json", "package.json", "vite.config.js",
            "vite.config.ts", "vite.config.mjs")
_DOCROOT_NAMES = {"public", "site-dist", "dist", "build", "html"}


def site_rows(config=None, entries=None, include_disabled: bool = False) -> list[dict]:
    """展开为每域名一行：domain / root / project / php_version / file。"""
    from core.plugins.site_health.probe import targets

    if entries is None:
        from core.vhost_manager import VhostManager

        entries = VhostManager(config).scan(include_disabled=include_disabled)
    rows = []
    for item in targets(entries, include_disabled=include_disabled):
        root = os.path.abspath(item.get("root") or "")
        rows.append({
            "domain": item["domain"],
            "root": root,
            "project": project_root(root),
            "php_version": item.get("php_version") or "",
            "file": item.get("file") or "",
        })
    return rows


def project_root(docroot: str) -> str:
    """文档根对应的项目根；找不到标志文件时退回文档根自身。"""
    root = os.path.abspath(docroot or "")
    if not root:
        return ""
    if _has_marker(root):
        return root
    parent = os.path.dirname(root)
    name = os.path.basename(root).lower()
    if name in _DOCROOT_NAMES and parent and _has_marker(parent):
        return parent
    if parent and _has_marker(parent):
        return parent
    return root


def _has_marker(path: str) -> bool:
    return any(os.path.isfile(os.path.join(path, name)) for name in _MARKERS)


def read_text(path: str, limit: int = 65536) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(limit)
    except OSError:
        return ""
