# -*- coding: utf-8 -*-
"""前端开发态：判断站点当前吃的是 Vite 热更新还是已构建产物。

只读项目标志文件、``public/hot`` 与本机端口，不启动 npm / Vite，
不改 nginx。``public/hot`` 的内容只用来解析本机端口，不把其中的 URL
交给浏览器。
"""
from __future__ import annotations

import os
import socket
from urllib.parse import urlsplit

from core.plugins.vhost_sites import read_text, site_rows

MODE_LABELS = {
    "vite_dev": "Vite 热更新",
    "vite_stale": "hot 文件残留",
    "built": "已构建",
    "missing_assets": "缺少前端产物",
    "no_vite": "未使用 Vite",
    "static": "静态站点",
}
ISSUE_MESSAGES = {
    "vite_stale": "public/hot 还在，但对应端口没有在听",
    "missing_assets": "有前端工程，但既没有 hot 也没有构建清单",
}

_VITE_FILES = ("vite.config.js", "vite.config.ts", "vite.config.mjs")


def report(config=None, entries=None, only: str = "") -> dict:
    rows = []
    needle = (only or "").strip().lower()
    for site in site_rows(config, entries=entries):
        if needle and needle not in site["domain"] and needle not in site["project"].lower():
            continue
        rows.append(inspect_site(site))
    counts = {}
    for row in rows:
        counts[row["mode"]] = counts.get(row["mode"], 0) + 1
    return {
        "ok": True,
        "total": len(rows),
        "vite_dev": counts.get("vite_dev", 0),
        "issues": sum(1 for row in rows if row["level"] != "ok"),
        "sites": rows,
    }


def inspect_site(site: dict) -> dict:
    project = site["project"]
    root = site["root"]
    has_vite = any(os.path.isfile(os.path.join(project, name)) for name in _VITE_FILES)
    has_mix = os.path.isfile(os.path.join(project, "webpack.mix.js"))
    livewire = _composer_has(project, "livewire/livewire")
    hot_path = _hot_path(project, root)
    hot_url = read_text(hot_path, 512).strip().splitlines()[0] if hot_path else ""
    port = _hot_port(hot_url)
    listening = _port_open(port) if port else False
    manifest = _manifest_path(project, root)
    if hot_path and listening:
        mode, level = "vite_dev", "ok"
    elif hot_path:
        mode, level = "vite_stale", "warn"
    elif manifest or _mix_manifest(project, root) or _spa_dist(root):
        mode, level = "built", "ok"
    elif has_vite or has_mix:
        mode, level = "missing_assets", "warn"
    elif site.get("php_version") or os.path.isfile(os.path.join(project, "artisan")):
        mode, level = "no_vite", "ok"
    else:
        mode, level = "static", "ok"
    return {
        "domain": site["domain"],
        "project": project,
        "root": root,
        "mode": mode,
        "level": level,
        "livewire": livewire,
        "vite": has_vite,
        "hot": bool(hot_path),
        "hot_port": port,
        "listening": listening,
        "manifest": bool(manifest),
        "label": MODE_LABELS[mode],
    }


def _composer_has(project: str, package: str) -> bool:
    text = read_text(os.path.join(project, "composer.json"), 200000)
    return f'"{package}"' in text


def _asset_roots(project: str, root: str) -> list[str]:
    """只看当前站点文档根；Laravel 的 public 仅在文档根就是它时才回看项目根。"""
    roots = [os.path.abspath(root or "")]
    public = os.path.abspath(os.path.join(project, "public"))
    project_abs = os.path.abspath(project or "")
    if roots[0] in {public, project_abs}:
        for extra in (public, project_abs):
            if extra not in roots:
                roots.append(extra)
    return [item for item in roots if item]


def _hot_path(project: str, root: str) -> str:
    for base in _asset_roots(project, root):
        path = os.path.join(base, "hot")
        if os.path.isfile(path):
            return path
    return ""


def _manifest_path(project: str, root: str) -> str:
    for base in _asset_roots(project, root):
        for path in (
            os.path.join(base, "build", "manifest.json"),
            os.path.join(base, "manifest.json"),
        ):
            if os.path.isfile(path):
                return path
    return ""


def _spa_dist(root: str) -> bool:
    """静态产物目录：有 index.html、没有 index.php，视为已构建前端。"""
    return (os.path.isfile(os.path.join(root, "index.html"))
            and not os.path.isfile(os.path.join(root, "index.php")))


def _mix_manifest(project: str, root: str) -> str:
    for base in _asset_roots(project, root):
        path = os.path.join(base, "mix-manifest.json")
        if os.path.isfile(path):
            return path
    return ""


def _hot_port(hot_url: str) -> int | None:
    text = (hot_url or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "http://" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}:
        return None
    if parts.port:
        return int(parts.port)
    return 5173


def _port_open(port: int) -> bool:
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(0.2)
        try:
            sock.connect((host, int(port)))
            return True
        except OSError:
            continue
        finally:
            sock.close()
    return False
