# -*- coding: utf-8 -*-
"""Linux 发行版 nginx 站点布局探测（Debian sites-enabled / RHEL conf.d）。

设计边界：
- 只在 NginxManager ``mode == "system"``（系统包 nginx）时启用自动探测；
  WNRP root / Homebrew 布局仍写 ``<site_base>/vhost``，行为不变。
- **不改发行版主配置的默认 include**：Debian 已有 ``include sites-enabled/*``、
  RHEL 已有 ``include conf.d/*.conf`` 时视为已覆盖；未覆盖时只报告，
  不擅自往发行版 ``nginx.conf`` 塞自定义 ``vhost/`` include（避免与 apt/yum
  升级冲突）。自定义 ``vhost`` 布局仍走既有 ensure_include。
- 站点写目录可通过 ``settings.nginx_site_layout`` 强制：
  ``auto`` / ``vhost`` / ``sites-enabled`` / ``conf.d``。
"""
from __future__ import annotations

import os
from dataclasses import dataclass

LAYOUT_KEY = "nginx_site_layout"
LAYOUT_AUTO = "auto"
LAYOUT_VHOST = "vhost"
LAYOUT_SITES = "sites-enabled"
LAYOUT_CONFD = "conf.d"
VALID_LAYOUTS = (LAYOUT_AUTO, LAYOUT_VHOST, LAYOUT_SITES, LAYOUT_CONFD)


@dataclass(frozen=True)
class NginxSiteLayout:
    """一次布局解析结果。"""

    kind: str                 # vhost | sites-enabled | conf.d
    available_dir: str        # 写入 .conf 的目录
    enabled_dir: str | None   # Debian sites-enabled；其它为 None
    manages_symlink: bool     # True：启用靠 symlink，禁用靠摘链

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "available_dir": self.available_dir,
            "enabled_dir": self.enabled_dir or "",
            "manages_symlink": self.manages_symlink,
        }


def _vhost_layout(site_base: str) -> NginxSiteLayout:
    return NginxSiteLayout(
        kind=LAYOUT_VHOST,
        available_dir=os.path.join(site_base, "vhost"),
        enabled_dir=None,
        manages_symlink=False,
    )


def _sites_layout(prefix: str) -> NginxSiteLayout:
    return NginxSiteLayout(
        kind=LAYOUT_SITES,
        available_dir=os.path.join(prefix, "sites-available"),
        enabled_dir=os.path.join(prefix, "sites-enabled"),
        manages_symlink=True,
    )


def _confd_layout(prefix: str) -> NginxSiteLayout:
    return NginxSiteLayout(
        kind=LAYOUT_CONFD,
        available_dir=os.path.join(prefix, "conf.d"),
        enabled_dir=None,
        manages_symlink=False,
    )


def detect(prefix: str, site_base: str, *, setting: str = LAYOUT_AUTO,
           mode: str = "") -> NginxSiteLayout:
    """按设置与目录实况解析站点布局。

    ``mode`` 非 ``system`` 时强制 ``vhost``（开发机 / WNRP / brew 不变）。
    """
    choice = (setting or LAYOUT_AUTO).strip().lower() or LAYOUT_AUTO
    if choice not in VALID_LAYOUTS:
        choice = LAYOUT_AUTO
    if mode != "system" and choice == LAYOUT_AUTO:
        return _vhost_layout(site_base)
    if choice == LAYOUT_VHOST:
        return _vhost_layout(site_base)
    if choice == LAYOUT_SITES:
        return _sites_layout(prefix)
    if choice == LAYOUT_CONFD:
        return _confd_layout(prefix)
    # auto + system：优先 Debian，其次 RHEL，否则回退 Gearbox vhost/
    sa = os.path.join(prefix, "sites-available")
    se = os.path.join(prefix, "sites-enabled")
    if os.path.isdir(sa) and os.path.isdir(se):
        return _sites_layout(prefix)
    cd = os.path.join(prefix, "conf.d")
    if os.path.isdir(cd):
        return _confd_layout(prefix)
    return _vhost_layout(site_base)


def enabled_link_path(layout: NginxSiteLayout, conf_path: str) -> str:
    """sites-enabled 下对应的 symlink 路径；非 symlink 布局返回空串。"""
    if not layout.manages_symlink or not layout.enabled_dir:
        return ""
    name = os.path.basename(conf_path)
    if name.endswith(".disabled"):
        name = name[: -len(".disabled")]
    if not name.endswith(".conf"):
        return ""
    return os.path.join(layout.enabled_dir, name)


def is_site_enabled(layout: NginxSiteLayout, conf_path: str) -> bool:
    """站点是否处于启用状态。"""
    if conf_path.endswith(".disabled"):
        return False
    link = enabled_link_path(layout, conf_path)
    if not link:
        return True  # 非 symlink 布局：.conf 即启用
    try:
        return os.path.lexists(link)
    except OSError:
        return False


def ensure_enabled_link(layout: NginxSiteLayout, conf_path: str) -> dict:
    """Debian：保证 sites-enabled 有指向 sites-available 的相对 symlink。

    返回 {ok, changed, path, message}。
    """
    link = enabled_link_path(layout, conf_path)
    if not link:
        return {"ok": True, "changed": False, "path": "", "message": ""}
    if os.path.lexists(link):
        return {"ok": True, "changed": False, "path": link, "message": ""}
    try:
        os.makedirs(layout.enabled_dir or "", exist_ok=True)
        # 相对路径：sites-enabled/x.conf → ../sites-available/x.conf
        target = os.path.join("..", "sites-available", os.path.basename(conf_path))
        os.symlink(target, link)
        return {"ok": True, "changed": True, "path": link, "message": ""}
    except OSError as e:
        return {"ok": False, "changed": False, "path": link,
                "message": str(e)}


def remove_enabled_link(layout: NginxSiteLayout, conf_path: str) -> dict:
    """摘掉 sites-enabled symlink（禁用站点）。"""
    link = enabled_link_path(layout, conf_path)
    if not link:
        return {"ok": True, "changed": False, "path": "", "message": ""}
    if not os.path.lexists(link):
        return {"ok": True, "changed": False, "path": link, "message": ""}
    try:
        os.unlink(link)
        return {"ok": True, "changed": True, "path": link, "message": ""}
    except OSError as e:
        return {"ok": False, "changed": False, "path": link,
                "message": str(e)}
