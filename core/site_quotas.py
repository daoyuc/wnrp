# -*- coding: utf-8 -*-
"""站点资源配额（软限制）的持久化与校验。

第一阶段只做**软限制**：全部由 nginx 指令实现，不需要 cgroup / systemd，
也不需要远端 agent。配额存在 ``config.json → settings.site_quotas``，随现有
备份 / 迁移流程走；不含敏感信息，不必像 ``ssh_hosts.json`` 那样单独收紧。

「硬限制」（CPUQuota / MemoryMax / 磁盘 quota）作为第二阶段，见 DECISIONS
ADR 25：本模块只保存字段，不负责渲染或落盘到 nginx —— 那是
``site_templates`` 与 ``site_service`` 的职责。
"""
import re

#: 站点标识 → 配额字典。站点标识用去后缀的 vhost 文件名（safe_conf_base），
#: 域名变更不会影响配额归属。
STORE_KEY = "site_quotas"

#: 字段定义：name -> (默认值, 校验正则或 None, 非法时的说明)
FIELDS = {
    "rate_limit": ("", r"^\d+[kmgt]?$", "带宽限制，如 1m / 500k（留空表示不限制）"),
    "req_limit": ("", r"^\d+r/[sm]$", "请求速率，如 10r/s（留空表示不限制）"),
    "conn_limit": (0, r"^\d{1,6}$", "并发连接数，1–100000（0 表示不限制）"),
    "max_body": ("", r"^\d+[kmgt]?$", "上传大小，如 20m（留空表示用模板默认）"),
    "php_memory_limit": ("", r"^\d+[KMGT]M?$", "PHP 内存上限，如 128M / 1G"),
    "php_max_execution": (0, r"^\d{1,5}$", "PHP 执行超时秒数，1–65535"),
    # cgroup v2 硬限制字段（ADR 31）：只在 settings.quota_backend=hard 时应用。
    # CPUQuota 支持 >100% 表示可用多个核（systemd 口径），Mem 用 K/M/G/T 后缀。
    "cpu_quota": ("", r"^\d{1,4}(?:\.\d+)?%$", "CPU 上限百分比，如 50% / 150%（1–1000）"),
    "memory_max": ("", r"^\d{1,6}[KMGT]$", "进程组内存上限，如 512M / 2G"),
}


def default_quota() -> dict:
    """返回一份全字段的空配额。"""
    return {name: spec[0] for name, spec in FIELDS.items()}


def validate_quotas(raw: dict | None) -> tuple[dict, str]:
    """校验并归一化配额字典，返回 ``(quota, 错误)``。

    未知字段忽略；空字符串 / 0 视为「不限制」；数字型字段按字符串正则校验后
    转回 int。这样 CLI 传字符串、GUI 传数字都能走同一套校验。
    """
    out = default_quota()
    for name, value in (raw or {}).items():
        if name not in FIELDS:
            continue
        default, pattern, hint = FIELDS[name]
        text = str(value).strip() if value is not None else ""
        if not text or text == "0":
            continue
        if pattern and not re.fullmatch(pattern, text, re.I):
            return {}, f"{name} 格式不合法：{text}（{hint}）"
        if name == "cpu_quota" and float(text.rstrip("%")) > 1000:
            return {}, f"{name} 超出范围：{text}（{hint}）"
        if isinstance(default, int):
            num = int(text)
            if num < 0 or num > 100000:
                return {}, f"{name} 超出范围：{text}（{hint}）"
            out[name] = num
        else:
            out[name] = text
    return out, ""


def load_quotas(config) -> dict:
    """读取全部站点配额（没有则空表）。"""
    try:
        raw = config.get_setting(STORE_KEY, {}) or {}
    except (AttributeError, TypeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, value in raw.items():
        quota, err = validate_quotas(value)
        if not err:
            out[str(key)] = quota
    return out


def save_quotas(config, quotas: dict) -> None:
    """持久化全部配额（调用方已 validate）。"""
    config.set_setting(STORE_KEY, quotas)


def get_quota(config, site_key: str) -> dict:
    quota = load_quotas(config).get(str(site_key))
    return dict(quota) if quota else default_quota()


def set_quota(config, site_key: str, patch: dict) -> tuple[dict, str]:
    """合并写入一个站点的配额；返回 ``(新配额, 错误)``。"""
    quota, err = validate_quotas(patch)
    if err:
        return {}, err
    all_quotas = load_quotas(config)
    all_quotas[str(site_key)] = quota
    save_quotas(config, all_quotas)
    return quota, ""


def clear_quota(config, site_key: str) -> bool:
    """删除一个站点的配额记录；返回是否确实删掉了。"""
    all_quotas = load_quotas(config)
    if str(site_key) not in all_quotas:
        return False
    del all_quotas[str(site_key)]
    save_quotas(config, all_quotas)
    return True


def active_directives(quota: dict, site_key: str) -> list[tuple[str, str]]:
    """把配额翻译成 vhost server 块内的 nginx 指令 ``[(name, value)]``。

    只返回本阶段能独立生效的指令；zone 定义（limit_req_zone /
    limit_conn_zone）由 ``zone_directives()`` 返回，需写进 http 块。
    """
    out = []
    if quota.get("max_body"):
        out.append(("client_max_body_size", str(quota["max_body"])))
    if quota.get("rate_limit"):
        out.append(("limit_rate", str(quota["rate_limit"])))
    if quota.get("req_limit"):
        out.append(("limit_req", f"zone={req_zone_name(site_key)} burst=20 nodelay"))
    if quota.get("conn_limit"):
        out.append(("limit_conn", f"{conn_zone_name(site_key)} {quota['conn_limit']}"))
    return out


def zone_directives(quota: dict, site_key: str) -> list[tuple[str, str]]:
    """返回需写进 http 块的共享内存区定义（同名多值，不互相覆盖）。"""
    out = []
    if quota.get("req_limit"):
        out.append(("limit_req_zone",
                    f"$binary_remote_addr zone={req_zone_name(site_key)}:10m "
                    f"rate={quota['req_limit']}"))
    if quota.get("conn_limit"):
        out.append(("limit_conn_zone",
                    f"$binary_remote_addr zone={conn_zone_name(site_key)}:10m"))
    return out


def php_value_directive(quota: dict) -> str:
    """PHP 层软限制：用 ``fastcgi_param PHP_VALUE`` 注入 FPM，不改 php.ini / pool。"""
    parts = []
    if quota.get("php_memory_limit"):
        parts.append(f"memory_limit={quota['php_memory_limit']}")
    if quota.get("php_max_execution"):
        parts.append(f"max_execution_time={quota['php_max_execution']}")
    if not parts:
        return ""
    value = " \\n".join(parts)
    return f'        fastcgi_param PHP_VALUE "{value}";\n'


def req_zone_name(site_key: str) -> str:
    return "phpvm_r_" + _safe_zone(site_key)


def conn_zone_name(site_key: str) -> str:
    return "phpvm_c_" + _safe_zone(site_key)


def _safe_zone(site_key: str) -> str:
    import hashlib
    return hashlib.md5(str(site_key).encode("utf-8")).hexdigest()[:10]
