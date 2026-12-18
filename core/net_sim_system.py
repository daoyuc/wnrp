# -*- coding: utf-8 -*-
"""弱网模拟的系统模式：整机出口整形，限时并在恢复时只撤销本功能写入的规则。

- macOS：``dnctl`` pipe + pf 独立锚点 ``phpvm_netsim``。应用前保存当前规则，
  恢复时重新载入保存的规则、删除本功能的 pipe，并在 pf 原本关闭时再关闭。
- Linux：对默认路由网卡加 ``tc qdisc ... netem``。应用前保存 root qdisc 类型，
  恢复时删除后按保存的类型还原。无权限时不提权。
- Windows：不支持，提示改用站点模式。

命令只由已校验的数字参数拼出，不接受外部字符串。
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time

from . import app_paths
from .i18n import t

ANCHOR = "phpvm_netsim"
PIPE_ID = 47
_IFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
_QDISC_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _run(argv: list[str], timeout: float = 15) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            argv, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    text = (proc.stdout or b"") + (proc.stderr or b"")
    return proc.returncode, text.decode("utf-8", "replace")


def _snapshot_path(name: str) -> str:
    return os.path.join(app_paths.data_dir(), name)


def plan_commands(profile: dict, *, platform: str | None = None) -> dict:
    """生成将执行的命令（不执行）。"""
    plat = platform or sys.platform
    bw = int(profile["bandwidth_kbps"])
    delay = int(profile["latency_ms"])
    loss = int(profile["loss_percent"])
    if plat.startswith("win"):
        return {"ok": False, "error": t("当前平台不支持系统级弱网模拟，请使用站点模式"),
                "commands": []}
    if plat == "darwin":
        commands = [
            f"dnctl pipe {PIPE_ID} config bw {bw}Kbit/s delay {delay} plr {loss / 100:.2f}",
            f"pfctl -a {ANCHOR} -f <Gearbox rules>",
        ]
        return {"ok": True, "commands": commands, "platform": "darwin"}
    if plat.startswith("linux"):
        commands = [
            "tc qdisc replace dev <iface> root netem "
            f"delay {delay}ms {int(profile.get('jitter_ms') or 0)}ms "
            f"loss {loss}% rate {bw}kbit",
        ]
        return {"ok": True, "commands": commands, "platform": "linux"}
    return {"ok": False, "error": t("当前平台不支持系统级弱网模拟，请使用站点模式"),
            "commands": []}


def _darwin_rules() -> str:
    return f"dummynet out all pipe {PIPE_ID}\n"


def _elevate(script: str) -> tuple[int, str]:
    """macOS 管理员授权。script 只能由本模块生成。"""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return _run(["/bin/sh", "-c", script], timeout=120)
    escaped = script.replace("\\", "\\\\").replace('"', '\\"')
    return _run(
        ["osascript", "-e",
         f'do shell script "{escaped}" with administrator privileges'],
        timeout=180)


def _pf_enabled(info: str) -> bool:
    return "Status: Enabled" in info


def apply_darwin(profile: dict) -> dict:
    code, info = _run(["pfctl", "-s", "info"])
    was_enabled = _pf_enabled(info) if code == 0 else False
    _code, rules = _run(["pfctl", "-sr"])
    saved = _snapshot_path("net_sim_pf_rules.txt")
    try:
        with open(saved, "w", encoding="utf-8") as fh:
            fh.write(rules if _code == 0 else "")
    except OSError as exc:
        return {"ok": False, "error": t("无法保存当前防火墙规则：{err}", err=exc)}

    rules_file = _snapshot_path("net_sim_anchor.conf")
    try:
        with open(rules_file, "w", encoding="utf-8") as fh:
            fh.write(_darwin_rules())
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    bw = int(profile["bandwidth_kbps"])
    delay = int(profile["latency_ms"])
    loss = int(profile["loss_percent"]) / 100.0
    # 保留已保存的规则，并挂上本功能的锚点，避免锚点规则不被主规则集引用。
    combined = _snapshot_path("net_sim_pf_combined.conf")
    try:
        with open(combined, "w", encoding="utf-8") as fh:
            if rules.strip():
                fh.write(rules)
                if not rules.endswith("\n"):
                    fh.write("\n")
            fh.write(f'dummynet-anchor "{ANCHOR}"\n')
            fh.write(f'anchor "{ANCHOR}"\n')
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    duration = int(profile.get("duration") or 600)
    later = [
        f"sleep {duration}",
        f"pfctl -a {ANCHOR} -F all || true",
        f"dnctl pipe {PIPE_ID} delete || true",
        f"pfctl -f {shlex.quote(saved)} || pfctl -f /etc/pf.conf || true",
    ]
    if not was_enabled:
        later.append("pfctl -d || true")
    script = " && ".join([
        f"dnctl pipe {PIPE_ID} config bw {bw}Kbit/s delay {int(delay)} plr {loss:.2f}",
        "pfctl -e || true",
        f"pfctl -f {shlex.quote(combined)}",
        f"pfctl -a {ANCHOR} -f {shlex.quote(rules_file)}",
        # 到期后由已提权的后台 shell 恢复，避免再次弹出授权框
        "( " + " ; ".join(later) + " ) >/dev/null 2>&1 &",
    ])
    rc, out = _elevate(script)
    if rc != 0:
        return {"ok": False, "error": t("系统弱网模拟启用失败：{err}", err=out.strip() or rc)}
    return {
        "ok": True,
        "pf_was_enabled": was_enabled,
        "saved_rules": saved,
        "anchor": ANCHOR,
        "pipe": PIPE_ID,
    }


def restore_darwin(meta: dict | None = None) -> dict:
    meta = meta or {}
    saved = str(meta.get("saved_rules") or _snapshot_path("net_sim_pf_rules.txt"))
    parts = [
        f"pfctl -a {ANCHOR} -F all || true",
        f"dnctl pipe {PIPE_ID} delete || true",
    ]
    if os.path.isfile(saved) and os.path.getsize(saved) > 0:
        parts.append(f"pfctl -f {shlex.quote(saved)} || pfctl -f /etc/pf.conf || true")
    else:
        parts.append("pfctl -f /etc/pf.conf || true")
    if meta.get("pf_was_enabled") is False:
        parts.append("pfctl -d || true")
    rc, out = _elevate(" ; ".join(parts))
    for name in ("net_sim_pf_rules.txt", "net_sim_anchor.conf", "net_sim_pf_combined.conf"):
        try:
            os.remove(_snapshot_path(name))
        except OSError:
            pass
    if rc != 0:
        return {"ok": False, "error": t("恢复系统网络失败：{err}", err=out.strip() or rc)}
    return {"ok": True}


def default_iface() -> tuple[str, str]:
    code, out = _run(["ip", "route", "show", "default"])
    if code != 0:
        return "", t("无法读取默认路由")
    match = re.search(r"\bdev\s+(\S+)", out)
    if not match or not _IFACE_RE.match(match.group(1)):
        return "", t("无法确定默认路由网卡")
    return match.group(1), ""


def saved_qdisc_kind(show_text: str) -> str:
    match = re.search(r"qdisc\s+(\S+)", show_text or "")
    kind = match.group(1) if match else ""
    if kind and _QDISC_RE.match(kind):
        return kind
    return ""


def apply_linux(profile: dict) -> dict:
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return {"ok": False, "error": t("系统级弱网模拟需要 root 权限，请使用 sudo 运行")}
    iface, err = default_iface()
    if err:
        return {"ok": False, "error": err}
    _code, shown = _run(["tc", "qdisc", "show", "dev", iface])
    kind = saved_qdisc_kind(shown)
    delay = int(profile["latency_ms"])
    jitter = int(profile.get("jitter_ms") or 0)
    loss = int(profile["loss_percent"])
    bw = int(profile["bandwidth_kbps"])
    rc, out = _run([
        "tc", "qdisc", "replace", "dev", iface, "root", "netem",
        "delay", f"{delay}ms", f"{jitter}ms",
        "loss", f"{loss}%", "rate", f"{bw}kbit",
    ])
    if rc != 0:
        return {"ok": False, "error": t("系统弱网模拟启用失败：{err}", err=out.strip() or rc)}
    return {"ok": True, "iface": iface, "previous_qdisc": kind}


def restore_linux(meta: dict | None = None) -> dict:
    meta = meta or {}
    iface = str(meta.get("iface") or "")
    if not iface:
        iface, err = default_iface()
        if err:
            return {"ok": True, "message": err}
    if not _IFACE_RE.match(iface):
        return {"ok": False, "error": t("网卡名不合法")}
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return {"ok": False, "error": t("恢复系统网络需要 root 权限，请使用 sudo 运行")}
    _run(["tc", "qdisc", "del", "dev", iface, "root"])
    kind = str(meta.get("previous_qdisc") or "")
    if kind and kind not in ("netem", "noqueue") and _QDISC_RE.match(kind):
        _run(["tc", "qdisc", "add", "dev", iface, "root", kind])
    return {"ok": True, "iface": iface}


def start(profile: dict, *, dry_run: bool = False, confirm: bool = False) -> dict:
    preview = plan_commands(profile)
    if not preview.get("ok"):
        return preview
    if not confirm and not dry_run:
        return {"ok": False, "error": t("系统级弱网模拟会影响整机网络，需要确认"),
                "needs_confirm": True, "commands": preview.get("commands") or []}
    if dry_run:
        return {"ok": True, "dry_run": True, "mode": "system",
                "profile": profile, "commands": preview.get("commands") or []}

    plat = sys.platform
    if plat == "darwin":
        applied = apply_darwin(profile)
    elif plat.startswith("linux"):
        applied = apply_linux(profile)
    else:
        return {"ok": False, "error": t("当前平台不支持系统级弱网模拟，请使用站点模式")}
    if not applied.get("ok"):
        return applied

    return {
        "ok": True,
        "mode": "system",
        "profile": profile,
        "applied": applied,
        "commands": preview.get("commands") or [],
    }


def restore(state: dict | None = None) -> dict:
    state = state or {}
    meta = state.get("system") or {}
    plat = sys.platform
    if state and state.get("mode") not in ("", "system", None):
        # 站点模式的 restore 仍尝试清理系统规则，避免上次异常残留。
        pass
    if plat == "darwin":
        if not state and not os.path.exists(_snapshot_path("net_sim_pf_rules.txt")):
            # 没有本功能留下的痕迹时，仍尝试删除自有锚点与 pipe。
            return restore_darwin(meta)
        return restore_darwin(meta)
    if plat.startswith("linux"):
        if not meta and not state:
            return {"ok": True}
        return restore_linux(meta)
    return {"ok": True}
