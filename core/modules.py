# -*- coding: utf-8 -*-
"""可选模块注册表：控制主窗口加载哪些功能页。

约定：
- 默认全部启用；用户可在「设置」页取消勾选非刚需模块；
- `required=True` 的模块为刚需（PHP 版本管理 / Nginx 管理 / 站点映射），不允许取消；
- 被禁用的模块在下次启动时**不创建面板、不实例化对应 manager**，
  因此相关功能代码不会被加载（重启后生效，因为界面在启动时构建）。

插件（``core/plugins/*``）也并入本表（见 :func:`_load_modules`），因此设置页勾选框、
启动快照、CLI ``plugin enable/disable`` 全部自动覆盖插件，无需各处单独维护。

持久化：config.json → settings.disabled_modules（模块 key 列表）。
"""
from .i18n import t

# 左侧导航的分组（顺序即显示顺序；名称是 msgid，由界面用 t() 翻译）
GROUPS: tuple[tuple[str, str], ...] = (
    ("service", "服务"),
    ("site", "站点"),
    ("diag", "诊断"),
    ("other", "其他"),
)
GROUP_KEYS: tuple[str, ...] = tuple(k for k, _ in GROUPS)
GROUP_NAMES: dict[str, str] = dict(GROUPS)

# 内置（非插件）模块：key 需与 ui/main_window.py 中的面板构建分支一致
# group：所属导航分组（见 GROUPS），决定页面挂在左侧导航的哪一组下
_BUILTIN: list[dict] = [
    {"key": "php", "name": "PHP 版本管理", "required": True, "group": "service"},
    {"key": "nginx", "name": "Nginx 管理", "required": True, "group": "service"},
    {"key": "vhost", "name": "站点映射", "required": True, "group": "site"},
    {"key": "redis", "name": "Redis 管理", "required": False, "group": "service"},
    {"key": "mysql", "name": "MySQL 管理", "required": False, "group": "service"},
    {"key": "db", "name": "数据库", "required": False, "group": "site"},
    # legacy：自由 SQL 页；能力已并入「数据库」，新装默认停用（见 DEFAULT_SETTINGS）
    {"key": "sqlite", "name": "SQLite 数据库", "required": False,
     "group": "site", "legacy": True},
    {"key": "log", "name": "Nginx 日志", "required": False, "group": "diag"},
    {"key": "overview", "name": "总览仪表盘", "required": False, "group": "service"},
    {"key": "mail", "name": "邮件捕获", "required": False, "group": "diag"},
    {"key": "ssh", "name": "SSH 管理", "required": False, "group": "other"},
]


def _load_modules() -> list[dict]:
    """内置模块 + 插件声明投影（插件发现失败时退化为仅内置）。"""
    items = [dict(m) for m in _BUILTIN]
    try:
        from .plugins import discovery
    except Exception:  # noqa: BLE001 - 插件子系统不可用不应阻断主程序
        return items
    try:
        specs = discovery.discover()
    except Exception:  # noqa: BLE001
        return items
    for spec in specs:
        if any(str(m["key"]) == spec.key for m in items):
            continue
        items.append({
            "key": spec.key,
            "name": spec.name,
            "required": spec.required,
            "group": spec.nav_group,
        })
    return items


MODULES: list[dict] = _load_modules()

_KEYS = {m["key"] for m in MODULES}
REQUIRED_KEYS = {m["key"] for m in MODULES if m["required"]}
_GROUPS = {m["key"]: m.get("group", "other") for m in MODULES}


def group_of(key: str) -> str:
    """模块所属的导航分组 key（未知 key 归入 other，避免页面消失）。"""
    group = _GROUPS.get(str(key), "other")
    return group if group in GROUP_NAMES else "other"


def normalize(disabled) -> list[str]:
    """清洗配置值：只保留已知且非刚需的 key，去重。"""
    if not isinstance(disabled, (list, tuple, set)):
        return []
    out: list[str] = []
    for k in disabled:
        k = str(k)
        if k in _KEYS and k not in REQUIRED_KEYS and k not in out:
            out.append(k)
    return out


def disabled_modules(config) -> list[str]:
    """返回被禁用的模块 key 列表（已清洗）。"""
    return normalize(config.get_setting("disabled_modules", []))


def is_enabled(key: str, config) -> bool:
    """模块是否启用；未知 key 视为启用（保守，不隐藏功能）。"""
    if key in REQUIRED_KEYS:
        return True
    return key not in disabled_modules(config)


def set_disabled(config, keys) -> list[str]:
    """写入禁用列表（自动剔除刚需与未知项），返回最终列表。"""
    cleaned = normalize(keys)
    config.set_setting("disabled_modules", cleaned)
    return cleaned


def label(meta: dict) -> str:
    """设置界面显示文本（刚需 / 已并入说明）。"""
    name = t(meta["name"])
    if meta.get("required"):
        return f"{name}（{t('刚需，不可取消')}）"
    if meta.get("legacy") and str(meta.get("key")) == "sqlite":
        return f"{name}（{t('已并入「数据库」，建议关闭')}）"
    return name
