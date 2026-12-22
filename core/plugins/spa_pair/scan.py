# -*- coding: utf-8 -*-
"""SPA 与 API 配对：静态前端站点是否把 /api 反代到同名 Laravel 后端。

只读 vhost 文本与相邻项目标志文件，不改配置。
"""
from __future__ import annotations

import os
import re

from core.plugins.vhost_sites import read_text, site_rows

_RE_API = re.compile(r"location\s+(?:\^~\s+)?/api/?\b", re.I)
_RE_PROXY = re.compile(r"proxy_pass\s+\S+", re.I)
ISSUE_MESSAGES = {
    "no_backend": "未找到同项目或相邻的 Laravel 后端",
    "no_api_proxy": "后端存在，但 vhost 没有把 /api 反代出去",
}


def report(config=None, entries=None, only: str = "") -> dict:
    sites = site_rows(config, entries=entries)
    needle = (only or "").strip().lower()
    rows = []
    for site in sites:
        if needle and needle not in site["domain"]:
            continue
        row = inspect_site(site, sites)
        if row["applicable"]:
            rows.append(row)
    return {
        "ok": True,
        "total": len(rows),
        "paired": sum(1 for row in rows if row["level"] == "ok"),
        "issues": sum(1 for row in rows if row["level"] != "ok"),
        "sites": rows,
    }


def inspect_site(site: dict, sites: list[dict]) -> dict:
    root = site["root"]
    spa = _is_spa(site)
    conf = read_text(site.get("file") or "", 200000)
    has_api_location = bool(_RE_API.search(conf))
    has_proxy = bool(has_api_location and _RE_PROXY.search(conf))
    backend = _backend_for(site, sites) if spa else ""
    applicable = bool(spa and (backend or has_api_location))
    issues = []
    if spa and not backend:
        issues.append("no_backend")
    if spa and backend and not has_proxy:
        issues.append("no_api_proxy")
    level = "ok" if applicable and not issues else ("skip" if not applicable else "warn")
    return {
        "domain": site["domain"],
        "root": root,
        "project": site["project"],
        "applicable": applicable,
        "spa": spa,
        "backend": backend,
        "api_location": has_api_location,
        "api_proxy": has_proxy,
        "issues": issues,
        "level": level,
    }


def _is_spa(site: dict) -> bool:
    root = site["root"]
    if site.get("php_version"):
        return False
    if os.path.isfile(os.path.join(root, "index.php")):
        return False
    return os.path.isfile(os.path.join(root, "index.html"))


def _backend_for(site: dict, sites: list[dict]) -> str:
    project = os.path.abspath(site["project"] or "")
    neighborhood = _neighborhood(project)
    candidates = []
    for other in sites:
        if other["domain"] == site["domain"]:
            continue
        if not other.get("php_version") and not os.path.isfile(
                os.path.join(other["project"], "artisan")):
            continue
        other_project = os.path.abspath(other["project"] or "")
        if not other_project:
            continue
        if os.path.normcase(other_project) == os.path.normcase(project):
            candidates.append(other["domain"])
            continue
        other_anchor = _anchor(other_project)
        if _related(project, other_project) or _related(neighborhood, other_anchor):
            candidates.append(other["domain"])
            continue
        if _domain_pair(site["domain"], other["domain"]):
            candidates.append(other["domain"])
    return candidates[0] if candidates else ""


def _domain_pair(spa_domain: str, backend_domain: str) -> bool:
    spa = (spa_domain or "").lower()
    backend = (backend_domain or "").lower()
    if spa.startswith("www.") and spa[4:] == backend:
        return True
    if backend.startswith("api.") and backend[4:] == spa:
        return True
    return False


def _anchor(project: str) -> str:
    """产物目录收到项目目录，便于和相邻 Laravel 对上。"""
    path = os.path.abspath(project or "")
    if os.path.basename(path).lower() in {"public", "site-dist", "dist", "build", "html"}:
        return os.path.dirname(path) or path
    return path


def _neighborhood(project: str) -> str:
    return _anchor(project)


def _related(left: str, right: str) -> bool:
    a = os.path.normcase(os.path.abspath(left or ""))
    b = os.path.normcase(os.path.abspath(right or ""))
    if not a or not b:
        return False
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)
