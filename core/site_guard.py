# -*- coding: utf-8 -*-
"""网站入侵检测与防范。

扫描只读：站点根目录只来自 vhost 的 ``root``。隔离、恢复、删除和封禁
都由调用方显式确认。不执行被扫描文件的内容，也不在启动时自动扫描或封禁。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shutil
import time
import uuid
from urllib.parse import unquote

from . import app_paths, file_backup
from .i18n import t

SKIP_DIRS = frozenset({".git", "node_modules", "vendor"})
SCRIPT_EXTS = (".php", ".phtml", ".php5", ".php7", ".phar", ".inc", ".phps")
MAX_READ = 256 * 1024
MAX_FILES = 20000
MAX_SECONDS = 20.0
SNIPPET = 160

_RULES = (
    ("eval-request", "high",
     re.compile(r"\b(eval|assert)\s*\(\s*\$_(GET|POST|REQUEST|COOKIE)", re.I)),
    ("decode-exec", "high",
     re.compile(r"\b(base64_decode|gzinflate|gzuncompress|str_rot13)\s*\(", re.I)),
    ("preg-e", "high",
     re.compile(r"preg_replace\s*\(\s*(['\"]).*?/e['\"]", re.I)),
    ("shell-request", "high",
     re.compile(
         r"\b(system|exec|shell_exec|passthru|popen|proc_open)\s*\(\s*\$_(GET|POST|REQUEST|COOKIE)",
         re.I)),
    ("webshell-name", "medium",
     re.compile(r"\b(FilesMan|c99shell|b374k|WSO\s|weevely)\b", re.I)),
)


def guard_dir() -> str:
    path = os.path.join(app_paths.data_dir(), "site_guard")
    os.makedirs(path, exist_ok=True)
    return path


def quarantine_dir() -> str:
    path = os.path.join(guard_dir(), "quarantine")
    os.makedirs(path, exist_ok=True)
    return path


def _index_path() -> str:
    return os.path.join(quarantine_dir(), "index.json")


def _hits_path() -> str:
    return os.path.join(guard_dir(), "last_hits.json")


def _blocks_path() -> str:
    return os.path.join(guard_dir(), "blocks.json")


def deny_path() -> str:
    return os.path.join(guard_dir(), "phpvm_guard_deny.conf")


def _load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return default
    return data


def _save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _inside(path: str, root: str) -> bool:
    try:
        real = os.path.realpath(path)
        base = os.path.realpath(root)
    except OSError:
        return False
    return real == base or real.startswith(base + os.sep)


def _is_script(name: str) -> bool:
    low = name.lower()
    if low.endswith(SCRIPT_EXTS):
        return True
    return ".php." in low or ".phtml." in low


def file_digest(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def site_roots(config=None, site: str = "", entries=None) -> list[dict]:
    """当前站点的扫描根。``site`` 按域名或配置文件名过滤。"""
    if entries is None:
        from .vhost_manager import VhostManager
        from .nginx_manager import NginxManager
        entries = VhostManager(config).scan()
    else:
        NginxManager = None  # noqa: N806
    prefix = ""
    try:
        from .nginx_manager import NginxManager as _NM
        prefix = _NM(config).prefix if config is not None else _NM().prefix
    except Exception:  # noqa: BLE001
        prefix = ""
    wanted = (site or "").strip().lower()
    out = []
    seen = set()
    for entry in entries or []:
        if getattr(entry, "disabled", False):
            continue
        names = str(getattr(entry, "server_name", "") or "")
        conf = str(getattr(entry, "file", "") or "")
        if wanted and wanted not in names.lower() and wanted not in os.path.basename(conf).lower():
            continue
        root = str(getattr(entry, "root", "") or "").strip().strip('"')
        if not root:
            continue
        if not os.path.isabs(root) and prefix:
            root = os.path.join(prefix, root)
        root = os.path.abspath(root)
        key = (root, conf)
        if key in seen or not os.path.isdir(root):
            continue
        seen.add(key)
        out.append({
            "site": names.split()[0] if names.split() else os.path.basename(conf),
            "root": root,
            "file": conf,
            "server_name": names,
        })
    return out


def _snippet(text: str, match: re.Match) -> str:
    start = max(0, match.start() - 20)
    piece = text[start:start + SNIPPET]
    return "".join(ch if ch.isprintable() else " " for ch in piece)


def scan(config=None, site: str = "", roots: list[dict] | None = None) -> dict:
    """扫描站点脚本文件。只读，不执行文件内容。"""
    targets = roots if roots is not None else site_roots(config, site)
    findings = []
    scanned = 0
    truncated = False
    started = time.monotonic()
    for item in targets:
        root = item["root"]
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            if not _inside(dirpath, root):
                dirnames[:] = []
                continue
            for name in filenames:
                if scanned >= MAX_FILES or (time.monotonic() - started) > MAX_SECONDS:
                    truncated = True
                    break
                if not _is_script(name):
                    continue
                path = os.path.join(dirpath, name)
                if not _inside(path, root) or not os.path.isfile(path):
                    continue
                scanned += 1
                try:
                    with open(path, "rb") as fh:
                        raw = fh.read(MAX_READ)
                    digest = file_digest(path)
                except OSError:
                    continue
                text = raw.decode("utf-8", "replace")
                for rule, level, pattern in _RULES:
                    match = pattern.search(text)
                    if not match:
                        continue
                    # decode-exec 单独出现也可能是正常代码；与执行函数同时出现才记为高风险
                    if rule == "decode-exec" and not re.search(
                            r"\b(eval|assert|system|exec|passthru)\s*\(", text, re.I):
                        continue
                    findings.append({
                        "site": item.get("site") or "",
                        "path": path,
                        "rel": os.path.relpath(path, root),
                        "root": root,
                        "rule": rule,
                        "level": level,
                        "sha256": digest,
                        "snippet": _snippet(text, match),
                    })
                    break
            if truncated:
                break
        if truncated:
            break
    return {
        "ok": True,
        "scanned": scanned,
        "truncated": truncated,
        "findings": findings,
        "sites": [item.get("site") or item["root"] for item in targets],
    }


def _root_for(path: str, roots: list[dict]) -> str:
    real = os.path.realpath(path)
    for item in roots:
        if _inside(real, item["root"]):
            return item["root"]
    return ""


def quarantine(path: str, sha256: str, *, confirm: bool = False,
               dry_run: bool = False, config=None,
               roots: list[dict] | None = None) -> dict:
    if not confirm and not dry_run:
        return {"ok": False, "error": t("隔离文件需要确认"), "needs_confirm": True}
    path = os.path.abspath(path or "")
    targets = roots if roots is not None else site_roots(config)
    root = _root_for(path, targets)
    if not root or not os.path.isfile(path) or not _inside(path, root):
        return {"ok": False, "error": t("文件不在站点目录内：{path}", path=path)}
    try:
        digest = file_digest(path)
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    if not sha256 or digest != sha256:
        return {"ok": False, "error": t("文件内容已变化，请重新扫描")}
    item_id = uuid.uuid4().hex[:12]
    dest = os.path.join(quarantine_dir(), item_id + ".bin")
    record = {
        "id": item_id,
        "original": path,
        "stored": dest,
        "sha256": digest,
        "time": int(time.time()),
        "root": root,
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "item": record}
    shutil.move(path, dest)
    index = _load_json(_index_path(), [])
    if not isinstance(index, list):
        index = []
    index.append(record)
    _save_json(_index_path(), index)
    return {"ok": True, "item": record}


def list_quarantine() -> list[dict]:
    index = _load_json(_index_path(), [])
    return index if isinstance(index, list) else []


def restore(item_id: str, *, confirm: bool = False, dry_run: bool = False) -> dict:
    if not confirm and not dry_run:
        return {"ok": False, "error": t("恢复文件需要确认"), "needs_confirm": True}
    index = list_quarantine()
    found = next((row for row in index if row.get("id") == item_id), None)
    if not found:
        return {"ok": False, "error": t("未找到隔离记录：{id}", id=item_id)}
    original = found.get("original") or ""
    if os.path.exists(original):
        return {"ok": False, "error": t("原路径已有文件，拒绝覆盖：{path}", path=original)}
    if dry_run:
        return {"ok": True, "dry_run": True, "item": found}
    parent = os.path.dirname(original)
    if parent:
        os.makedirs(parent, exist_ok=True)
    shutil.move(found["stored"], original)
    _save_json(_index_path(), [row for row in index if row.get("id") != item_id])
    return {"ok": True, "item": found}


def purge(item_id: str, *, confirm: bool = False, dry_run: bool = False) -> dict:
    if not confirm and not dry_run:
        return {"ok": False, "error": t("删除隔离文件需要确认"), "needs_confirm": True}
    index = list_quarantine()
    found = next((row for row in index if row.get("id") == item_id), None)
    if not found:
        return {"ok": False, "error": t("未找到隔离记录：{id}", id=item_id)}
    if dry_run:
        return {"ok": True, "dry_run": True, "item": found}
    try:
        os.remove(found["stored"])
    except OSError:
        pass
    _save_json(_index_path(), [row for row in index if row.get("id") != item_id])
    return {"ok": True, "item": found}


_LOG_RULES = (
    ("traversal", re.compile(r"\.\./|%2e%2e|%2e%2e%2f", re.I)),
    ("sensitive", re.compile(r"/etc/passwd|\.env|wp-config\.php|/proc/self", re.I)),
    ("sqli", re.compile(r"union\s+select|sleep\s*\(|benchmark\s*\(|information_schema", re.I)),
    ("xss", re.compile(r"<script|javascript:", re.I)),
    ("scanner", re.compile(r"sqlmap|nikto|nmap|masscan|dirbuster|acunetix|nessus", re.I)),
)


def inspect_logs(filename: str = "access.log", lines: list[str] | None = None) -> dict:
    """检查访问日志尾部。``lines`` 仅供测试注入。"""
    from .plugins.access_insights import aggregate
    skipped = 0
    if lines is None:
        logs = aggregate.access_logs()
        chosen = None
        for item in logs:
            if item["name"] == filename:
                chosen = item
                break
        if chosen is None:
            return {"ok": False, "error": t("未找到该 access 日志：{name}", name=filename),
                    "available": [item["name"] for item in logs]}
        lines = aggregate.read_lines(chosen["path"], limit=aggregate.MAX_LINES)
    groups: dict[str, dict] = {}
    not_found: dict[str, int] = {}
    login_fail: dict[str, int] = {}
    for line in lines:
        match = aggregate._LINE_RE.match(line.strip())
        if not match:
            skipped += 1
            continue
        ip = match.group("ip")
        request = match.group("request") or ""
        ua = match.group("ua") or ""
        status = match.group("status") or ""
        parts = request.split()
        target = parts[1] if len(parts) >= 2 else request
        decoded = unquote(unquote(target))
        blob = decoded + " " + ua
        kinds = [name for name, pattern in _LOG_RULES if pattern.search(blob)]
        if status == "404":
            not_found[ip] = not_found.get(ip, 0) + 1
        if status in ("401", "403") and re.search(r"login|wp-login", decoded, re.I):
            login_fail[ip] = login_fail.get(ip, 0) + 1
        if not kinds:
            continue
        row = groups.setdefault(ip, {"ip": ip, "count": 0, "kinds": [], "samples": []})
        row["count"] += 1
        for kind in kinds:
            if kind not in row["kinds"]:
                row["kinds"].append(kind)
        if len(row["samples"]) < 3:
            row["samples"].append(decoded[:180])
    for ip, count in not_found.items():
        if count >= 30:
            row = groups.setdefault(ip, {"ip": ip, "count": 0, "kinds": [], "samples": []})
            row["count"] += count
            if "not-found-burst" not in row["kinds"]:
                row["kinds"].append("not-found-burst")
    for ip, count in login_fail.items():
        if count >= 15:
            row = groups.setdefault(ip, {"ip": ip, "count": 0, "kinds": [], "samples": []})
            row["count"] += count
            if "login-burst" not in row["kinds"]:
                row["kinds"].append("login-burst")
    hits = sorted(groups.values(), key=lambda row: (-row["count"], row["ip"]))
    _save_json(_hits_path(), {"ips": [row["ip"] for row in hits], "time": int(time.time())})
    return {"ok": True, "file": filename, "skipped": skipped, "hits": hits}


def list_blocks() -> list[str]:
    data = _load_json(_blocks_path(), [])
    return [str(ip) for ip in data] if isinstance(data, list) else []


def _check_ip(ip: str) -> tuple[str, str]:
    text = (ip or "").strip()
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return "", t("地址不合法：{ip}", ip=text)
    if addr.is_loopback or addr.is_unspecified:
        return "", t("不能封禁回环地址或未指定地址：{ip}", ip=text)
    return str(addr), ""


def _deny_text(ips: list[str]) -> str:
    lines = ["# phpvm-guard"]
    for ip in ips:
        lines.append(f"deny {ip};")
    return "\n".join(lines) + "\n"


def _insert_includes(content: str, include_line: str) -> str:
    if "phpvm-guard" in content:
        return content
    out = []
    i = 0
    n = len(content)
    while i < n:
        if content.startswith("server", i) and (i == 0 or not content[i - 1].isalnum()):
            brace = content.find("{", i)
            if brace < 0:
                out.append(content[i:])
                break
            depth = 0
            j = brace
            while j < n:
                if content[j] == "{":
                    depth += 1
                elif content[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            out.append(content[i:j])
            out.append("\n" + include_line)
            i = j
            continue
        out.append(content[i])
        i += 1
    return "".join(out)


def _vhost_files(config=None, files: list[str] | None = None) -> list[str]:
    if files is not None:
        return list(files)
    found = []
    seen = set()
    for item in site_roots(config):
        path = item.get("file") or ""
        if path and path not in seen and os.path.isfile(path):
            seen.add(path)
            found.append(path)
    return found


def _apply_blocks(ips: list[str], *, config=None, files: list[str] | None = None,
                  checker=None, reloader=None, reload: bool = True) -> dict:
    targets = _vhost_files(config, files)
    deny = deny_path()
    include_line = f"    include {deny.replace(chr(92), '/')}; # phpvm-guard\n"
    backups = []
    created_deny = not os.path.exists(deny)
    try:
        if os.path.exists(deny):
            backups.append((deny, file_backup.backup(deny)))
        for path in targets:
            backups.append((path, file_backup.backup(path)))
            with open(path, encoding="utf-8", errors="replace") as fh:
                content = fh.read()
            updated = _insert_includes(content, include_line)
            if updated != content:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(updated)
        with open(deny, "w", encoding="utf-8") as fh:
            fh.write(_deny_text(ips))
        if checker is None:
            from .nginx_manager import NginxManager
            from .site_service import test_output_ok
            output = NginxManager(config).test_config() if config is not None else NginxManager().test_config()
            ok = test_output_ok(output)
        else:
            output = checker()
            ok = bool(output is True or (isinstance(output, str) and "successful" in output.lower()
                                         and "failed" not in output.lower()))
            if output is False:
                ok = False
                output = "failed"
        if not ok:
            raise RuntimeError(str(output))
    except Exception as exc:  # noqa: BLE001
        for path, bak in backups:
            if bak:
                file_backup.restore(bak, path)
        if created_deny:
            try:
                os.remove(deny)
            except OSError:
                pass
        return {"ok": False, "error": t("nginx 配置校验失败，已回滚：{err}", err=exc),
                "rolled_back": True}
    for _path, bak in backups:
        if bak:
            file_backup.discard(bak)
    _save_json(_blocks_path(), ips)
    reloaded = ""
    if reload:
        try:
            if reloader is not None:
                reloaded = reloader()
            else:
                from .nginx_manager import NginxManager
                reloaded = (NginxManager(config) if config is not None else NginxManager()).reload()
        except Exception as exc:  # noqa: BLE001
            reloaded = str(exc)
    return {"ok": True, "blocks": ips, "reload": reloaded}


def block_ip(ip: str, *, confirm: bool = False, dry_run: bool = False,
             config=None, files=None, checker=None, reloader=None,
             reload: bool = True) -> dict:
    if not confirm and not dry_run:
        return {"ok": False, "error": t("封禁地址需要确认"), "needs_confirm": True}
    normalized, err = _check_ip(ip)
    if err:
        return {"ok": False, "error": err}
    hits = _load_json(_hits_path(), {})
    known = set(hits.get("ips") or []) if isinstance(hits, dict) else set()
    if normalized not in known and ip not in known:
        return {"ok": False, "error": t("只能封禁最近一次日志检测中出现的地址：{ip}", ip=normalized)}
    current = list_blocks()
    if normalized in current:
        return {"ok": True, "blocks": current, "message": t("该地址已在封禁列表中")}
    planned = current + [normalized]
    if dry_run:
        return {"ok": True, "dry_run": True, "blocks": planned}
    return _apply_blocks(planned, config=config, files=files, checker=checker,
                         reloader=reloader, reload=reload)


def unblock_ip(ip: str, *, confirm: bool = False, dry_run: bool = False,
               config=None, files=None, checker=None, reloader=None,
               reload: bool = True) -> dict:
    if not confirm and not dry_run:
        return {"ok": False, "error": t("解除封禁需要确认"), "needs_confirm": True}
    normalized, err = _check_ip(ip)
    if err:
        return {"ok": False, "error": err}
    current = list_blocks()
    if normalized not in current:
        return {"ok": False, "error": t("该地址不在封禁列表中：{ip}", ip=normalized)}
    planned = [item for item in current if item != normalized]
    if dry_run:
        return {"ok": True, "dry_run": True, "blocks": planned}
    return _apply_blocks(planned, config=config, files=files, checker=checker,
                         reloader=reloader, reload=reload)
