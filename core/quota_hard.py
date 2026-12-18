# -*- coding: utf-8 -*-
"""cgroup v2 硬限制后端（CPUQuota / MemoryMax，ADR 31）。

设计纪律：

- **Gearbox 不创建 unit**：站点对应的 systemd unit（通常是为站点单独建的
  FPM pool service 或 scope）由运维预先配好，unit 名写在
  ``settings.quota_units[站点标识]``；没配就明确拒绝，**不猜、不偷偷降级**。
- **唯一提权通道**：``sudo -n <helper> <action> …``。``-n`` 保证非交互、
  绝不弹密码；helper 只接受固定子命令与白名单 unit（见
  ``tools/phpvm_quota_helper.py``）。
- **默认不启用**：``settings.quota_backend`` 默认 ``soft``；只有显式设为
  ``hard`` 且 cgroup v2 + helper 都可用时才应用硬限制。
- **不写 cgroup 文件、不 sudo -S、不把任何凭据进命令行**。
"""
import json
import os
import sys

from . import process_utils as pu
from .i18n import t

BACKEND_KEY = "quota_backend"     # "soft" | "hard"
HELPER_KEY = "quota_helper"       # helper 可执行路径
UNITS_KEY = "quota_units"         # {站点标识: unit 名}
DEFAULT_HELPER = "/usr/local/bin/phpvm-quota-helper"

_IS_LINUX = sys.platform.startswith("linux")


def cgroup_available() -> tuple[bool, str]:
    """``(是否可用, 原因)``：Linux + cgroup v2，不检查 helper。

    磁盘 project quota 只需要 helper（跑 ``xfs_quota``），与 cgroup v2 无关，
    因此把这两个前提拆开供 ``disk_quota.available()`` 复用（ADR 51）。
    """
    if not _IS_LINUX:
        return False, t("仅 Linux 支持 cgroup 硬限制")
    if not os.path.exists("/sys/fs/cgroup/cgroup.controllers"):
        return False, t("未检测到 cgroup v2（/sys/fs/cgroup/cgroup.controllers 不存在）")
    return True, ""


def helper_available(config=None) -> tuple[bool, str]:
    """``(是否可用, 原因)``：helper 存在且可执行（不检查 cgroup）。"""
    helper = helper_path(config)
    if not os.path.exists(helper):
        return False, t("未找到配额 helper：{path}（见 tools/phpvm_quota_helper.py）",
                        path=helper)
    if not os.access(helper, os.X_OK):
        return False, t("配额 helper 不可执行：{path}", path=helper)
    return True, ""


def available(config=None) -> tuple[bool, str]:
    """返回 ``(是否可用, 原因)``：Linux + cgroup v2 + helper 可执行。"""
    ok, reason = cgroup_available()
    if not ok:
        return False, reason
    return helper_available(config)


def helper_path(config=None) -> str:
    if config is not None:
        try:
            custom = str(config.get_setting(HELPER_KEY, "") or "").strip()
        except (AttributeError, TypeError):
            custom = ""
        if custom:
            return custom
    return DEFAULT_HELPER


def backend(config=None) -> str:
    """生效后端：``soft``（默认）/ ``hard``。"""
    if config is None:
        return "soft"
    try:
        value = str(config.get_setting(BACKEND_KEY, "soft") or "soft").lower()
    except (AttributeError, TypeError):
        return "soft"
    return "hard" if value == "hard" else "soft"


def unit_for(config, site_key: str) -> str:
    """站点 → unit 名（必须显式配置；没有就返回空）。"""
    if config is None:
        return ""
    try:
        mapping = config.get_setting(UNITS_KEY, {}) or {}
    except (AttributeError, TypeError):
        return ""
    if not isinstance(mapping, dict):
        return ""
    return str(mapping.get(str(site_key), "") or "").strip()


def invoke_helper(config, action: str, *args: str, timeout: int = 25,
                  available_fn=None) -> tuple[bool, dict]:
    """通过 sudo -n 调用极窄配额 helper；返回 ``(是否成功, 解析后的 JSON)``。

    ``core/quota_hard.py`` 与 ``core/disk_quota.py`` 共用的唯一 helper 调用入口。
    """
    check = available_fn or available
    ok, reason = check(config)
    if not ok:
        return False, {"ok": False, "error": reason}
    cmd = ["sudo", "-n", helper_path(config), action, *args]
    code, out, err_text = pu.run_cmd(cmd, timeout=timeout)
    text = (out or "").strip()
    try:
        data = json.loads(text) if text else {}
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if code != 0 or not data.get("ok"):
        message = data.get("error") or err_text.strip() or out.strip() \
            or t("helper 调用失败（sudo 需要 root 或 sudoers 授权）")
        data["ok"] = False
        data["error"] = message
    return bool(data.get("ok")), data


def apply(config, site_key: str, quota: dict) -> tuple[bool, dict]:
    """给站点 unit 设置 CPU / 内存硬限制；无字段时直接跳过。"""
    cpu = str(quota.get("cpu_quota", "") or "").strip()
    mem = str(quota.get("memory_max", "") or "").strip()
    if not cpu and not mem:
        return True, {"ok": True, "skipped": True,
                      "message": t("未设置 CPU / 内存硬限制字段，跳过")}
    unit = unit_for(config, site_key)
    if not unit:
        return False, {"ok": False, "error": t(
            "未为站点 {site} 配置 systemd unit（settings.quota_units）；"
            "硬限制需要站点专属 unit，Gearbox 不会自动创建", site=site_key)}
    args: list[str] = [unit]
    if cpu:
        args += ["--cpu", cpu]
    if mem:
        args += ["--mem", mem]
    ok, data = invoke_helper(config, "set", *args)
    data["unit"] = unit
    return ok, data


def clear(config, site_key: str) -> tuple[bool, dict]:
    """清除站点 unit 的 CPU / 内存硬限制属性。"""
    unit = unit_for(config, site_key)
    if not unit:
        return True, {"ok": True, "skipped": True,
                      "message": t("站点未配置 unit，无需清除")}
    ok, data = invoke_helper(config, "clear", unit)
    data["unit"] = unit
    return ok, data


def status(config, site_key: str) -> dict:
    """只读查看站点 unit 的当前属性（诊断用）。"""
    unit = unit_for(config, site_key)
    if not unit:
        return {"ok": False, "unit": "",
                "error": t("站点未配置 systemd unit")}
    ok, data = invoke_helper(config, "show", unit)
    data["unit"] = unit
    return data


def report(config=None) -> dict:
    """CLI 诊断：后端、cgroup v2 / helper 可用性、已配置的 unit。"""
    ok, reason = available(config)
    mapping = {}
    if config is not None:
        try:
            raw = config.get_setting(UNITS_KEY, {}) or {}
            if isinstance(raw, dict):
                mapping = {str(k): str(v) for k, v in raw.items()}
        except (AttributeError, TypeError):
            pass
    return {"backend": backend(config), "available": ok, "reason": reason,
            "helper": helper_path(config), "units": mapping}
