# -*- coding: utf-8 -*-
"""PHP 版本与推荐调优命令：php / tune。"""
import os

from core.config import Config, WNRP_ROOT
from core.health_monitor import HealthMonitor
from core.i18n import t
from core.php_extension import (
    apply_extensions,
    debian_extension_message,
    debian_mods_dir,
    list_local_extensions,
    read_enabled_exts,
)
from . import common as c
from .common import (
    COMMON,
    Result,
    _leaf,
    _nginx,
    _php_dict,
    _php_manager,
    _php_target,
    _pick_php,
)


def cmd_php_list(a, r: Result) -> Result:
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=not a.no_status, fast=not a.precise)
    r.data = {"count": len(pm.versions), "versions": [_php_dict(v) for v in pm.versions]}
    if not pm.versions:
        r.note(f"未扫描到 PHP 版本（环境根：{WNRP_ROOT}）")
    for v in pm.versions:
        mark = "●" if v.running else ("!" if v.error else "○")
        r.say(f"{mark} {v.name} · PHP {v.display or '?'} · "
              f"端口 {v.port}" + (f" · PID {v.pid}" if v.pid else ""))
        if v.error:
            r.say(f"    ⚠ {t('运行依赖异常：{err}', err=v.error)}")
        r.say(f"    目录 {v.dir}")
        r.say(f"    ini  {v.ini or '（未使用独立配置）'}")
    return r


def cmd_php_changelog(a, r: Result) -> Result:
    """只读：查询 php.net 官方更新日志，回答「升级到某版本会带来什么」。"""
    from core import php_changelog
    series = str(a.series or "").strip()
    parts = series.split(".")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return r.fail("--series 必须形如 8.4（主版本.次版本）：" + series)
    try:
        releases = php_changelog.fetch_major(int(parts[0]))
    except Exception as e:  # noqa: BLE001 —— 联网 / 解析失败：给出官方页链接兜底
        return r.fail(f"获取更新日志失败：{type(e).__name__}: {e}",
                      url=php_changelog.CHANGELOG_URL.format(major=int(parts[0])))
    latest = (php_changelog.core_version(a.to_version)
              or php_changelog.latest_in_series(releases, series))
    if not latest or latest not in releases:
        known = sorted((v for v in releases if v.startswith(series + ".")),
                       key=php_changelog.version_key)
        return r.fail(f"官方日志里没有 PHP {latest or series} 的记录", available=known)
    base = php_changelog.core_version(a.from_version)
    if base and base not in releases:
        r.note(f"日志里没有 {base}，按其版本号比较取其后的全部版本")
    notes = php_changelog.select_notes(releases, series, base, latest,
                                       max_versions=a.limit)
    info = php_changelog.summarize(notes)
    r.data = {
        "series": series, "from": base, "to": latest, **info,
        "url": php_changelog.changelog_url(latest),
        "releases": [php_changelog.notes_to_dict(n) for n in notes],
    }
    head = f"PHP {base} → {latest}" if base and base != latest else f"PHP {latest}"
    r.say(f"{head} · {info['versions']} 个版本 · {info['items']} 条变更"
          f" · {info['security']} 条安全相关（CVE/GHSA）")
    if not a.summary:
        for kind, text in php_changelog.view_lines(notes):
            if kind == php_changelog.LINE_VERSION:
                r.say("")
                r.say(text)
            elif kind == php_changelog.LINE_COMPONENT:
                r.say(f"  [{text}]")
            else:
                r.say(f"    - {text}")
    r.say("")
    r.say(f"官方完整日志：{php_changelog.changelog_url(latest)}")
    return r


def cmd_php_status(a, r: Result) -> Result:
    pm, v = _php_target(a, r)
    if v is None:
        return r
    r.data = _php_dict(v)
    mark = "●" if v.running else ("!" if v.error else "○")
    r.say(f"{mark} {v.name} · PHP {v.display or '?'} · 端口 {v.port}"
          + (f" · PID {v.pid}" if v.pid else ""))
    if v.error:
        r.say(t("运行依赖异常：{err}", err=v.error))
    return r


def _php_batch(a, r: Result, action: str) -> Result:
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=True, fast=True)
    if (a.name or "").lower() == "all":
        targets = list(pm.versions)
    else:
        v = _pick_php(pm, a.name, r)
        if v is None:
            return r
        targets = [v]
    if not targets:
        return r.fail("未扫描到任何 PHP 版本，无法操作")
    results = []
    ok_all = True
    done: list[str] = []
    for v in targets:
        try:
            msg = getattr(pm, action)(v)
        except Exception as e:  # noqa: BLE001 —— 单版本失败不影响其它版本
            ok_all = False
            results.append({"name": v.name, "ok": False, "message": str(e)})
        else:
            done.append(v.name)
            results.append({"name": v.name, "ok": True, "message": msg})
    # 与 GUI 一致：停止后解除崩溃自愈看护，否则守护进程会把它们重新拉起
    from core.service_group import sync_crash_watch
    sync_crash_watch(done, action != "stop")
    r.ok = ok_all
    r.data = {"action": action, "results": results}
    for item in results:
        r.say(f"{'✓' if item['ok'] else '✗'} {item['name']}：{item['message']}")
    return r


def cmd_php_start(a, r: Result) -> Result:
    return _php_batch(a, r, "start")


def cmd_php_stop(a, r: Result) -> Result:
    return _php_batch(a, r, "stop")


def cmd_php_restart(a, r: Result) -> Result:
    return _php_batch(a, r, "restart")


def cmd_php_port(a, r: Result) -> Result:
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=True)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    old = cfg.get_port(v.name)
    if a.set is None:
        r.data = {"name": v.name, "port": old, "running": bool(v.running)}
        r.say(f"{v.name} 端口 = {old}")
        return r
    try:
        new = int(a.set)
    except (TypeError, ValueError):
        return r.fail("新端口必须是整数：" + str(a.set))
    err = Config.validate_port(new)
    if err:
        return r.fail(err)
    conflict = next((k for k, p in cfg.ports.items() if p == new and k != v.name), None)
    if conflict:
        return r.fail(f"端口 {new} 已被 {conflict} 占用", conflict=conflict)
    from core.vhost_manager import VhostManager
    vm = VhostManager(cfg)
    hits = vm.entries_with_port(old) if old != new else []
    if a.dry_run:
        r.data = {"dry_run": True, "name": v.name, "old_port": old, "new_port": new,
                  "vhosts_to_sync": [e.file for e in hits]}
        r.say(f"[dry-run] 将把 {v.name} 端口 {old} → {new}"
              + (f"，需同步 {len(hits)} 个站点配置" if hits else ""))
        return r
    cfg.set_port(v.name, new)
    v.port = new
    r.data = {"name": v.name, "old_port": old, "new_port": new,
              "vhosts_using_old_port": [e.file for e in hits]}
    r.say(f"已把 {v.name} 端口 {old} → {new}")
    if hits:
        r.note(f"仍有 {len(hits)} 个站点引用旧端口 {old}；"
               f"执行 site sync-port --old {old} --new {new} --reload 一键同步")
    if v.running:
        r.note("端口已改但进程仍在旧端口运行，需重启该版本：php restart " + v.name)
    return r


def cmd_php_ini(a, r: Result) -> Result:
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    if not v.ini:
        return r.fail(f"{v.name} 未使用独立配置文件（将读取 PHP 编译默认配置）")
    keys = pm.read_key_ini(v)
    if a.key:
        if a.key not in keys:
            return r.fail(f"配置中未找到键：{a.key}", available=sorted(keys))
        r.data = {"name": v.name, "ini": v.ini, "key": a.key, "value": keys[a.key]}
        r.say(f"{a.key} = {keys[a.key]}")
        return r
    data = {"name": v.name, "ini": v.ini, "keys": keys}
    try:
        data["extensions"] = sorted(read_enabled_exts(v.ini))
    except OSError:
        data["extensions"] = []
    if a.all:
        data["raw"] = pm.read_ini(v)
    r.data = data
    r.say(f"{v.name} 配置：{v.ini}")
    for k in sorted(keys):
        r.say(f"  {k} = {keys[k]}")
    if data["extensions"]:
        r.say("已启用扩展：" + "、".join(data["extensions"]))
    return r


def cmd_php_check(a, r: Result) -> Result:
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    res = HealthMonitor().self_check(v)
    r.data = {"name": v.name, "ok": res["ok"], "ini": res["ini"],
              "version": res["version"], "checks": res["checks"]}
    r.ok = bool(res["ok"])
    if not res["ok"]:
        r.data["error"] = "自检未通过"
    r.say(f"{v.name}（PHP {res['version']}）自检：{'通过' if res['ok'] else '存在问题'}")
    for item in res["checks"]:
        r.say(f"  {'✓' if item['ok'] else '✗'} {item['name']}：{item['detail']}")
    return r


def cmd_php_ext_list(a, r: Result) -> Result:
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    infos = list_local_extensions(v.dir, v.ini)
    debian = bool(debian_mods_dir(v.ini))
    ext_dir = debian_mods_dir(v.ini) if debian else os.path.join(v.dir, "ext")
    data = {"name": v.name, "ext_dir": ext_dir,
            "count": len(infos),
            "extensions": [{"key": i.key, "file": i.dll, "enabled": bool(i.enabled),
                            "desc": i.desc} for i in infos]}
    r.data = data
    if not infos:
        r.note(f"未在 {data['ext_dir']} 发现扩展文件"
               "（Homebrew / Linux 安装的 PHP 扩展通常编译进主程序或由包管理器提供）")
    for i in infos:
        r.say(f"  {'●' if i.enabled else '○'} {i.key}" + (f"  {i.desc}" if i.desc else ""))
    return r


def cmd_php_ext_set(a, r: Result) -> Result:
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    if not v.ini:
        return r.fail(f"{v.name} 未使用独立配置文件，无法修改扩展")
    enable = {s.strip() for s in (a.enable or "").split(",") if s.strip()}
    disable = {s.strip() for s in (a.disable or "").split(",") if s.strip()}
    if not enable and not disable:
        return r.fail("请用 --enable / --disable 指定扩展（逗号分隔）")
    if enable & disable:
        return r.fail("同一扩展不能同时启用与禁用：" + "、".join(sorted(enable & disable)))
    if debian_mods_dir(v.ini):
        msg = debian_extension_message(v.ini)
        if a.dry_run:
            r.data = {"dry_run": True, "ini": v.ini, "enable": sorted(enable),
                      "disable": sorted(disable), "debian_mods": True}
            r.say("[dry-run] " + msg)
            r.note(msg)
            return r
        return r.fail(msg, ini=v.ini)
    if a.dry_run:
        r.data = {"dry_run": True, "ini": v.ini, "enable": sorted(enable),
                  "disable": sorted(disable)}
        r.say(f"[dry-run] 将在 {v.ini} 启用 {sorted(enable)} / 禁用 {sorted(disable)}")
        return r
    try:
        count, msg = apply_extensions(v.ini, enable, disable)
    except OSError as e:
        return r.fail(f"写入 ini 失败：{e}", ini=v.ini)
    r.data = {"ini": v.ini, "changed": count, "message": msg,
              "enable": sorted(enable), "disable": sorted(disable)}
    r.say(f"已修改 {v.ini}（{count} 处）：{msg}")
    r.note("需重启该 PHP 版本后生效：php restart " + v.name)
    return r


# --------------------------------------------------------------------------- #
# Xdebug 调试开关
# --------------------------------------------------------------------------- #
def cmd_php_xdebug_status(a, r: Result) -> Result:
    from core import xdebug
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    info = xdebug.status(v)
    r.data = {"name": v.name, **info}
    r.say(f"{v.name} Xdebug：{'已开启' if info['enabled'] else '未开启'}"
          f"（扩展{'已安装' if info['installed'] else '未安装'}）")
    r.say(f"  配置文件：{info['ini'] or '（无）'}")
    if info["enabled"]:
        r.say(f"  端口 {info['port']} · mode={info['mode'] or '-'} · "
              f"host={info['client_host'] or '-'} · idekey={info['idekey'] or '-'}")
    return r


def cmd_php_xdebug_enable(a, r: Result) -> Result:
    from core import xdebug
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    port = int(a.port or xdebug.DEFAULT_PORT)
    if not 1 <= port <= 65535:
        return r.fail("调试端口必须在 1-65535 之间", port=port)
    changes = {
        "zend_extension": xdebug._ext_value(v),
        "xdebug.mode": "debug",
        "xdebug.start_with_request": "yes",
        "xdebug.client_port": str(port),
        "xdebug.client_host": xdebug.DEFAULT_HOST,
        "xdebug.idekey": xdebug.DEFAULT_IDEKEY,
    }
    if a.dry_run:
        r.data = {"dry_run": True, "name": v.name, "ini": v.ini, "port": port,
                  "changes": changes}
        r.say(f"[dry-run] 将在 {v.ini} 写入 Xdebug 加载行与调试指令：")
        for k, val in changes.items():
            r.say(f"  {k} = {val}")
        return r
    ok, msg, backup = xdebug.enable(v, port=port)
    if not ok:
        return r.fail(msg, name=v.name, ini=v.ini)
    r.data = {"name": v.name, "ini": v.ini, "port": port, "backup": backup,
              "message": msg}
    r.say(msg)
    r.note("需重启该 PHP 版本后生效：php restart " + v.name)
    return r


def cmd_php_xdebug_disable(a, r: Result) -> Result:
    from core import xdebug
    cfg = c.new_config()
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.name, r)
    if v is None:
        return r
    if a.dry_run:
        r.data = {"dry_run": True, "name": v.name, "ini": v.ini,
                  "action": "注释 Xdebug 加载行"}
        r.say(f"[dry-run] 将注释 {v.ini} 中的 Xdebug 加载行")
        return r
    ok, msg, backup = xdebug.disable(v)
    if not ok:
        return r.fail(msg, name=v.name, ini=v.ini)
    r.data = {"name": v.name, "ini": v.ini, "backup": backup, "message": msg}
    r.say(msg)
    r.note("需重启该 PHP 版本后生效：php restart " + v.name)
    return r


def _tune_target(a, r: Result):
    """解析 tune 命令的目标文件与建议项；失败返回 None（r 已带错误信息）。"""
    from core import tuning

    profile = tuning.detect_machine()
    r.data["machine"] = {"cpu": profile.cpu, "mem_gb": profile.mem_gb,
                         "platform": profile.platform, "tier": profile.tier}
    if a.target == "php":
        cfg = c.new_config()
        pm = _php_manager(cfg, refresh=True)
        name = getattr(a, "name", "") or ""
        v = pm.versions[0] if (not name and len(pm.versions) == 1) else _pick_php(pm, name, r)
        if v is None:
            return None
        if not v.ini:
            r.fail(f"{v.name} 未使用独立配置文件，无法给出建议")
            return None
        items = tuning.php_suggestions(v.ini, profile, v.display)
        r.data.update(target="php", name=v.name, file=v.ini, notes=tuning.php_notes())
        return v.ini, items
    ng = _nginx()
    if not os.path.exists(ng.main_conf):
        r.fail("未找到 nginx 主配置：" + ng.main_conf, main_conf=ng.main_conf)
        return None
    with open(ng.main_conf, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    items = tuning.nginx_suggestions(text, profile)
    r.data.update(target="nginx", file=ng.main_conf, notes=tuning.nginx_notes(profile))
    return ng.main_conf, items


def cmd_tune_suggest(a, r: Result) -> Result:
    got = _tune_target(a, r)
    if got is None:
        return r
    path, items = got
    only = {s.strip() for s in (getattr(a, "only", "") or "").split(",") if s.strip()}
    if only:
        items = [i for i in items if i.key in only]
    r.data["items"] = [i.to_dict() for i in items]
    r.say(f"{path}：{len(items)} 项建议"
          + (f"（按 --only 过滤：{', '.join(sorted(only))}）" if only else ""))
    for i in items:
        r.say(f"  {i.key}: {i.current or '（未设置）'} → {i.value}")
    if not items:
        r.note("当前配置已符合开发环境推荐值")
    return r


def cmd_tune_apply(a, r: Result) -> Result:
    from core import tuning

    got = _tune_target(a, r)
    if got is None:
        return r
    path, items = got
    wanted = {s.strip() for s in (getattr(a, "items", "") or "").split(",") if s.strip()}
    if wanted:
        unknown = sorted(wanted - {i.key for i in items})
        if unknown:
            return r.fail("以下配置项不在建议列表中：" + "、".join(unknown),
                          available=[i.key for i in items])
        chosen = [i for i in items if i.key in wanted]
    else:
        chosen = list(items)
    if not chosen:
        r.data["applied"] = []
        r.say("没有需要应用的建议项（当前配置已符合推荐值）")
        return r
    if a.dry_run:
        r.data.update(dry_run=True, file=path,
                      items=[{"key": i.key, "from": i.current, "to": i.value} for i in chosen])
        r.say(f"[dry-run] 将在 {path} 写入 {len(chosen)} 项：")
        for i in chosen:
            r.say(f"  {i.key}: {i.current or '（未设置）'} → {i.value}")
        return r
    if a.target == "php":
        res = tuning.apply_php(path, chosen)
    else:
        res = tuning.apply_nginx(path, chosen, verify=True, reload=a.reload)
    r.data.update({k: v for k, v in res.items() if k != "items"})
    r.data["applied"] = res.get("items", [])
    if res.get("rolled_back") or res.get("ok") is False:
        return r.fail(res.get("error") or "写入失败", file=path)
    r.say(f"已写入 {res.get('changed', 0)} 项：{path}")
    r.say("备份：" + str(res.get("backup", "")))
    if a.target == "php":
        r.note("需重启该 PHP 版本后生效：php restart " + str(r.data.get("name", "")))
    elif not a.reload:
        r.note("配置已写入，执行 nginx reload 生效")
    return r


def register_php(sub) -> None:
    # php
    g = sub.add_parser("php", help="PHP 版本管理", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "list", cmd_php_list, "php.list", "列出所有 PHP 版本与运行状态")
    p.add_argument("--no-status", action="store_true", help="不探测运行状态（更快）")
    p.add_argument("--precise", action="store_true", help="精确状态判定（校验进程命令行，较慢）")
    p = _leaf(gs, "changelog", cmd_php_changelog, "php.changelog",
              "查询 php.net 官方更新日志（只读联网；--from 已装版本 → --to 目标版本的累计变更）")
    p.add_argument("--series", required=True, help="版本系列，如 8.4")
    p.add_argument("--from", dest="from_version", metavar="VERSION",
                   help="已装版本（不含）；省略则只看目标版本本身的变更")
    p.add_argument("--to", dest="to_version", metavar="VERSION",
                   help="目标版本（含）；省略取该系列日志里的最新版")
    # 与 core.php_changelog.MAX_VERSIONS 一致；注册 parser 时不导入该模块
    p.add_argument("--limit", type=int, default=40,
                   help="最多展示的版本数（默认 40，新到旧）")
    p.add_argument("--summary", action="store_true", help="只输出统计，不逐条列出（文本模式）")
    p = _leaf(gs, "status", cmd_php_status, "php.status", "查看单个版本状态")
    p.add_argument("name", help="版本名，如 php82 / 8.2 / 82")
    for act, fn, hlp in (("start", cmd_php_start, "启动版本（name 可为 all）"),
                         ("stop", cmd_php_stop, "停止版本（name 可为 all）"),
                         ("restart", cmd_php_restart, "重启版本（name 可为 all）")):
        p = _leaf(gs, act, fn, f"php.{act}", hlp)
        p.add_argument("name", help="版本名，或 all 表示全部版本")
    p = _leaf(gs, "port", cmd_php_port, "php.port", "查看或修改 FastCGI 端口")
    p.add_argument("name", help="版本名")
    p.add_argument("--set", metavar="PORT", help="设置为新端口（1-65535，不可与其它版本重复）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "ini", cmd_php_ini, "php.ini", "读取关键配置 / 已启用扩展")
    p.add_argument("name", help="版本名")
    p.add_argument("--key", help="只读取指定配置键")
    p.add_argument("--all", action="store_true", help="附带输出 ini 全文")
    p = _leaf(gs, "check", cmd_php_check, "php.check", "版本自检（版本/扩展/配置加载）")
    p.add_argument("name", help="版本名")
    p = _leaf(gs, "ext-list", cmd_php_ext_list, "php.ext-list", "列出本地扩展与启用状态")
    p.add_argument("name", help="版本名")
    p = _leaf(gs, "ext-set", cmd_php_ext_set, "php.ext-set", "启用 / 禁用扩展（写 ini，自动备份）")
    p.add_argument("name", help="版本名")
    p.add_argument("--enable", metavar="A,B", help="要启用的扩展（逗号分隔）")
    p.add_argument("--disable", metavar="A,B", help="要禁用的扩展（逗号分隔）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "xdebug-status", cmd_php_xdebug_status, "php.xdebug-status",
              "查看 Xdebug 调试状态（是否已装 / 已开启 / 端口）")
    p.add_argument("name", help="版本名")
    p = _leaf(gs, "xdebug-enable", cmd_php_xdebug_enable, "php.xdebug-enable",
              "开启 Xdebug 调试（写 ini：加载行 + 调试指令，自动备份并自检）")
    p.add_argument("name", help="版本名")
    # 与 core.xdebug.DEFAULT_PORT 一致；注册 parser 时不导入该模块
    p.add_argument("--port", type=int, default=9003,
                   help="调试端口（默认 9003）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "xdebug-disable", cmd_php_xdebug_disable, "php.xdebug-disable",
              "关闭 Xdebug 调试（注释加载行，调试指令保留）")
    p.add_argument("name", help="版本名")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")


def register_tune(sub) -> None:
    # tune
    g = sub.add_parser("tune", help="开发环境配置推荐（PHP / Nginx）", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "suggest", cmd_tune_suggest, "tune.suggest",
              "按本机硬件列出开发环境推荐值（只读，不写文件）")
    p.add_argument("--target", choices=["php", "nginx"], required=True,
                   help="目标：php / nginx")
    p.add_argument("--name", help="PHP 版本名（--target php；省略时若只有一个版本则用它）")
    p.add_argument("--only", help="只看指定项（逗号分隔键名）")
    p = _leaf(gs, "apply", cmd_tune_apply, "tune.apply",
              "写入建议项（自动备份 .bak；nginx 写入后跑 nginx -t，失败自动还原）")
    p.add_argument("--target", choices=["php", "nginx"], required=True,
                   help="目标：php / nginx")
    p.add_argument("--name", help="PHP 版本名（--target php）")
    p.add_argument("--items", help="要写入的键名（逗号分隔）；省略表示全部建议")
    p.add_argument("--reload", action="store_true",
                   help="（--target nginx）写入成功后平滑重载")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")

