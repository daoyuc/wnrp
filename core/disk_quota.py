# -*- coding: utf-8 -*-
"""磁盘配额 P2a：只读探测与诊断（ADR 32）。

**本阶段不写任何东西**：不 chattr、不 setquota、不改 /etc/projid、不碰 fstab。
只回答两个问题：

1. 这个站点的 docroot 所在文件系统支不支持 project quota？
2. 支持的话，当前用量报表是什么？

探测通过极窄 helper 的 ``disk-probe`` / ``disk-show`` 完成（同样 ``sudo -n``，
docroot 白名单校验在 helper 内做，见 tools/phpvm_quota_helper.py）。
真正的 `disk-set`（写配额）留到 P2b，等环境确认支持后再做。
"""
from . import process_utils as pu
from .i18n import t
from . import quota_hard

BACKEND_KEY = "disk_quota_backend"   # "off" | "project"
ROOT_KEY = "disk_quota_root"         # docroot 白名单根
DEFAULT_ROOT = "/www"


def backend(config=None) -> str:
    if config is None:
        return "off"
    try:
        value = str(config.get_setting(BACKEND_KEY, "off") or "off").lower()
    except (AttributeError, TypeError):
        return "off"
    return "project" if value == "project" else "off"


def quota_root(config=None) -> str:
    if config is None:
        return DEFAULT_ROOT
    try:
        value = str(config.get_setting(ROOT_KEY, "") or "").strip()
    except (AttributeError, TypeError):
        value = ""
    return value or DEFAULT_ROOT


def available(config=None) -> tuple[bool, str]:
    """探测前提：Linux + helper 可执行（与 cgroup 硬限制共用同一 helper）。"""
    import sys
    if not sys.platform.startswith("linux"):
        return False, t("磁盘配额仅 Linux 支持")
    ok, reason = quota_hard.available(config)
    if not ok:
        return False, reason
    return True, ""


def _invoke(config, action: str, docroot: str) -> tuple[bool, dict]:
    ok, reason = available(config)
    if not ok:
        return False, {"ok": False, "error": reason}
    cmd = ["sudo", "-n", quota_hard.helper_path(config), action,
           docroot, quota_root(config)]
    code, out, err_text = pu.run_cmd(cmd, timeout=20)
    text = (out or "").strip()
    import json
    try:
        data = json.loads(text) if text else {}
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if code != 0 or not data.get("ok"):
        data["ok"] = False
        data["error"] = data.get("error") or err_text.strip() or out.strip() \
            or t("helper 调用失败（sudo 需要 root 或 sudoers 授权）")
    return bool(data.get("ok")), data


def probe(config, docroot: str) -> tuple[bool, dict]:
    """只读探测 docroot 的文件系统是否支持 project quota。"""
    if not docroot:
        return False, {"ok": False, "error": t("未提供 docroot")}
    if backend(config) != "project":
        return False, {"ok": False, "error": t("磁盘配额后端未启用（settings.disk_quota_backend）")}
    return _invoke(config, "disk-probe", docroot)


def status(config, docroot: str) -> tuple[bool, dict]:
    """只读查看 project quota 用量报表（不支持时 helper 会报错）。"""
    if backend(config) != "project":
        return False, {"ok": False, "error": t("磁盘配额后端未启用")}
    return _invoke(config, "disk-show", docroot)


def report(config=None, docroot: str = "") -> dict:
    """CLI 诊断用：后端 / 前提 / docroot 探测结果。"""
    ok, reason = available(config)
    data = {
        "backend": backend(config),
        "quota_root": quota_root(config),
        "available": ok,
        "reason": reason,
        "probe": None,
    }
    if docroot and ok and data["backend"] == "project":
        _p, data["probe"] = probe(config, docroot)
    return data
