# -*- coding: utf-8 -*-
"""Laravel 队列 / 调度进程：只读进程快照，按工作目录挂到项目。

不启动、不停止任何进程，不读 ``.env``。
"""
from __future__ import annotations

import os
import sys

from core.plugins.vhost_sites import site_rows

_KINDS = (
    ("queue", ("queue:work", "queue:listen", "horizon")),
    ("schedule", ("schedule:work", "schedule:run")),
)


def report(config=None, entries=None, snapshot=None, cwd_of=None) -> dict:
    projects = _projects(config, entries)
    procs = _processes(snapshot=snapshot, cwd_of=cwd_of)
    rows = []
    matched = set()
    for proj in projects:
        hits = [p for p in procs if _belongs(p, proj["project"])]
        for hit in hits:
            matched.add(hit["pid"])
        rows.append({
            "domain": proj["domain"],
            "project": proj["project"],
            "queue": sum(1 for p in hits if p["kind"] == "queue"),
            "schedule": sum(1 for p in hits if p["kind"] == "schedule"),
            "workers": hits,
            "level": "ok" if hits else "skip",
        })
    orphans = [p for p in procs if p["pid"] not in matched]
    return {
        "ok": True,
        "total": len(rows),
        "running": sum(1 for row in rows if row["workers"]),
        "processes": len(procs),
        "sites": rows,
        "unmatched": orphans,
    }


def _projects(config, entries) -> list[dict]:
    seen = set()
    out = []
    for site in site_rows(config, entries=entries):
        project = site["project"]
        if not os.path.isfile(os.path.join(project, "artisan")):
            continue
        key = os.path.normcase(project)
        if key in seen:
            continue
        seen.add(key)
        out.append(site)
    return out


def _processes(snapshot=None, cwd_of=None) -> list[dict]:
    if snapshot is None:
        snapshot = _cmd_snapshot()
    cwd_of = cwd_of or process_cwd
    rows = []
    for pid, cmd in (snapshot or {}).items():
        kind = classify(cmd or "")
        if not kind:
            continue
        rows.append({
            "pid": int(pid),
            "kind": kind,
            "command": cmd,
            "cwd": cwd_of(int(pid)) or "",
        })
    rows.sort(key=lambda item: item["pid"])
    return rows


def classify(command: str) -> str:
    text = (command or "").lower()
    if "artisan" not in text and "horizon" not in text:
        return ""
    for kind, needles in _KINDS:
        if any(needle in text for needle in needles):
            return kind
    return ""


def _belongs(proc: dict, project: str) -> bool:
    root = os.path.abspath(project or "")
    if not root:
        return False
    cwd = os.path.abspath(proc.get("cwd") or "") if proc.get("cwd") else ""
    if cwd:
        try:
            if os.path.commonpath([cwd, root]) == root:
                return True
        except ValueError:
            pass
    command = proc.get("command") or ""
    return os.path.normcase(root) in os.path.normcase(command)


def _cmd_snapshot() -> dict:
    from core import process_utils as pu

    snap = pu.get_process_cmd_snapshot(force=True)
    if snap is not None:
        return snap
    return _windows_cmd_snapshot()


def _windows_cmd_snapshot() -> dict:
    """Windows 没有 posix 命令行快照，用一次 CIM 查询补齐。"""
    from core import process_utils as pu

    code, out, _ = pu.run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Get-CimInstance Win32_Process | ForEach-Object { "
         "'{0}`t{1}' -f $_.ProcessId, (($_.CommandLine + '') -replace \"`t\", ' ') }"],
        timeout=15)
    if code != 0:
        return {}
    rows = {}
    for line in (out or "").splitlines():
        pid_text, _, cmd = line.partition("\t")
        try:
            pid = int(pid_text.strip())
        except ValueError:
            continue
        if cmd.strip():
            rows[pid] = cmd.strip()
    return rows


def process_cwd(pid: int) -> str:
    if sys.platform.startswith("linux"):
        try:
            return os.path.realpath(f"/proc/{int(pid)}/cwd")
        except OSError:
            return ""
    if os.name == "nt":
        return ""
    try:
        from core import process_utils as pu

        code, out, _ = pu.run_cmd(
            ["lsof", "-a", "-p", str(int(pid)), "-d", "cwd", "-Fn"], timeout=4)
    except Exception:  # noqa: BLE001
        return ""
    if code != 0:
        return ""
    for line in (out or "").splitlines():
        if line.startswith("n"):
            return line[1:]
    return ""
