# -*- coding: utf-8 -*-
"""PHP 启动范围策略（单一权威实现，供 ServiceGroup、开机自启与崩溃自愈守护进程共用）。

支持范围（``PHP_SCOPES``）：
- ``newest``（默认）：版本号最新的那个；
- ``used``：站点 vhost 实际引用到的版本 + 最新版；
- ``active``：跟随终端/cmd 当前生效的版本（找不到回落最新）；
- ``custom``：按 PHP 页勾选名单（``settings.autostart_php_versions``）；
- ``all``：全部版本。
"""
import os

from . import run_log
from .i18n import t
from .php_manager import version_key

# PHP 启动范围（界面下拉的顺序即此顺序：默认项在最前）
PHP_SCOPE_NEWEST = "newest"
PHP_SCOPE_USED = "used"
PHP_SCOPE_ACTIVE = "active"
PHP_SCOPE_CUSTOM = "custom"
PHP_SCOPE_ALL = "all"
PHP_SCOPES = (
    PHP_SCOPE_NEWEST,
    PHP_SCOPE_USED,
    PHP_SCOPE_ACTIVE,
    PHP_SCOPE_CUSTOM,
    PHP_SCOPE_ALL,
)

#: 开机自启勾选名单的配置键（PHP 页「开机自启」列维护；scope=custom 时生效）
SETTING_AUTOSTART_VERSIONS = "autostart_php_versions"

_SCOPE_LABELS = {
    PHP_SCOPE_NEWEST: "仅最新版本",
    PHP_SCOPE_USED: "站点实际引用 + 最新版",
    PHP_SCOPE_ACTIVE: "跟随 cmd 中生效的版本",
    PHP_SCOPE_CUSTOM: "按 PHP 页勾选",
    PHP_SCOPE_ALL: "全部版本",
}


def scope_label(scope: str) -> str:
    """启动范围的展示名（经 i18n 翻译）；未知取值按默认的「仅最新版本」显示。"""
    return t(_SCOPE_LABELS.get(scope, _SCOPE_LABELS[PHP_SCOPE_NEWEST]))


def autostart_versions(config) -> list[str]:
    """设置里勾选的开机自启版本名（去空白、去重、保持配置顺序）。

    只接受字符串项：配置被手工改坏（非列表 / 含非字符串）时忽略非法项，
    保证「勾选框 → 配置 → 开机策略」这条链路不因脏数据抛错。
    """
    raw = config.get_setting(SETTING_AUTOSTART_VERSIONS, []) if config else []
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for item in raw:
        name = str(item).strip()
        if name and name not in out:
            out.append(name)
    return out


def set_autostart_versions(config, names: list[str]) -> None:
    """写入勾选名单（去重保序，供 PHP 页勾选框与脚本共用同一份格式）。"""
    out: list[str] = []
    for item in names or []:
        name = str(item).strip()
        if name and name not in out:
            out.append(name)
    config.set_setting(SETTING_AUTOSTART_VERSIONS, out)


def scan_php_versions(php_mgr) -> list:
    """确保 PHP 版本已扫描并刷新运行状态（失败时保持现状），返回版本列表。"""
    try:
        if not php_mgr.versions:
            php_mgr.versions = php_mgr.scan_versions()
        php_mgr.refresh_all_status()
    except Exception:  # noqa: BLE001
        pass
    return list(php_mgr.versions or [])


def _ensure_display(php_mgr) -> None:
    """display 为空时先解析版本号（跑 `php -v`，带 mtime 缓存），供「最新版」判定。"""
    versions = php_mgr.versions or []
    if not any(not (getattr(v, "display", "") or "") for v in versions):
        return
    resolve = getattr(php_mgr, "resolve", None)
    if not callable(resolve):
        return
    try:
        resolve(refresh_status=False)
    except Exception:  # noqa: BLE001 —— 解析失败则用目录名兜底（见 version_key）
        pass


def _newest(php_mgr):
    """版本号最新的版本（本机即 php85）；无版本时返回 None。"""
    versions = php_mgr.versions or []
    if not versions:
        return None
    _ensure_display(php_mgr)
    return max(versions, key=version_key)


def _active(php_mgr):
    """cmd / 终端中 `php` 实际生效的版本（User PATH 置顶者）；找不到回落最新。"""
    try:
        from .path_manager import get_effective_php_dir

        target = get_effective_php_dir()
    except Exception:  # noqa: BLE001
        target = None
    if target:
        key = os.path.normcase(os.path.abspath(target))
        for v in php_mgr.versions or []:
            if os.path.normcase(os.path.abspath(v.dir)) == key:
                return v
    return _newest(php_mgr)


def _used(php_mgr):
    """站点实际引用到的版本（vhost 的 fastcgi_pass 端口反查）+ 最新版。"""
    picked = [_newest(php_mgr)]
    ports: set[int] = set()
    try:
        from .vhost_manager import VhostManager

        vm = VhostManager(php_mgr.config)
        ports = {e.port for e in vm.scan() if e.port}
    except Exception:  # noqa: BLE001 —— 读不到 nginx 配置时退化为「仅最新」
        ports = set()
    for v in php_mgr.versions or []:
        if v.port in ports and v not in picked:
            picked.append(v)
    return picked


def _custom(php_mgr):
    """PHP 页勾选了「开机自启」的版本；一个都没勾时回落「仅最新版本」。"""
    names = autostart_versions(php_mgr.config)
    if not names:
        run_log.warn("services", t("未勾选任何开机自启的 PHP 版本，已按「仅最新版本」处理"))
        return [_newest(php_mgr)]
    wanted = set(names)
    picked = [v for v in php_mgr.versions or [] if v.name in wanted]
    missing = sorted(wanted - {v.name for v in picked})
    if missing:
        run_log.warn("services", t("未找到 PHP 版本：{names}",
                                   names="、".join(missing)))
    return picked or [_newest(php_mgr)]


def select_php_targets(php_mgr, php_scope: str = PHP_SCOPE_ALL,
                       php_names: list[str] | None = None) -> tuple[list, list]:
    """按策略挑出本次要启动的 PHP 版本，返回 ``(要启动, 被跳过)``。

    - ``php_names`` 非空时按版本名精确指定（忽略 ``php_scope``）；
    - ``custom`` 取 PHP 页勾选名单（未勾选则回落「仅最新版本」）；
    - 未知 ``php_scope`` 保守回落到「仅最新版本」并记日志；
    - 返回值按版本号升序排列，便于日志阅读。
    """
    versions = list(php_mgr.versions or [])
    if not versions:
        versions = scan_php_versions(php_mgr)
    if not versions:
        return [], []
    scope = (php_scope or PHP_SCOPE_ALL).lower()

    if php_names:
        wanted = {str(n) for n in php_names}
        picked = [v for v in versions if v.name in wanted]
        missing = sorted(wanted - {v.name for v in picked})
        if missing:
            run_log.warn("services", t("未找到 PHP 版本：{names}",
                                       names="、".join(missing)))
    elif scope == PHP_SCOPE_ALL:
        return versions, []
    elif scope == PHP_SCOPE_NEWEST:
        picked = [_newest(php_mgr)]
    elif scope == PHP_SCOPE_ACTIVE:
        picked = [_active(php_mgr)]
    elif scope == PHP_SCOPE_USED:
        picked = _used(php_mgr)
    elif scope == PHP_SCOPE_CUSTOM:
        picked = _custom(php_mgr)
    else:
        run_log.warn("services", t("未知的 PHP 启动策略：{scope}，已按「仅最新版本」处理",
                                   scope=scope))
        picked = [_newest(php_mgr)]

    kept = [v for v in picked if v is not None]
    ids = {id(v) for v in kept}
    skipped = [v for v in versions if id(v) not in ids]
    kept.sort(key=version_key)
    return kept, skipped
