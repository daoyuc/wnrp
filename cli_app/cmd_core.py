# -*- coding: utf-8 -*-
"""核心系统命令：version / env / schema / config / overview / monitor / services / update / module。"""
import json
import os
import sys

from core import (
    app_paths,
    config as config_mod,
    modules,
    version,
)
from core.config import Config, WNRP_ROOT
from core.i18n import t
from . import common as c
from .common import (
    COMMON,
    Result,
    _describe_parser,
    _flag,
    _leaf,
    _mysql_dict,
    _nginx,
    _nginx_dict,
    _php_dict,
    _php_manager,
    _redis_dict,
    _service_group,
)


def _updater():
    from core import updater
    return updater


def cmd_version(a, r: Result) -> Result:
    data = {
        "app_name": version.APP_NAME,
        "app_display_name": version.APP_DISPLAY_NAME,
        "app_version": version.version(),
        "app_id": version.APP_ID,
        "platform": version.platform_key(),
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "env_root": WNRP_ROOT,
        "package_dir": app_paths.package_dir(),
        "data_dir": app_paths.data_dir(),
        "config_path": config_mod.default_config_path(),
        "installed_bundle": app_paths.is_installed_bundle(),
        "auto_update_supported": _updater().supports_auto_update(),
        "updates_dir": _updater().updates_dir(),
        "repo": version.GITHUB_REPO,
        "release_page": version.RELEASES_PAGE.format(repo=version.GITHUB_REPO),
    }
    r.data = data
    r.say(f"{version.APP_DISPLAY_NAME} {data['app_version']}（{data['platform']}）")
    r.say(f"环境根：{data['env_root']}")
    r.say(f"数据目录：{data['data_dir']}")
    r.say(f"配置：{data['config_path']}")
    return r


def cmd_env(a, r: Result) -> Result:
    cfg = c.new_config()
    ng = _nginx()
    pm = _php_manager(cfg, refresh=True, fast=True)
    data = {
        "app_version": version.version(),
        "platform": version.platform_key(),
        "env_root": WNRP_ROOT,
        "data_dir": app_paths.data_dir(),
        "config_path": config_mod.default_config_path(),
        "modules": {m["key"]: modules.is_enabled(m["key"], cfg) for m in modules.MODULES},
        "nginx": _nginx_dict(ng),
        "php": [_php_dict(v) for v in pm.versions],
    }
    if modules.is_enabled("redis", cfg):
        from core.redis_manager import RedisManager
        redis_mgr = RedisManager(config=cfg)
        data["redis"] = [_redis_dict(i, redis_mgr) for i in redis_mgr.refresh_instances()]
    if modules.is_enabled("mysql", cfg):
        from core.mysql_manager import MysqlManager
        mysql_mgr = MysqlManager(config=cfg)
        data["mysql"] = [_mysql_dict(i, mysql_mgr) for i in mysql_mgr.instances]
    r.data = data
    r.say(f"{version.APP_DISPLAY_NAME} {data['app_version']} · nginx "
          f"{'运行中' if data['nginx']['running'] else '已停止'}"
          f"（{data['nginx']['version'] or '未知版本'}）")
    for v in data["php"]:
        r.say(f"  {'●' if v['running'] else '○'} {v['name']} · PHP {v['display'] or '?'} "
              f"· 端口 {v['port']}" + (f" · PID {v['pid']}" if v["pid"] else ""))
    return r


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
def cmd_config_list(a, r: Result) -> Result:
    cfg = c.new_config()
    data = {
        "config_path": cfg.config_path,
        "ports": dict(cfg.ports),
        "settings": dict(cfg.settings),
        "defaults": {"ports": dict(config_mod.DEFAULT_PORTS),
                     "settings": dict(config_mod.DEFAULT_SETTINGS)},
    }
    r.data = data
    r.say("配置文件：" + cfg.config_path)
    r.say("端口映射：")
    for k in sorted(data["ports"]):
        r.say(f"  {k} = {data['ports'][k]}")
    r.say("设置：")
    for k in sorted(data["settings"]):
        r.say(f"  {k} = {data['settings'][k]!r}")
    return r


def _get_path(obj: dict, path: str, missing=KeyError):
    cur = obj
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            if missing is KeyError:
                raise KeyError(path)
            return missing
        cur = cur[p]
    return cur


def _coerce(raw: str):
    text = raw.strip()
    low = text.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "none", "~"):
        return None
    if text.startswith(("[", "{")):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    try:
        return int(text)
    except ValueError:
        return text


def cmd_config_get(a, r: Result) -> Result:
    cfg = c.new_config()
    if a.key in ("ports", "settings", ""):
        value = cfg.ports if a.key == "ports" else (
            cfg.settings if a.key == "settings" else {"ports": cfg.ports, "settings": cfg.settings})
        r.data = {"config_path": cfg.config_path, "key": a.key or "*", "value": value}
        r.say(json.dumps(value, ensure_ascii=False, indent=2))
        return r
    try:
        value = _get_path({"ports": cfg.ports, "settings": cfg.settings}, a.key)
    except KeyError:
        return r.fail("未知配置键：" + a.key,
                      available_ports=sorted(cfg.ports),
                      available_settings=sorted(cfg.settings))
    r.data = {"config_path": cfg.config_path, "key": a.key, "value": value}
    r.say(f"{a.key} = {value!r}")
    return r


def cmd_config_set(a, r: Result) -> Result:
    cfg = c.new_config()
    value = _coerce(a.value)
    parts = a.key.split(".")
    if parts[0] not in ("ports", "settings") or len(parts) != 2 or not parts[1]:
        return r.fail("只允许设置 ports.<版本名> 或 settings.<键名>：" + a.key)
    if parts[0] == "ports":
        if isinstance(value, bool):
            return r.fail("端口必须是整数：" + a.value)
        try:
            port = int(value)
        except (TypeError, ValueError):
            return r.fail("端口必须是整数：" + a.value)
        err = Config.validate_port(port)
        if err:
            return r.fail(err)
        name = parts[-1]
        other = next((k for k, v in cfg.ports.items() if v == port and k != name), None)
        if other:
            return r.fail(f"端口 {port} 已被 {other} 占用", conflict=other)
        if a.dry_run:
            r.data = {"dry_run": True, "key": a.key, "value": port,
                      "old": cfg.get_port(name)}
            r.say(f"[dry-run] 将设置 ports.{name} = {port}（原 {cfg.get_port(name)}）")
            return r
        old = cfg.get_port(name)
        cfg.set_port(name, port)
        r.data = {"key": a.key, "value": port, "old": old}
        r.say(f"已设置 ports.{name} = {port}（原 {old}）")
        from core.vhost_manager import VhostManager
        vm = VhostManager(cfg)
        hits = vm.entries_with_port(old) if old != port else []
        if hits:
            r.note(f"仍有 {len(hits)} 个站点引用旧端口 {old}，"
                   f"请执行：site sync-port --old {old} --new {port} --reload")
            r.data["vhosts_using_old_port"] = [e.file for e in hits]
        return r
    key = parts[-1]
    if key not in config_mod.DEFAULT_SETTINGS:
        return r.fail("未知设置键：" + key, available=sorted(config_mod.DEFAULT_SETTINGS))
    if key == "lang":
        from core.i18n import available_languages
        langs = available_languages()
        if value is not None and value not in langs:
            return r.fail(t("语言代码不合法：{code}", code=value),
                          available=sorted(langs))
    if a.dry_run:
        r.data = {"dry_run": True, "key": a.key, "value": value,
                  "old": cfg.get_setting(key)}
        r.say(f"[dry-run] 将设置 settings.{key} = {value!r}")
        return r
    old = cfg.get_setting(key)
    cfg.set_setting(key, value)
    r.data = {"key": a.key, "value": value, "old": old}
    r.say(f"已设置 settings.{key} = {value!r}（原 {old!r}）")
    if key in ("lang", "disabled_modules"):
        r.note("该设置需重启 Gearbox（GUI）后生效")
    return r


def cmd_overview_summary(a, r: Result) -> Result:
    cfg = c.new_config()
    from core.mysql_manager import MysqlManager
    from core.nginx_manager import NginxManager
    from core.redis_manager import RedisManager
    from core.vhost_manager import VhostManager
    nginx = NginxManager(cfg)
    php = _php_manager(cfg)
    redis = RedisManager(config=cfg) if modules.is_enabled("redis", cfg) else None
    mysql = MysqlManager(config=cfg) if modules.is_enabled("mysql", cfg) else None
    vhost = VhostManager(cfg)
    from core import overview
    ov = overview.build_overview(cfg, php, nginx, redis, mysql, vhost)
    r.data = ov.to_dict()
    r.say(t("总览摘要："))
    r.say("  Nginx: " + (t("运行") if ov.nginx.running else t("停止")))
    for s in ov.php:
        r.say("  PHP " + s.name + ": " + (t("运行") if s.running else t("停止")) +
              (f" ({s.detail})" if s.detail else ""))
    for s in ov.redis:
        r.say("  Redis " + s.name + ": " + (t("运行") if s.running else t("停止")))
    for s in ov.mysql:
        r.say("  MySQL " + s.name + ": " + (t("运行") if s.running else t("停止")))
    r.say(t("共 {n} 个站点", n=ov.site_count))
    r.say(t("告警 {n} 项", n=len(ov.alerts)))
    for al in ov.alerts:
        r.say("  - " + al)
    r.say(t("健康：{h}", h=ov.health))
    return r


# --------------------------------------------------------------------------- #
# monitor（轻量资源监控，F12；只读快照 Gearbox 管理进程的 CPU/内存）
# --------------------------------------------------------------------------- #
def cmd_monitor_snapshot(a, r: Result) -> Result:
    cfg = c.new_config()
    from core.mysql_manager import MysqlManager
    from core.nginx_manager import NginxManager
    from core.redis_manager import RedisManager
    nginx = NginxManager(cfg)
    php = _php_manager(cfg)
    redis = RedisManager(config=cfg) if modules.is_enabled("redis", cfg) else None
    mysql = MysqlManager(config=cfg) if modules.is_enabled("mysql", cfg) else None
    from core import resource_monitor
    data = resource_monitor.collect_service_metrics(
        cfg, php, nginx, redis, mysql)
    r.data = data
    r.say(t("资源占用快照（仅统计 Gearbox 管理的进程）："))
    for svc in data["services"]:
        if not svc["running"]:
            r.say(f"  {svc['name']}: {t('停止')}")
            continue
        rss = resource_monitor.format_rss(svc["rss_bytes"])
        cpu = f"{svc['cpu_percent']:.0f}%" if svc["cpu_percent"] >= 0 else t("未知")
        r.say(f"  {svc['name']}: {t('内存 {mem} · CPU {cpu}', mem=rss, cpu=cpu)}")
    tot = data["totals"]
    tot_rss = resource_monitor.format_rss(tot["rss_bytes"])
    tot_cpu = f"{tot['cpu_percent']:.0f}%" if tot["cpu_percent"] >= 0 else t("未知")
    r.say(t("合计：{n} 个运行中的服务 · 内存 {mem} · CPU {cpu}",
            n=tot["service_count"], mem=tot_rss, cpu=tot_cpu))
    return r


def _php_scope_arg(raw: str | None) -> tuple[str, list[str] | None]:
    """解析 services start-all 的 --php：策略名或逗号分隔的版本名。

    返回 (php_scope, php_names)：命中策略名时 names 为 None（custom 即
    「按 PHP 页勾选」，名单取自 settings.autostart_php_versions）；给出的是
    版本名（如 php82,php85）时 scope 回落 "all"、由 names 精确指定（未知版本名只告警）。
    """
    from core.service_group import PHP_SCOPES
    text = (raw or "").strip()
    if not text:
        return "all", None
    low = text.lower()
    if low in PHP_SCOPES:
        return low, None
    names = [p.strip() for p in text.split(",") if p.strip()]
    return ("all", names) if names else ("all", None)


def cmd_services_start(a, r: Result) -> Result:
    cfg = c.new_config()
    scope, names = _php_scope_arg(getattr(a, "php", None))
    group = _service_group(cfg)
    if a.dry_run:
        targets, skipped = group.php_targets(scope, names)
        r.data = {"dry_run": True, "action": "start_all", "php_scope": scope,
                  "php_names": [v.name for v in targets],
                  "php_skipped": [v.name for v in skipped]}
        r.say("[dry-run] 将按顺序启动 PHP → Redis → MySQL → Nginx")
        from core.service_group import scope_label
        r.say(f"PHP（{scope_label(scope)}）："
              + ("、".join(v.name for v in targets) or "（无）"))
        if skipped:
            r.say("跳过： " + "、".join(v.name for v in skipped))
        return r
    msg = group.start_all(php_scope=scope, php_names=names)
    r.data = {"action": "start_all", "php_scope": scope, "message": msg}
    r.say(msg)
    down = _services_still_down(cfg, scope, names)
    if down:
        return r.fail(msg, action="start_all", php_scope=scope, down=down)
    return r


def _services_still_down(cfg, scope, names) -> list[str]:
    """start-all 之后仍未运行的服务名。缺省安装的组件才检查。"""
    down: list[str] = []
    try:
        group = _service_group(cfg)
        targets, _skipped = group.php_targets(scope, names)
        for v in targets:
            running, _pid = group.php_mgr.get_status(v)
            if not running:
                down.append(v.name)
        if group.redis_mgr is not None:
            for inst in group.redis_mgr.refresh_instances():
                running, _pids = group.redis_mgr.get_status(inst)
                if not running:
                    down.append(inst.name)
        if group.mysql_mgr is not None:
            for inst in group.mysql_mgr.instances or []:
                running, _pids = group.mysql_mgr.get_status(inst)
                if not running:
                    down.append(getattr(inst, "name", "mysql"))
        ng = group.nginx_mgr
        if ng is not None and os.path.exists(getattr(ng, "exe", "") or ""):
            running, _pids = ng.get_status()
            if not running:
                down.append("nginx")
    except Exception:  # noqa: BLE001 —— 状态复核失败时不掩盖原始启动摘要
        return down
    return down


def cmd_services_systemd_status(a, r: Result) -> Result:
    cfg = c.new_config()
    from core import systemd_service
    if a.refresh:
        systemd_service.invalidate_cache()
    data = systemd_service.report(cfg)
    r.data = data
    lines = [t("后端：{b} · systemd 可用：{a}",
               b=data["backend"], a="yes" if data["systemd_available"] else "no")]
    for kind, info in data["units"].items():
        lines.append(t("  {kind}: {unit} · {state}",
                       kind=kind, unit=info.get("unit") or "—",
                       state=t("运行中") if info.get("active") else t("未运行")))
    r.say("\n".join(lines))
    return r


def cmd_services_stop(a, r: Result) -> Result:
    cfg = c.new_config()
    if a.dry_run:
        r.data = {"dry_run": True, "action": "stop_all"}
        r.say("[dry-run] 将停止 Nginx → MySQL → Redis → 各 PHP")
        return r
    msg = _service_group(cfg).stop_all()
    r.data = {"action": "stop_all", "message": msg}
    r.say(msg)
    return r


def cmd_update_check(a, r: Result) -> Result:
    updater = _updater()
    try:
        rel = updater.check_update()
    except Exception as e:  # noqa: BLE001 —— 网络类异常统一收敛
        return r.fail(f"检查更新失败：{e}")
    cur = version.version()
    newer = updater.is_newer_version(rel.version)
    r.data = {
        "current": cur,
        "latest": rel.version,
        "is_newer": newer,
        "tag": rel.tag,
        "page_url": rel.page_url,
        "published_at": rel.published_at,
        "notes": rel.notes,
        "platform": updater.platform_key(),
        "assets": {k: {"name": v.name, "size": v.size, "sha256": v.sha256,
                       "url": v.url} for k, v in rel.assets.items()},
    }
    r.say(f"当前 {cur} · 最新 {rel.version}（{'有更新' if newer else '已是最新'}）")
    r.say(rel.page_url)
    return r


def cmd_update_download(a, r: Result) -> Result:
    updater = _updater()
    try:
        rel = updater.check_update()
    except Exception as e:  # noqa: BLE001
        return r.fail(f"检查更新失败：{e}")
    if not updater.is_newer_version(rel.version):
        r.data = {"up_to_date": True, "current": version.version(),
                  "latest": rel.version}
        r.say(f"当前已是最新版本（{version.version()}）")
        return r
    if a.dry_run:
        asset = rel.assets.get(updater.platform_key())
        r.data = {"dry_run": True, "latest": rel.version,
                  "asset": ({"name": asset.name, "size": asset.size} if asset else None),
                  "dest_dir": updater.updates_dir()}
        r.say(f"[dry-run] 将下载 {asset.name if asset else '（无本平台资产）'} "
              f"到 {updater.updates_dir()}")
        return r
    progress = None
    if not _flag(a, "json", False):
        def progress(done, total):  # 进度写 stderr，保持 stdout 纯净
            pct = f"{done * 100 // total}%" if total else ""
            sys.stderr.write(f"\r下载中 {done}/{total} {pct}   ")
            sys.stderr.flush()
    try:
        path = updater.download(rel, on_progress=progress)
    except Exception as e:  # noqa: BLE001
        return r.fail(f"下载失败：{e}")
    if progress:
        sys.stderr.write("\n")
    r.data = {"path": path, "version": rel.version, "tag": rel.tag,
              "page_url": rel.page_url, "updates_dir": updater.updates_dir(),
              "auto_apply_supported": updater.supports_auto_update()}
    r.say("已下载：" + path)
    r.note("自动替换需以安装包形态运行；否则请手动安装该包")
    return r


def cmd_module_list(a, r: Result) -> Result:
    cfg = c.new_config()
    disabled = modules.disabled_modules(cfg)
    items = [{"key": m["key"], "name": m["name"], "required": m["required"],
              "enabled": m["key"] not in disabled} for m in modules.MODULES]
    r.data = {"disabled": disabled, "modules": items}
    for i in items:
        state = "启用" if i["enabled"] else "停用"
        r.say(f"  {'✓' if i['enabled'] else '✗'} {i['key']:8s} {i['name']}"
              + ("（刚需）" if i["required"] else f"  [{state}]"))
    return r


def cmd_module_set(a, r: Result, enable: bool) -> Result:
    cfg = c.new_config()
    keys = [k.strip() for k in a.keys if k.strip()]
    if not keys:
        return r.fail("请提供至少一个模块 key")
    known = {m["key"] for m in modules.MODULES}
    unknown = [k for k in keys if k not in known]
    if unknown:
        return r.fail("未知模块 key：" + "、".join(unknown), available=sorted(known))
    required = [k for k in keys if k in modules.REQUIRED_KEYS]
    if required and not enable:
        return r.fail("刚需模块不可停用：" + "、".join(required))
    cur = set(modules.disabled_modules(cfg))
    new = (cur - set(keys)) if enable else (cur | set(keys))
    if a.dry_run:
        r.data = {"dry_run": True, "disabled": sorted(new)}
        r.say("[dry-run] 禁用列表将变为：" + json.dumps(sorted(new), ensure_ascii=False))
        return r
    modules.set_disabled(cfg, sorted(new))
    r.data = {"disabled": modules.disabled_modules(cfg)}
    r.say("已更新禁用列表：" + json.dumps(r.data["disabled"], ensure_ascii=False))
    r.note("模块开关需重启 Gearbox（GUI）后生效")
    return r


def cmd_module_enable(a, r: Result) -> Result:
    return cmd_module_set(a, r, True)


def cmd_module_disable(a, r: Result) -> Result:
    return cmd_module_set(a, r, False)


def cmd_schema(a, r: Result) -> Result:
    parser = c.get_root_parser()
    r.data = {
        "cli": "phpvm",
        "entry": "python3 cli.py <group> <action> [options]",
        "app_version": version.version(),
        "python": sys.version.split()[0],
        "conventions": {
            "json": "加 --json：stdout 只输出一个 {\"ok\",\"command\",\"data\",\"warnings\"} 文档",
            "exit_codes": {"0": "成功", "1": "业务失败（ok=false）",
                           "2": "参数用法错误", "130": "被中断"},
            "non_interactive": "永不弹窗/等待输入；写 hosts 可能触发系统授权框（需 --hosts）",
            "safety": "写操作支持 --dry-run；删除需 --yes；Redis 高危命令需 --force",
            "recommended_flow": ["schema --json", "env --json",
                                 "site create ... --dry-run", "site create ..."],
        },
        "commands": _describe_parser(parser) if parser else {},
    }
    r.say(json.dumps(r.data, ensure_ascii=False, indent=2))
    return r


def register_entry(sub) -> None:
    # version / env / schema
    _leaf(sub, "version", cmd_version, "version", "输出版本与环境路径信息")
    _leaf(sub, "env", cmd_env, "env", "输出全部服务快照（nginx / PHP / Redis / MySQL）")
    _leaf(sub, "schema", cmd_schema, "schema", "输出全部命令的自描述契约（供 AI 读取）")

    # config
    g = sub.add_parser("config", help="配置读写（config.json）", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "list", cmd_config_list, "config.list", "列出全部端口映射与设置")
    p = _leaf(gs, "get", cmd_config_get, "config.get", "读取配置键（ports.<name> / settings.<key>）")
    p.add_argument("key", help="配置键，如 ports.php82 / settings.lang；ports / settings 取整体")
    p = _leaf(gs, "set", cmd_config_set, "config.set", "写入配置键")
    p.add_argument("key", help="配置键，如 ports.php82 / settings.check_update_on_start")
    p.add_argument("value", help="新值（true/false/null/整数/JSON 数组/字符串）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")


def register_status(sub) -> None:
    # overview（首页总览仪表盘，只读快照）
    g = sub.add_parser("overview", help="首页总览仪表盘（只读快照）", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "summary", cmd_overview_summary, "overview.summary",
          "输出环境总览快照（服务状态 / 站点告警 / 健康级别）")

    # monitor（轻量资源监控，F12；只读快照，不引 psutil）
    g = sub.add_parser("monitor", help="轻量资源监控（CPU / 内存，仅 Gearbox 管理进程）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "snapshot", cmd_monitor_snapshot, "monitor.snapshot",
          "输出各服务（Nginx / PHP / Redis / MySQL）的 CPU 与内存占用快照")


def register_services(sub) -> None:
    # services
    g = sub.add_parser("services", help="整套服务编排", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "start-all", cmd_services_start, "services.start-all",
              "按序启动 PHP → Redis → MySQL → Nginx")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p.add_argument("--php", metavar="SCOPE|NAMES", default=None,
                   help="PHP 启动范围：newest（仅最新）/ used（站点引用+最新）"
                        "/ active（跟随 cmd 生效版本）/ custom（按 PHP 页勾选）"
                        "/ all（全部，默认），"
                        "或逗号分隔的版本名（如 php82,php85）")
    p = _leaf(gs, "systemd-status", cmd_services_systemd_status,
              "services.systemd-status", "查看 systemd 后端与各服务单元状态（只读）")
    p.add_argument("--refresh", action="store_true", help="重新探测单元名（清缓存）")
    p = _leaf(gs, "stop-all", cmd_services_stop, "services.stop-all", "停止全部服务")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")

    # update
    g = sub.add_parser("update", help="软件更新", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "check", cmd_update_check, "update.check", "检查 GitHub Releases 最新版本")
    p = _leaf(gs, "download", cmd_update_download, "update.download",
              "下载本平台安装包（SHA-256 校验）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")


def register_module(sub) -> None:
    # module
    g = sub.add_parser("module", help="功能模块开关", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "list", cmd_module_list, "module.list", "列出模块与启用状态")
    p = _leaf(gs, "enable", cmd_module_enable, "module.enable", "启用模块")
    p.add_argument("keys", nargs="+", help="模块 key：redis/mysql/sqlite/log")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "disable", cmd_module_disable, "module.disable", "停用模块（重启 GUI 生效）")
    p.add_argument("keys", nargs="+", help="模块 key：redis/mysql/sqlite/log")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")


