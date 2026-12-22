# -*- coding: utf-8 -*-
"""Linux 服务器上的 systemd 服务后端（第一阶段：务实适配，不引入提权）。

设计边界（见 DECISIONS ADR 30）：

- **不打包 unit 文件、不 sudo**：直接使用发行版已装好的 nginx / php-fpm /
  redis / mysql 单元。systemctl 写操作（start/stop/reload）若因权限失败，
  如实返回失败并提示用户用 root / polkit 授权 —— 绝不尝试隐式提权。
- **只在 Linux + systemd 实际可用时生效**；Windows / 开发机 / 无 systemd
  的环境保持原有进程直管行为，调用方无需改代码。
- **单元名可配置**：`settings.service_units` 允许按发行版覆盖（如
  `{"mysql": "mariadb.service", "php82": "php8.2-fpm.service"}`），
  另有常见默认名的自动探测。
- **不做状态缓存**：状态靠 `systemctl is-active` 实时读取；PID 用
  `systemctl show -p MainPID`，避免 stale 缓存。
"""
import os
import re
import shutil
import sys

from . import config as config_mod
from . import process_utils as pu
from .i18n import t

#: 设置项（必须在 core/config.py::DEFAULT_SETTINGS 登记 —— 见 ADR 29 的坑）
BACKEND_KEY = "service_backend"          # "auto" | "native" | "systemd"
UNITS_KEY = "service_units"              # {kind: unit 名}

#: 各服务的默认 unit 候选名（按优先级）
DEFAULT_UNITS = {
    "nginx": ("nginx.service",),
    "redis": ("redis-server.service", "redis.service"),
    "mysql": ("mysql.service", "mysqld.service", "mariadb.service"),
    "php": ("php-fpm.service", "php8.4-fpm.service", "php8.3-fpm.service",
            "php8.2-fpm.service", "php8.1-fpm.service", "php8.0-fpm.service",
            "php7.4-fpm.service", "php-fpm84.service", "php-fpm83.service",
            "php-fpm82.service"),
}


def version_unit_candidates(version: str) -> list[str]:
    """由版本短名推导 PHP-FPM unit 候选：``php82`` → ``php8.2-fpm.service`` 等。"""
    ver = (version or "").strip().lower()
    if not ver:
        return []
    series = ""
    m = re.fullmatch(r"php(\d)\.(\d+)", ver)
    if m:
        series = f"{m.group(1)}.{m.group(2)}"
    else:
        m = re.fullmatch(r"php(\d)(\d)(?:-fpm)?", ver)
        if m:
            series = f"{m.group(1)}.{m.group(2)}"
        else:
            m = re.fullmatch(r"php(\d+)-fpm", ver)
            if m and len(m.group(1)) >= 2:
                digits = m.group(1)
                series = f"{digits[0]}.{digits[1:]}"
    if not series:
        return []
    return [
        f"php{series}-fpm.service",
        f"php-fpm{series}.service",
        f"php-fpm@{series}.service",
    ]

_IS_LINUX = sys.platform.startswith("linux")
_checked = False
_available = False
_units_cache: dict[str, str] = {}


def system_state() -> str:
    """``systemctl is-system-running`` 的原文；没有 systemd 时返回空串。"""
    if not (_IS_LINUX and shutil.which("systemctl")):
        return ""
    _code, out, err = pu.run_cmd(["systemctl", "is-system-running"], timeout=5)
    return (out or err or "").strip()


def available() -> bool:
    """本机是否是可用的 systemd 环境（Linux + systemctl + PID 1 是 systemd）。"""
    global _checked, _available
    if not _checked:
        _checked = True
        _available = False
        if _IS_LINUX and shutil.which("systemctl"):
            code, out, _ = pu.run_cmd(["systemctl", "is-system-running"], timeout=5)
            # running / degraded 都算 systemd 在管；degraded 表示有单元失败但服务可用
            _available = code == 0 and out.strip() in ("running", "degraded")
    return _available


def backend(config=None, force: bool = False) -> str:
    """解析生效后端："native" 或 "systemd"。

    ``force=True`` 用于 CLI 诊断命令强制查看 systemd 视图；正常路径只读设置。
    """
    if force:
        return "systemd" if available() else "native"
    cfg = config
    if cfg is None:
        try:
            cfg = config_mod.Config()
        except OSError:
            return "native"
    try:
        choice = str(cfg.get_setting(BACKEND_KEY, "auto") or "auto").lower()
    except (AttributeError, TypeError):
        choice = "auto"
    if choice == "native":
        return "native"
    if choice == "systemd":
        return "systemd" if available() else "native"
    # auto：Linux + systemd + 至少能探测到一个已知单元才切，避免误伤开发机
    return "systemd" if available() and any(unit_name(k) for k in DEFAULT_UNITS) \
        else "native"


def unit_name(kind: str, config=None, version: str = "") -> str:
    """解析某服务的 unit 名；返回 "" 表示没有可用单元。

    优先顺序：``settings.service_units[<version>]`` → ``[<kind>]`` →
    ``[<kind>.<version>]`` → 默认候选（看 ``systemctl cat`` 是否真存在）。
    """
    key = str(kind).lower()
    cache_key = f"{key}:{version}"
    if cache_key in _units_cache:
        return _units_cache[cache_key]
    cfg = config
    if cfg is None:
        try:
            cfg = config_mod.Config()
        except OSError:
            cfg = None
    overrides = {}
    if cfg is not None:
        try:
            overrides = cfg.get_setting(UNITS_KEY, {}) or {}
        except (AttributeError, TypeError):
            overrides = {}
    candidates = []
    if version:
        candidates += [str(overrides.get(version) or ""),
                       str(overrides.get(f"{key}.{version}") or "")]
        if key == "php":
            candidates += version_unit_candidates(version)
    candidates.append(str(overrides.get(key) or ""))
    candidates += list(DEFAULT_UNITS.get(key, ()))
    found = ""
    for name in candidates:
        if not name:
            continue
        code, _out, _err = pu.run_cmd(
            ["systemctl", "show", name, "-p", "LoadState", "--value"], timeout=5)
        # LoadState=loaded 才算真有这个 unit（not-found 时 show 也可能 exit 0）
        state = (_out or "").strip()
        if code == 0 and state and state != "not-found":
            found = name
            break
    _units_cache[cache_key] = found
    return found


def invalidate_cache() -> None:
    """设置变更后调用，让单元探测重新执行。"""
    global _checked, _units_cache
    _checked = False
    _units_cache = {}


class SystemdUnit:
    """一个已解析出的 systemd 单元，方法与各 manager 的原生返回值对齐。"""

    def __init__(self, name: str):
        self.name = name

    def _action(self, action: str) -> tuple[bool, str]:
        code, out, err_text = pu.run_cmd(
            ["systemctl", action, self.name], timeout=20)
        text = (out or err_text).strip()
        if code == 0:
            return True, text or t("已执行 systemctl {action} {name}",
                                   action=action, name=self.name)
        hint = t("（systemd 写操作通常需要 root 或 polkit 授权）")
        return False, f"{text or err_text or t('systemctl 执行失败')} {hint}"

    def status(self) -> tuple[bool, list[int]]:
        """返回 (是否 active, PID 列表)；MainPID=0 表示没有主进程。"""
        code, out, _ = pu.run_cmd(
            ["systemctl", "is-active", self.name], timeout=5)
        active = code == 0 and out.strip() == "active"
        pids = []
        if active:
            _c, value, _ = pu.run_cmd(
                ["systemctl", "show", self.name, "-p", "MainPID", "--value"],
                timeout=5)
            try:
                pid = int(value.strip())
                if pid > 0:
                    pids.append(pid)
            except (ValueError, AttributeError):
                pass
        return active, pids

    def is_active(self) -> bool:
        return self.status()[0]

    def start(self) -> str:
        ok, text = self._action("start")
        if not ok:
            raise RuntimeError(text)
        return t("已通过 systemd 启动 {name}：{text}", name=self.name, text=text)

    def stop(self) -> str:
        ok, text = self._action("stop")
        if not ok:
            raise RuntimeError(text)
        return t("已通过 systemd 停止 {name}：{text}", name=self.name, text=text)

    def restart(self) -> str:
        ok, text = self._action("restart")
        if not ok:
            raise RuntimeError(text)
        return t("已通过 systemd 重启 {name}：{text}", name=self.name, text=text)

    def reload(self) -> str:
        ok, text = self._action("reload")
        if not ok:
            raise RuntimeError(text)
        return t("已通过 systemd 重载 {name}：{text}", name=self.name, text=text)

    def describe(self) -> dict:
        active, pids = self.status()
        return {"unit": self.name, "active": active, "pids": pids}


def unit_for(kind: str, config=None, version: str = "") -> SystemdUnit | None:
    """按后端设置返回 systemd 单元；未启用 / 无单元时返回 None。"""
    if backend(config) != "systemd":
        return None
    name = unit_name(kind, config, version)
    return SystemdUnit(name) if name else None


def report(config=None) -> dict:
    """CLI 诊断用：后端、systemd 可用性、各服务单元与状态。"""
    cfg = config
    if cfg is None:
        cfg = config_mod.Config()
    data = {
        "backend": backend(cfg),
        "systemd_available": available(),
        "systemd_state": system_state(),
        "platform": sys.platform,
        "units": {},
        "php_units": {},
    }
    if data["backend"] != "systemd":
        return data
    for kind in ("nginx", "php", "redis", "mysql"):
        unit = unit_for(kind, cfg)
        data["units"][kind] = unit.describe() if unit else {"unit": "", "active": False, "pids": []}
    # 按版本短名再报一层（php82 → php8.2-fpm.service），便于 Linux 服务器排障
    try:
        ports = getattr(cfg, "ports", {}) or {}
        version_names = list(ports.keys()) if isinstance(ports, dict) else []
    except (AttributeError, TypeError):
        version_names = []
    for ver in version_names:
        u = unit_for("php", cfg, ver)
        if u:
            data["php_units"][ver] = u.describe()
    return data
