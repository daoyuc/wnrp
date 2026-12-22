# -*- coding: utf-8 -*-
"""PWA 就绪检查：manifest / Service Worker / 安全上下文 / 缓存头。

探测地址只由 vhost 域名拼出，路径只来自该站点文档根里实际存在的文件。
只发 GET、不跟随重定向、不走系统代理、不改 nginx。
"""
from __future__ import annotations

import http.client
import json
import os
import ssl

from core.plugins.vhost_sites import read_text, site_rows

_MANIFESTS = ("manifest.webmanifest", "manifest.json")
_WORKERS = ("sw.js", "sw-mobile.js", "service-worker.js", "serviceworker.js")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ISSUE_MESSAGES = {
    "not_pwa": "未发现 manifest 或 Service Worker",
    "no_manifest": "缺少 Web App Manifest",
    "no_worker": "缺少 Service Worker",
    "insecure_context": "当前不是安全上下文（需要 HTTPS 或 localhost）",
    "manifest_unreachable": "manifest 探测失败",
    "manifest_http": "manifest 返回错误状态",
    "worker_http": "Service Worker 无法读取",
    "worker_cached": "Service Worker 被长缓存，更新可能不生效",
    "no_start_url": "manifest 没有 start_url",
}


def report(config=None, entries=None, only: str = "", scheme: str = "http",
           timeout: float = 2.0) -> dict:
    scheme = "https" if str(scheme).lower() == "https" else "http"
    needle = (only or "").strip().lower()
    rows = []
    for site in site_rows(config, entries=entries):
        if needle and needle not in site["domain"]:
            continue
        row = inspect_site(site, scheme=scheme, timeout=timeout)
        if row["applicable"]:
            rows.append(row)
    return {
        "ok": True,
        "scheme": scheme,
        "total": len(rows),
        "ready": sum(1 for row in rows if row["level"] == "ok"),
        "issues": sum(1 for row in rows if row["level"] != "ok"),
        "sites": rows,
    }


def inspect_site(site: dict, scheme: str = "http", timeout: float = 2.0) -> dict:
    root = site["root"]
    manifest_name = _first_file(root, _MANIFESTS)
    workers = [name for name in _WORKERS if os.path.isfile(os.path.join(root, name))]
    applicable = bool(manifest_name or workers)
    manifest = _read_manifest(os.path.join(root, manifest_name)) if manifest_name else {}
    secure = scheme == "https" or site["domain"] in _LOCAL_HOSTS
    manifest_http = _get(site["domain"], "/" + manifest_name, scheme, timeout) if manifest_name else {}
    worker_http = [_get(site["domain"], "/" + name, scheme, timeout) for name in workers]
    issues = []
    if not applicable:
        issues.append("not_pwa")
    if applicable and not manifest_name:
        issues.append("no_manifest")
    if applicable and not workers:
        issues.append("no_worker")
    if applicable and not secure:
        issues.append("insecure_context")
    if manifest_name and manifest_http.get("error"):
        issues.append("manifest_unreachable")
    elif manifest_name and (manifest_http.get("status") or 0) >= 400:
        issues.append("manifest_http")
    for item in worker_http:
        if item.get("error") or (item.get("status") or 0) >= 400:
            issues.append("worker_http")
            break
        if _long_cache(item.get("cache_control") or ""):
            issues.append("worker_cached")
            break
    if manifest and not manifest.get("start_url"):
        issues.append("no_start_url")
    level = "ok" if applicable and not issues else ("skip" if not applicable else "warn")
    return {
        "domain": site["domain"],
        "root": root,
        "applicable": applicable,
        "level": level,
        "secure_context": secure,
        "manifest": manifest_name or "",
        "start_url": manifest.get("start_url") or "",
        "scope": manifest.get("scope") or "",
        "workers": workers,
        "issues": issues,
        "manifest_status": manifest_http.get("status"),
        "worker_cache": (worker_http[0].get("cache_control") if worker_http else ""),
    }


def _first_file(root: str, names: tuple[str, ...]) -> str:
    for name in names:
        if os.path.isfile(os.path.join(root, name)):
            return name
    return ""


def _read_manifest(path: str) -> dict:
    text = read_text(path, 65536)
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _long_cache(value: str) -> bool:
    text = (value or "").lower()
    if "no-cache" in text or "no-store" in text or "max-age=0" in text:
        return False
    return "immutable" in text or "max-age=" in text


def _get(domain: str, path: str, scheme: str, timeout: float) -> dict:
    """GET 单个已发现路径：域名来自 vhost，路径来自白名单文件名。不跟随重定向。"""
    if not path.startswith("/") or ".." in path or path.count("/") != 1:
        return {"status": None, "cache_control": "", "error": "bad_path"}
    conn = None
    try:
        conn = _connect(scheme, domain, timeout)
        conn.request("GET", path, headers={
            "User-Agent": "phpvm-pwa-ready/1.0",
            "Accept": "*/*",
            "Connection": "close",
        })
        resp = conn.getresponse()
        resp.read(65536)
        return {
            "status": int(resp.status),
            "cache_control": resp.getheader("Cache-Control") or "",
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001 - 探测失败只记错误码
        if scheme == "https":
            return _get_insecure(domain, path, timeout, exc)
        return {"status": None, "cache_control": "", "error": type(exc).__name__}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def _connect(scheme: str, domain: str, timeout: float, verify: bool = True):
    if scheme == "https":
        ctx = ssl.create_default_context() if verify else ssl._create_unverified_context()
        return http.client.HTTPSConnection(domain, 443, timeout=timeout, context=ctx)
    return http.client.HTTPConnection(domain, 80, timeout=timeout)


def _get_insecure(domain: str, path: str, timeout: float, first: Exception) -> dict:
    if not isinstance(first, ssl.SSLCertVerificationError):
        return {"status": None, "cache_control": "", "error": type(first).__name__}
    conn = None
    try:
        conn = _connect("https", domain, timeout, verify=False)
        conn.request("GET", path, headers={
            "User-Agent": "phpvm-pwa-ready/1.0",
            "Accept": "*/*",
            "Connection": "close",
        })
        resp = conn.getresponse()
        resp.read(65536)
        return {
            "status": int(resp.status),
            "cache_control": resp.getheader("Cache-Control") or "",
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": None, "cache_control": "", "error": type(exc).__name__}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
