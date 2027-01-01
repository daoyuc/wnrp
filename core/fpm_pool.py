# -*- coding: utf-8 -*-
"""每站点 PHP-FPM pool 文件（Linux 服务器，ADR 44）。

设计边界：
- **默认关闭**（``settings.fpm_pool_backend=off``）；显式切 ``file`` 才写 pool。
- **只写 pool.d 下的配置文件**，不创建 systemd unit、不 sudo、不改 php.ini。
- 写前 ``.bak``；成功后把站点 ``fastcgi_pass`` 切到专属 unix socket，并尽量
  ``systemctl reload`` 对应 php-fpm（权限不足如实报告）。
- pool 目录可用 ``settings.fpm_pool_dir`` 覆盖；空则按 PHP 系列探测
  ``/etc/php/<X.Y>/fpm/pool.d`` 或 ``/etc/php-fpm.d``。
"""
from __future__ import annotations

import os
import re
import sys

from . import file_backup
from . import systemd_service
from .config import Config, IS_WIN
from .i18n import t
from .vhost_manager import (
    VhostManager,
    directory_writable,
    is_permission_error,
    safe_conf_base,
    write_permission_message,
)

BACKEND_KEY = "fpm_pool_backend"       # off | file
DIR_KEY = "fpm_pool_dir"
SOCK_DIR_KEY = "fpm_pool_socket_dir"
USER_KEY = "fpm_pool_user"
GROUP_KEY = "fpm_pool_group"
POOLS_KEY = "site_fpm_pools"           # {site_key: {php, socket, pool_file, ...}}

_RE_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")
_RE_SERIES = re.compile(r"(\d+)\.(\d+)")


def backend(config: Config | None = None) -> str:
    cfg = config or Config()
    try:
        val = str(cfg.get_setting(BACKEND_KEY, "off") or "off").lower()
    except (AttributeError, TypeError):
        val = "off"
    return val if val in ("off", "file") else "off"


def _setting(cfg: Config, key: str, default: str = "") -> str:
    try:
        return str(cfg.get_setting(key, default) or default).strip()
    except (AttributeError, TypeError):
        return default


def series_from_php(php_name: str, display: str = "") -> str:
    """``php82`` / ``8.2.4`` → ``8.2``。"""
    disp = (display or "").strip()
    m = _RE_SERIES.search(disp)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    name = (php_name or "").strip().lower()
    m = re.fullmatch(r"php(\d)\.(\d+)", name)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    m = re.fullmatch(r"php(\d)(\d)(?:-fpm)?", name)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    return ""


def detect_pool_dir(series: str = "", config: Config | None = None) -> str:
    """解析 pool.d 目录：设置覆盖 → 按系列探测 → 通用路径。"""
    cfg = config or Config()
    override = _setting(cfg, DIR_KEY)
    if override:
        return os.path.expanduser(override)
    cands: list[str] = []
    if series:
        cands.append(f"/etc/php/{series}/fpm/pool.d")
    cands += ["/etc/php-fpm.d", "/usr/local/etc/php-fpm.d"]
    for d in cands:
        if os.path.isdir(d):
            return d
    return cands[0] if cands else ""


def socket_dir(config: Config | None = None) -> str:
    cfg = config or Config()
    d = _setting(cfg, SOCK_DIR_KEY)
    return os.path.expanduser(d) if d else "/run/php"


def pool_user_group(config: Config | None = None) -> tuple[str, str]:
    cfg = config or Config()
    user = _setting(cfg, USER_KEY) or ("www-data" if not IS_WIN else "nginx")
    group = _setting(cfg, GROUP_KEY) or user
    # RHEL 常见 nginx 用户
    if user == "www-data" and os.path.isdir("/etc/php-fpm.d") and not os.path.isdir("/etc/php"):
        user = group = _setting(cfg, USER_KEY) or "nginx"
        if not _setting(cfg, GROUP_KEY):
            group = user
    return user, group


def site_key_from(target: str, conf_name: str = "") -> str:
    base = conf_name or target
    base = os.path.basename(base)
    if base.endswith(".conf.disabled"):
        base = base[: -len(".disabled")]
    if base.endswith(".conf"):
        base = base[:-5]
    key = safe_conf_base(base) if base else "site"
    return key


def pool_filename(site_key: str) -> str:
    return f"phpvm-{site_key}.conf"


def pool_socket_path(site_key: str, config: Config | None = None) -> str:
    return os.path.join(socket_dir(config), f"phpvm-{site_key}.sock")


def render_pool(*, site_key: str, socket: str, user: str, group: str,
                docroot: str = "", pm_max_children: int = 5) -> str:
    """渲染一份独立 FPM pool 配置文本。"""
    if not _RE_SAFE.match(site_key):
        raise ValueError(t("非法站点标识：{key}", key=site_key))
    root_line = f"\n; phpvm docroot hint: {docroot}\n" if docroot else "\n"
    children = max(1, min(int(pm_max_children or 5), 64))
    return (
        f"; phpvm managed FPM pool for site {site_key}\n"
        f"; 由 phpvm site pool-set 生成；删除请用 site pool-clear\n"
        f"[{site_key}]\n"
        f"user = {user}\n"
        f"group = {group}\n"
        f"listen = {socket}\n"
        f"listen.owner = {user}\n"
        f"listen.group = {group}\n"
        f"listen.mode = 0660\n"
        f"pm = ondemand\n"
        f"pm.max_children = {children}\n"
        f"pm.process_idle_timeout = 10s\n"
        f"pm.max_requests = 500\n"
        f"clear_env = no\n"
        f"{root_line}"
    )


def get_pool(config: Config, site_key: str) -> dict | None:
    pools = config.get_setting(POOLS_KEY, {}) or {}
    row = pools.get(site_key)
    return dict(row) if isinstance(row, dict) else None


def list_pools(config: Config) -> dict[str, dict]:
    pools = config.get_setting(POOLS_KEY, {}) or {}
    return {k: dict(v) for k, v in pools.items() if isinstance(v, dict)}


def status(config: Config | None = None) -> dict:
    """只读诊断：后端、目录、已登记 pool。"""
    cfg = config or Config()
    b = backend(cfg)
    data = {
        "backend": b,
        "platform": sys.platform,
        "pool_dir": detect_pool_dir(config=cfg),
        "socket_dir": socket_dir(cfg),
        "user_group": list(pool_user_group(cfg)),
        "pools": list_pools(cfg),
        "available": (not IS_WIN) and b == "file",
        "message": "",
    }
    if IS_WIN:
        data["message"] = t("Windows 不支持系统 PHP-FPM pool 文件后端")
    elif b == "off":
        data["message"] = t("fpm_pool_backend=off；config set settings.fpm_pool_backend file 后启用")
    elif not os.path.isdir(data["pool_dir"]):
        data["message"] = t("pool 目录不存在：{path}（可用 settings.fpm_pool_dir 覆盖）",
                            path=data["pool_dir"])
    else:
        data["message"] = t("file 后端就绪：{path}", path=data["pool_dir"])
    return data


def apply_pool(*, config: Config, site_key: str, php_name: str,
               display: str = "", docroot: str = "",
               vhost_path: str = "", server_name: str = "",
               dry_run: bool = False, reload_fpm: bool = True,
               reload_nginx: bool = True, pm_max_children: int = 5) -> dict:
    """写 pool 文件 → 切站点 fastcgi_pass → 可选 reload FPM/nginx。"""
    if IS_WIN:
        return {"ok": False, "message": t("Windows 不支持系统 PHP-FPM pool 文件后端")}
    if backend(config) != "file":
        return {"ok": False, "message": t(
            "请先 config set settings.fpm_pool_backend file（当前：{b}）",
            b=backend(config))}
    if not _RE_SAFE.match(site_key):
        return {"ok": False, "message": t("非法站点标识：{key}", key=site_key)}

    series = series_from_php(php_name, display)
    pool_dir = detect_pool_dir(series, config)
    sock = pool_socket_path(site_key, config)
    user, group = pool_user_group(config)
    pool_path = os.path.join(pool_dir, pool_filename(site_key))
    content = render_pool(site_key=site_key, socket=sock, user=user, group=group,
                          docroot=docroot, pm_max_children=pm_max_children)
    plan = {
        "ok": True, "dry_run": dry_run, "site_key": site_key, "php": php_name,
        "series": series, "pool_file": pool_path, "socket": sock,
        "user": user, "group": group, "content": content,
        "vhost_path": vhost_path, "server_name": server_name,
        "message": t("将写入 FPM pool {path} 并把站点切到 {sock}",
                     path=pool_path, sock=sock),
    }
    if dry_run:
        if pool_dir and not directory_writable(pool_dir):
            plan["writable"] = False
            plan["notes"] = [write_permission_message(pool_dir)]
        else:
            plan["writable"] = True
        return plan
    if pool_dir and not directory_writable(pool_dir):
        return {"ok": False, "pool_file": pool_path,
                "message": write_permission_message(pool_dir)}
    if not os.path.isdir(pool_dir):
        try:
            os.makedirs(pool_dir, exist_ok=True)
        except OSError as e:
            message = (write_permission_message(pool_dir)
                       if is_permission_error(e) else t(
                           "无法创建 pool 目录 {path}：{err}",
                           path=pool_dir, err=e))
            return {"ok": False, "message": message}

    backup = ""
    try:
        if os.path.exists(pool_path):
            backup = file_backup.backup(pool_path)
        with open(pool_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
    except OSError as e:
        message = (write_permission_message(pool_dir or pool_path)
                   if is_permission_error(e) else t("写入 pool 失败：{err}", err=e))
        return {"ok": False, "message": message,
                "pool_file": pool_path}

    vhost_res: dict = {}
    if vhost_path and server_name:
        vm = VhostManager(config)
        vhost_res = vm.set_site_php(vhost_path, server_name, socket=sock)
        if not vhost_res.get("ok"):
            if backup:
                file_backup.restore(backup, pool_path)
            elif os.path.exists(pool_path):
                try:
                    os.remove(pool_path)
                except OSError:
                    pass
            return {"ok": False, "pool_file": pool_path, "backup": backup,
                    "message": t("pool 已写但切换 fastcgi_pass 失败：{err}",
                                 err=vhost_res.get("message") or ""),
                    "vhost": vhost_res}

    record = {
        "php": php_name, "series": series, "socket": sock,
        "pool_file": pool_path, "user": user, "group": group,
    }
    pools = dict(list_pools(config))
    pools[site_key] = record
    config.set_setting(POOLS_KEY, pools)

    notes: list[str] = []
    if reload_fpm:
        unit = systemd_service.unit_for("php", config, php_name) \
            or systemd_service.unit_for("php", config)
        if unit:
            try:
                notes.append(unit.reload())
            except RuntimeError as e:
                notes.append(str(e))
        else:
            notes.append(t("未找到 php-fpm systemd 单元，请手动 reload"))
    if reload_nginx and vhost_path:
        try:
            from .nginx_manager import NginxManager
            ng = NginxManager(config)
            running, _ = ng.get_status()
            if running:
                notes.append(ng.reload())
        except Exception as e:  # noqa: BLE001
            notes.append(str(e))

    return {
        "ok": True, "site_key": site_key, "php": php_name, "series": series,
        "pool_file": pool_path, "socket": sock, "backup": backup,
        "vhost": vhost_res, "notes": notes,
        "message": t("已为 {site} 创建 FPM pool 并指向 {sock}",
                     site=site_key, sock=sock),
    }


def clear_pool(*, config: Config, site_key: str, vhost_path: str = "",
               server_name: str = "", fallback_port: int | None = None,
               fallback_socket: str = "", dry_run: bool = False,
               reload_fpm: bool = True, reload_nginx: bool = True) -> dict:
    """删除 phpvm 管理的 pool 文件，可选把站点 fastcgi 切回版本默认。"""
    row = get_pool(config, site_key) or {}
    pool_path = row.get("pool_file") or os.path.join(
        detect_pool_dir(row.get("series") or "", config), pool_filename(site_key))
    if dry_run:
        return {"ok": True, "dry_run": True, "site_key": site_key,
                "pool_file": pool_path,
                "message": t("将删除 FPM pool {path}", path=pool_path)}
    backup = ""
    removed = False
    if os.path.exists(pool_path):
        try:
            backup = file_backup.backup(pool_path)
            os.remove(pool_path)
            removed = True
        except OSError as e:
            return {"ok": False, "message": t("删除 pool 失败：{err}", err=e)}

    vhost_res: dict = {}
    if vhost_path and server_name and (fallback_socket or fallback_port is not None):
        vm = VhostManager(config)
        vhost_res = vm.set_site_php(
            vhost_path, server_name,
            None if fallback_socket else fallback_port,
            socket=fallback_socket or "")

    pools = dict(list_pools(config))
    pools.pop(site_key, None)
    config.set_setting(POOLS_KEY, pools)

    notes: list[str] = []
    php_name = row.get("php") or ""
    if reload_fpm and php_name:
        unit = systemd_service.unit_for("php", config, php_name) \
            or systemd_service.unit_for("php", config)
        if unit:
            try:
                notes.append(unit.reload())
            except RuntimeError as e:
                notes.append(str(e))
    if reload_nginx and vhost_path:
        try:
            from .nginx_manager import NginxManager
            ng = NginxManager(config)
            running, _ = ng.get_status()
            if running:
                notes.append(ng.reload())
        except Exception as e:  # noqa: BLE001
            notes.append(str(e))

    return {
        "ok": True, "site_key": site_key, "pool_file": pool_path,
        "removed": removed, "backup": backup, "vhost": vhost_res, "notes": notes,
        "message": t("已清除站点 {site} 的 FPM pool", site=site_key),
    }
