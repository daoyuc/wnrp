# -*- coding: utf-8 -*-
"""插件管理与只读诊断插件命令：plugin / keymouse / launcher / insights / health / ports / errors / certs / repos / front / pwa / workers / spa。"""
import sys

from core import modules, plugins
from core.i18n import t
from . import common as c
from .common import COMMON, Result, _leaf, human_size


def _access_insights():
    from core.plugins.access_insights import aggregate
    return aggregate


def cmd_insights_files(a, r: Result) -> Result:
    access_insights = _access_insights()
    files = access_insights.access_logs()
    r.data = {"dir": access_insights.logs_dir(), "files": files}
    if not files:
        r.say(t("未找到 nginx access 日志"))
        return r
    r.say(t("可分析的 access 日志："))
    for it in files:
        r.say(f"  {it['name']}  ({human_size(it['size'])})  ->  {it['path']}")
    return r


def cmd_insights_report(a, r: Result) -> Result:
    access_insights = _access_insights()
    rep = access_insights.report(a.file or "", lines=a.lines, top=a.top)
    if not rep.get("ok"):
        if rep.get("error") == "not_found":
            return r.fail(t("未找到该 access 日志：{name}", name=a.file),
                          available=rep.get("available") or [])
        return r.fail(t("未找到 nginx access 日志（目录：{dir}）",
                        dir=rep.get("dir") or ""))
    r.data = {k: v for k, v in rep.items() if k != "ok"}

    errors = r.data.get("errors") or []
    if a.errors:
        r.say(t("错误请求（最近 {n} 条）：", n=len(errors)))
        for e in errors:
            r.say(f"  {e['time']}  {e['status']}  {e['method']} {e['path']}")
        return r

    r.say(t("报告文件：{file}", file=r.data["file"]))
    r.say(t("读取 {read} 行，解析 {parsed} 行（跳过 {skipped}）",
            read=r.data["read"], parsed=r.data["parsed"],
            skipped=r.data["skipped"]))
    r.say(t("请求 {n} · 独立 IP {ips} · 5xx 占比 {rate}",
            n=r.data["requests"], ips=r.data["unique_ips"],
            rate=f'{r.data["error_rate"]:.1f}%'))
    if r.data["status_codes"]:
        r.say(t("状态码：") + "  " + "  ".join(
            f'{it["code"]}×{it["count"]} ({it["pct"]:.1f}%)'
            for it in r.data["status_codes"]))
    if r.data["methods"]:
        r.say(t("方法：") + "  " + "  ".join(
            f'{it["method"]}×{it["count"]}' for it in r.data["methods"]))
    if r.data["top_paths"]:
        r.say(t("热门路径："))
        for i, it in enumerate(r.data["top_paths"], 1):
            r.say(f"  {i:>2}. {it['path']}  ×{it['count']}  ({it['pct']:.1f}%)")
    if r.data["top_ips"]:
        r.say(t("Top IP："))
        for i, it in enumerate(r.data["top_ips"], 1):
            r.say(f"  {i:>2}. {it['ip']}  ×{it['count']}  ({it['pct']:.1f}%)")
    r.say(t("按小时分布：") + "  " + " ".join(
        str(it["count"]) for it in r.data["hourly"]))
    if errors:
        r.say(t("错误请求（最近 {n} 条）：", n=len(errors)))
        for e in errors:
            r.say(f"  {e['time']}  {e['status']}  {e['method']} {e['path']}")
    return r


# --------------------------------------------------------------------------- #
# health（站点巡检：只读 HTTP(S) 探测 nginx vhost 域名）
# --------------------------------------------------------------------------- #
def _site_health():
    from core.plugins.site_health import probe

    return probe


def cmd_health_sites(a, r: Result) -> Result:
    probe = _site_health()
    items = probe.sites(c.new_config())
    r.data = {"total": len(items), "sites": items}
    if not items:
        r.say(t("没有可探测的站点（nginx vhost 里没有 server_name）"))
        return r
    r.say(t("可巡检站点 {n} 个：", n=len(items)))
    for it in items:
        php = f"  [{it['php_version']}]" if it.get("php_version") else ""
        r.say(f"  {it['domain']}{php}")
    return r


def cmd_health_probe(a, r: Result) -> Result:
    probe = _site_health()
    data = probe.report(c.new_config(), scheme=a.scheme, timeout=a.timeout,
                        only=getattr(a, "domain", "") or "",
                        limit=getattr(a, "limit", 0) or 0)
    r.data = data
    if not data["total"]:
        r.say(t("没有匹配的站点（检查 --domain 过滤）"))
        return r
    r.say(t("巡检 {n} 个站点：正常 {up} · 异常 {warn} · 不可用 {down}",
            n=data["total"], up=data["up"], warn=data["warn"],
            down=data["down"]))
    avg = data.get("avg_ms")
    r.say(t("平均耗时：{ms}", ms="—" if avg is None else f"{avg} ms"))
    for it in data["sites"]:
        status = "—" if it.get("status") is None else str(it["status"])
        if it.get("error"):
            note = t(probe.ERROR_MESSAGES.get(it["error"], "网络错误"))
        else:
            note = str(it.get("location") or "")
        size = int(it.get("bytes") or 0)
        r.say(f"  {it['domain']:<28}{status:>5}  {it['ms']:>6} ms  "
              f"{size:>7} B  {note}")
    if data["down"]:
        r.note(t("有 {n} 个站点不可用，先确认 nginx 与对应 PHP 版本已启动",
                 n=data["down"]))
    return r


# --------------------------------------------------------------------------- #
# ports（端口占用：只读 netstat / lsof，不杀进程）
# --------------------------------------------------------------------------- #
def _port_scan():
    from core.plugins.port_scan import scan

    return scan


def cmd_ports_list(a, r: Result) -> Result:
    scan = _port_scan()
    data = scan.report(only=getattr(a, "only", "") or "",
                       kind=getattr(a, "kind", "") or "",
                       limit=getattr(a, "limit", 0) or 0)
    r.data = data
    if data.get("error"):
        return r.fail(t(scan.ERROR_MESSAGES.get(data["error"], "端口查询失败")))
    if not data["total"]:
        r.say(t("没有匹配的端口（检查 --only / --kind 过滤）"))
        return r
    r.say(t("监听端口 {ports} 个（{n} 条进程记录）：WNMP 服务 {svc} · "
            "其他 {other} · 端口冲突 {conflict}",
            ports=data["ports"], n=data["total"], svc=data["services"],
            other=data["other"], conflict=len(data["conflicts"])))
    for it in data["items"]:
        proc = it.get("process") or "—"
        kind = t(scan.KIND_MESSAGES.get(it.get("kind"), "其他程序"))
        r.say(f"  {it['port']:>5}  {proc:<20} {it.get('pid') or '—':>7}  "
              f"{kind:<8}  {it.get('addr') or '—'}")
    if data["conflicts"]:
        r.note(t("同端口被多个进程监听：{ports}",
                 ports=", ".join(str(p) for p in data["conflicts"])))
    return r


# --------------------------------------------------------------------------- #
# errors（PHP 错误日志：只读尾部，按级别与消息聚合）
# --------------------------------------------------------------------------- #
def _php_errors():
    from core.plugins.php_errors import aggregate

    return aggregate


def cmd_errors_report(a, r: Result) -> Result:
    agg = _php_errors()
    data = agg.report(c.new_config(), only=getattr(a, "only", "") or "",
                      level=getattr(a, "level", "") or "",
                      top=getattr(a, "top", agg.DEFAULT_TOP) or agg.DEFAULT_TOP,
                      limit=getattr(a, "limit", agg.DEFAULT_LIMIT)
                      or agg.DEFAULT_LIMIT)
    r.data = data
    if data.get("error") == "no_source":
        # 没有 PHP 目录 / 站点日志是正常状态（例如纯静态站），不算失败
        r.note(t(agg.ERROR_MESSAGES["no_source"]))
        return r
    if data.get("error"):
        return r.fail(t(agg.ERROR_MESSAGES.get(data["error"], "读取失败")))
    counts = data.get("counts") or {}
    r.say(t("扫描 {files} 个日志文件 · {entries} 条错误 · {lines} 行已读",
            files=data["files"], entries=data["entries"], lines=data["lines"]))
    for it in data["top"]:
        r.say(f"  [{t(agg.LEVEL_MESSAGES.get(it['level'], '其他'))}] "
              f"x{it['count']}  {it['last']}  ({it['source']})")
        r.say(f"       {it['message']}")
    if counts.get("warning"):
        r.note(t("另有 {n} 条警告", n=counts["warning"]))
    return r


# --------------------------------------------------------------------------- #
# certs（站点证书到期：只读 vhost + openssl，不续期）
# --------------------------------------------------------------------------- #
def _cert_watch():
    from core.plugins.cert_watch import watch

    return watch


def cmd_certs_list(a, r: Result) -> Result:
    watch = _cert_watch()
    data = watch.report(c.new_config(), only=getattr(a, "only", "") or "",
                        within=getattr(a, "within", 0) or 0)
    r.data = data
    if data.get("error") == "no_cert":
        r.note(t(watch.ERROR_MESSAGES["no_cert"]))
        return r
    if data.get("error"):
        return r.fail(t(watch.ERROR_MESSAGES.get(data["error"], "读取失败")))
    r.say(t("{n} 张证书 · 已过期 {expired} · 30 天内到期 {warn}",
            n=data["total"], expired=data["expired"],
            warn=int(data.get("warn") or 0) + int(data.get("critical") or 0)))
    for it in data["items"]:
        r.say(f"  {it['site']:<22} {it['not_after_text']}  "
              f"{t('{days} 天', days=it['days_left']):<8} "
              f"{t(watch.LEVEL_MESSAGES.get(it['level'], '正常')):<12} "
              f"{it['path']}")
    return r


def cmd_certs_renew(a, r: Result) -> Result:
    """续签 Gearbox 托管目录内的本地证书（mkcert/openssl），不碰 ACME / 系统库。"""
    from core import cert_manager

    domain = (getattr(a, "domain", "") or "").strip()
    if not domain:
        return r.fail(t("请指定要续签的域名"))
    if not getattr(a, "yes", False) and not getattr(a, "dry_run", False):
        return r.fail(t("续签会覆盖现有证书，请加 --yes 确认（或 --dry-run 预览）"))
    res = cert_manager.renew_site_cert(
        domain, force=True, dry_run=bool(getattr(a, "dry_run", False)))
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    return r


# --------------------------------------------------------------------------- #
# repos（Git 工作区：只读 status / log，不 fetch / pull / 提交）
# --------------------------------------------------------------------------- #
def _git_repos():
    from core.plugins.git_status import repos
    return repos


def cmd_repos_list(a, r: Result) -> Result:
    repos = _git_repos()
    data = repos.report(c.new_config(), only=getattr(a, "only", "") or "",
                        limit=getattr(a, "limit", 0) or 0,
                        timeout=getattr(a, "timeout", repos.DEFAULT_TIMEOUT))
    r.data = data
    if not data["git"]:
        r.note(t(repos.ERROR_MESSAGES["no_git"]))
    if not data["total"]:
        r.say(t("没有匹配的项目（检查 --only 过滤）"))
        return r
    r.say(t("项目 {n} 个：仓库 {repos} · 未提交 {dirty} · 待推送 {ahead} · "
            "待拉取 {behind}",
            n=data["total"], repos=data["repos"], dirty=data["dirty"],
            ahead=data["ahead"], behind=data["behind"]))
    for it in data["items"]:
        name = it.get("name") or ""
        if it.get("error"):
            r.say(f"  {name}  —  {t(repos.ERROR_MESSAGES.get(it['error'], '查询失败'))}")
            continue
        branch = it.get("branch") or "—"
        if not it.get("upstream"):
            branch = t("{branch}（无上游）", branch=branch)
        r.say(f"  {name}  [{branch}]  "
              f"{t(repos.STATE_MESSAGES.get(it.get('status'), '查询失败'))}  "
              f"↑{int(it.get('ahead') or 0)} ↓{int(it.get('behind') or 0)}  "
              f"{it.get('last_time') or '—'}  {it.get('last_subject') or ''}")
    if data["ahead"]:
        r.note(t("有 {n} 个项目存在未推送提交", n=data["ahead"]))
    return r


def cmd_repos_show(a, r: Result) -> Result:
    repos = _git_repos()
    data = repos.report(c.new_config())
    row = repos.find(data.get("items") or [], a.name)
    if row is None:
        return r.fail(t("未找到项目：{name}", name=a.name))
    r.data = row
    r.say(t("项目：{name}", name=row.get("name") or ""))
    r.say(t("路径：{path}", path=row.get("root") or ""))
    if row.get("error"):
        r.say(t("状态：{state}", state=t(
            repos.ERROR_MESSAGES.get(row["error"], "查询失败"))))
        return r
    upstream = row.get("upstream") or ""
    branch = row.get("branch") or "—"
    r.say(t("分支：{branch}", branch=branch + (
        t("（上游 {up}）", up=upstream) if upstream else t("（无上游）"))))
    r.say(t("状态：{state}", state=t(
        repos.STATE_MESSAGES.get(row.get("status"), "查询失败"))))
    r.say(t("改动：暂存 {staged} · 修改 {modified} · 未跟踪 {untracked} · 冲突 {conflict}",
            staged=row.get("staged") or 0, modified=row.get("modified") or 0,
            untracked=row.get("untracked") or 0, conflict=row.get("conflict") or 0))
    r.say(t("领先 / 落后：↑{ahead} ↓{behind}",
            ahead=row.get("ahead") or 0, behind=row.get("behind") or 0))
    if row.get("last_hash"):
        r.say(t("最后提交：{time}  {hash}  {subject}",
                time=row.get("last_time") or "—", hash=row["last_hash"],
                subject=row.get("last_subject") or ""))
    changes = list(row.get("changes") or [])
    if changes:
        limit = max(0, int(getattr(a, "files", 20) or 0))
        shown = changes[:limit] if limit else []
        r.say(t("变更文件（{n}）：", n=len(changes)))
        for path in shown:
            r.say("  " + path)
        if limit and len(changes) > limit:
            r.say(t("  …另有 {n} 个未显示", n=len(changes) - limit))
    return r


def _launcher_modules():
    """延迟导入：CLI 启动时不加载插件实现（停用后也不加载其代码）。"""
    from core.plugins.project_launcher import commands, projects
    return projects, commands


def _launcher_editor():
    from core.plugins.project_launcher import editor
    return editor


def _launcher_projects(a):
    projects_mod, _ = _launcher_modules()
    return projects_mod.scan(c.new_config(), www_dir=getattr(a, "www", "") or "")


def _launcher_pick(a, r: Result):
    projects_mod, _ = _launcher_modules()
    found = _launcher_projects(a)
    project = projects_mod.find(found, a.project)
    if project is None:
        r.fail(t("未找到项目：{name}", name=a.project),
               available=[p.name for p in found])
        return None
    return project


def cmd_launcher_list(a, r: Result) -> Result:
    projects_mod, _ = _launcher_modules()
    found = _launcher_projects(a)
    recent = projects_mod.recent_keys(c.new_config())
    found = projects_mod.arrange(found, getattr(a, "sort", "name") or "name",
                                 False, recent)
    if getattr(a, "limit", 0):
        found = found[:a.limit]
    r.data = {"projects": [p.as_dict() for p in found], "count": len(found),
              "www_dir": projects_mod.resolve_www_dir(c.new_config()),
              "recent": recent}
    r.say(t("共 {n} 个项目", n=len(found)))
    for p in found:
        r.say(f"  {p.name}  {p.root}" + (f"  [{p.php}]" if p.php else "")
              + ("  " + " ".join(p.urls) if p.urls else ""))
    return r


def cmd_launcher_set_www(a, r: Result) -> Result:
    projects_mod, _ = _launcher_modules()
    target = "" if getattr(a, "reset", False) else str(a.dir or "")
    path = target or projects_mod.default_www_dir()
    if a.dry_run:
        r.data = {"dry_run": True, "www_dir": path}
        r.say("[dry-run] " + t("将把扫描目录设为：{path}", path=path))
        return r
    saved, err = projects_mod.set_www_dir(c.new_config(), target)
    if err:
        return r.fail(err)
    r.data = {"www_dir": saved}
    r.say(t("已将扫描目录设为：{path}", path=saved))
    return r


def cmd_launcher_set_editor(a, r: Result) -> Result:
    editor_mod = _launcher_editor()
    text = "" if getattr(a, "reset", False) else str(a.command_text or "")
    if a.dry_run:
        r.data = {"dry_run": True, "editor": text}
        r.say("[dry-run] " + t("将把编辑器命令设为：{cmd}", cmd=text or "—"))
        return r
    saved, err = editor_mod.set_template(c.new_config(), text)
    if err:
        return r.fail(err)
    r.data = {"editor": saved}
    r.say(t("已将编辑器命令设为：{cmd}", cmd=saved or "—"))
    return r


def cmd_launcher_editor(a, r: Result) -> Result:
    editor_mod = _launcher_editor()
    project = _launcher_pick(a, r)
    if project is None:
        return r
    result = editor_mod.open_project(project, c.new_config(),
                                     getattr(a, "editor", "") or "",
                                     dry_run=bool(a.dry_run))
    r.data = result
    if not result.get("ok"):
        return r.fail(result.get("error", ""))
    if a.dry_run:
        r.say("[dry-run] " + t("将用编辑器打开：{name}", name=project.name))
    else:
        r.say(t("已用编辑器打开：{name}", name=project.name))
    return r


def cmd_launcher_commands(a, r: Result) -> Result:
    _, launcher_cmds = _launcher_modules()
    project = _launcher_pick(a, r)
    if project is None:
        return r
    items = launcher_cmds.for_project(c.new_config(), project)
    r.data = {"project": project.as_dict(),
              "commands": [{**c, "label": t(c["label"])} for c in items]}
    r.say(t("项目 {name} 可用命令：", name=project.name))
    for c in items:
        r.say(f"  {c['id']:20s} {c['command']}")
    return r


def cmd_launcher_add(a, r: Result) -> Result:
    _, launcher_cmds = _launcher_modules()
    root = ""
    if a.project:
        project = _launcher_pick(a, r)
        if project is None:
            return r
        root = project.root
    if a.dry_run:
        r.data = {"dry_run": True, "label": a.label,
                  "command_text": a.command_text, "project": root}
        r.say("[dry-run] " + t("将添加自定义命令"))
        return r
    entry, err = launcher_cmds.add_custom(c.new_config(), a.label, a.command_text, root)
    if err:
        return r.fail(err)
    r.data = entry
    r.say(t("已添加命令：{name}", name=entry["label"]))
    return r


def cmd_launcher_remove(a, r: Result) -> Result:
    _, launcher_cmds = _launcher_modules()
    if a.dry_run:
        r.data = {"dry_run": True, "id": a.id}
        r.say("[dry-run] " + t("将删除自定义命令"))
        return r
    if not a.yes:
        return r.fail(t("删除需要 --yes"))
    if not launcher_cmds.remove_custom(c.new_config(), a.id):
        return r.fail(t("未找到自定义命令：{id}", id=a.id))
    r.data = {"id": a.id, "removed": True}
    r.say(t("已删除命令"))
    return r


def cmd_launcher_open(a, r: Result) -> Result:
    _, launcher_cmds = _launcher_modules()
    project = _launcher_pick(a, r)
    if project is None:
        return r
    result = launcher_cmds.launch(c.new_config(), project, a.id,
                                  dry_run=bool(a.dry_run))
    r.data = result
    if not result.get("ok"):
        return r.fail(result.get("error", ""))
    if a.dry_run:
        r.say("[dry-run] " + t("将打开终端并运行：{cmd}",
                               cmd=result["command"]))
    else:
        r.say(t("已打开终端：{cmd}", cmd=result["command"]))
    return r


def cmd_launcher_browse(a, r: Result) -> Result:
    _, launcher_cmds = _launcher_modules()
    project = _launcher_pick(a, r)
    if project is None:
        return r
    result = launcher_cmds.open_site(project, getattr(a, "url", "") or "",
                                     dry_run=bool(a.dry_run))
    r.data = result
    if not result.get("ok"):
        return r.fail(result.get("error", ""),
                      available=result.get("available", []))
    if a.dry_run:
        r.say("[dry-run] " + t("将打开浏览器：{url}", url=result["url"]))
    else:
        r.say(t("已打开站点：{url}", url=result["url"]))
    return r


_KM_RANGES = ("today", "week", "month", "year", "all")


def _plugin_dict(spec) -> dict:
    return {
        "key": spec.key,
        "name": spec.name,
        "required": bool(spec.required),
        "description": spec.description,
        "platforms": list(spec.platforms),
        "has_panel": bool(spec.panel),
        "has_daemon": bool(spec.daemon_script),
        "default_settings": dict(spec.default_settings or {}),
    }


def _plugin_spec(key: str, r: Result):
    spec = plugins.get(key)
    if spec is None:
        r.fail("未找到插件：" + str(key),
               available=[s.key for s in plugins.discover()])
        return None
    return spec


def cmd_plugin_list(a, r: Result) -> Result:
    cfg = c.new_config()
    items = []
    for spec in plugins.discover():
        item = _plugin_dict(spec)
        item["enabled"] = modules.is_enabled(spec.key, cfg)
        item["supported"] = spec.platform_supported(sys.platform)
        items.append(item)
    r.data = {"count": len(items), "plugins": items}
    for item in items:
        mark = "●" if item["enabled"] else "○"
        extra = "" if item["supported"] else t("（当前平台不支持）")
        r.say(f"{mark} {item['key']} · {t(item['name'])}{extra}")
    return r


def cmd_plugin_status(a, r: Result) -> Result:
    cfg = c.new_config()
    spec = _plugin_spec(a.key, r)
    if spec is None:
        return r
    data = _plugin_dict(spec)
    data["enabled"] = modules.is_enabled(spec.key, cfg)
    data["supported"] = spec.platform_supported(sys.platform)
    if spec.key == "keymouse":
        from core.plugins.keymouse import status

        data["status"] = status(cfg)
    r.data = data
    r.say(f"{spec.key} · {t(spec.name)} · "
          + (t("已启用") if data["enabled"] else t("已停用")))
    if "status" in data:
        st = data["status"]
        r.say(t("后台：{state}", state=t("运行中") if st.get("running")
                else t("未运行"))
              + (f" · PID {st.get('pid')}" if st.get("pid") else ""))
    return r


def _plugin_toggle(a, r: Result, enable: bool) -> Result:
    cfg = c.new_config()
    spec = _plugin_spec(a.key, r)
    if spec is None:
        return r
    if spec.required and not enable:
        return r.fail(t("{name} 是刚需模块，不能停用", name=t(spec.name)))
    disabled = modules.disabled_modules(cfg)
    if enable:
        disabled = [k for k in disabled if k != spec.key]
    elif spec.key not in disabled:
        disabled.append(spec.key)
    action = t("启用") if enable else t("停用")
    if a.dry_run:
        r.data = {"dry_run": True, "key": spec.key, "enabled": enable}
        r.say(t("[dry-run] 将{action}插件 {key}", action=action, key=spec.key))
        return r
    modules.set_disabled(cfg, disabled)
    r.data = {"key": spec.key, "enabled": enable, "restart_required": True}
    r.say(t("插件 {key} 已{action}，重启 Gearbox 后生效", key=spec.key, action=action))
    return r


def cmd_plugin_enable(a, r: Result) -> Result:
    return _plugin_toggle(a, r, True)


def cmd_plugin_disable(a, r: Result) -> Result:
    return _plugin_toggle(a, r, False)


def _keymouse():
    from core.plugins.keymouse import stats

    return stats


def cmd_keymouse_status(a, r: Result) -> Result:
    from core.plugins.keymouse import status

    data = status(c.new_config())
    r.data = data
    r.say(t("平台支持：{v}", v=t("是") if data.get("supported") else t("否")))
    if data.get("supported"):
        r.say(t("后台：{state}", state=t("运行中") if data.get("running")
                else t("未运行"))
              + (f" · PID {data.get('pid')}" if data.get("pid") else "")
              + (t(" · 已暂停") if data.get("paused") else ""))
        perm = data.get("permission") or {}
        if perm.get("required"):
            granted = bool(perm.get("granted"))
            label = t("已授权") if granted else t("未授权")
            if data.get("running") and not granted:
                label = t("未授权") + "（" + t("后台：{state}", state=t("运行中")) + "）"
            r.say(t("输入监控授权：{v}", v=label))
    r.say(t("开机自启：{v}", v=t("是") if data.get("autostart") else t("否")))
    db = data.get("db") or {}
    r.say(t("统计库：{path}（{size} 字节）", path=db.get("path", ""),
            size=db.get("size", 0)))
    return r


def cmd_keymouse_summary(a, r: Result) -> Result:
    stats = _keymouse()
    data = stats.summary(a.range, top=a.top)
    r.data = data
    r.say(stats.report_text(data))
    return r


def cmd_keymouse_export(a, r: Result) -> Result:
    stats = _keymouse()
    if a.dry_run:
        data = stats.summary(a.range, top=a.top)
        r.data = {"dry_run": True, "out": a.out, "range": data["range"],
                  "total_presses": data["total_presses"]}
        r.say(t("[dry-run] 将把 {range} 的统计导出到 {out}",
                range=data["label"], out=a.out))
        return r
    res = stats.export_csv(a.range, a.out, top=a.top)
    if not res.get("ok"):
        return r.fail(str(res.get("message") or "导出失败"))
    r.data = {"path": res["path"], "rows": res["rows"]}
    r.say(t("已导出 {rows} 行到 {path}", rows=res["rows"], path=res["path"]))
    return r


def _keymouse_pause(a, r: Result, paused: bool) -> Result:
    from core.plugins.keymouse import set_paused, supported

    if not supported():
        return r.fail(t("当前平台不支持键盘采集（仅 Windows / macOS）"))
    if a.dry_run:
        r.data = {"dry_run": True, "paused": paused}
        r.say(t("[dry-run] 将{action}键盘采集",
                action=t("暂停") if paused else t("恢复")))
        return r
    state = set_paused(paused)
    r.data = {"paused": state}
    r.say(t("已暂停键盘采集") if state else t("已恢复键盘采集"))
    return r


def cmd_keymouse_pause(a, r: Result) -> Result:
    return _keymouse_pause(a, r, True)


def cmd_keymouse_resume(a, r: Result) -> Result:
    return _keymouse_pause(a, r, False)


def cmd_keymouse_clear(a, r: Result) -> Result:
    from core.plugins.keymouse import store

    if not a.yes:
        return r.fail("清空统计需要 --yes 明确确认")
    if a.dry_run:
        r.data = {"dry_run": True, "action": "clear"}
        r.say("[dry-run] 将删除全部键鼠统计记录")
        return r
    writer = store.Writer()
    try:
        writer.clear()
    finally:
        writer.close()
    r.data = {"cleared": True}
    r.say(t("已清空键鼠统计记录"))
    return r


def cmd_keymouse_daemon(a, r: Result) -> Result:
    from core.plugins.keymouse import daemon, supported

    action = getattr(a, "daemon_action", None)
    if action not in ("start", "stop", "status"):
        return r.fail("请指定子命令：start / stop / status")
    if action == "status":
        r.data = {"running": daemon.is_running(), "pid": daemon.lock_pid(),
                  "supported": supported(),
                  "log": daemon.log_path()}
        r.say(t("后台：{state}", state=t("运行中") if r.data["running"]
                else t("未运行")))
        return r
    if not supported():
        return r.fail(t("当前平台不支持键盘采集（仅 Windows / macOS）"))
    if action == "start":
        if a.dry_run:
            r.data = {"dry_run": True, "action": "start"}
            r.say("[dry-run] 将启动键鼠记录后台进程")
            return r
        ok, msg = daemon.spawn()
    elif action == "stop":
        if a.dry_run:
            r.data = {"dry_run": True, "action": "stop"}
            r.say("[dry-run] 将停止键鼠记录后台进程")
            return r
        ok, msg = daemon.stop()
    r.data = {"running": daemon.is_running(), "pid": daemon.lock_pid(),
              "message": msg}
    if not ok:
        return r.fail(msg)
    r.say(msg)
    return r


# --------------------------------------------------------------------------- #
# front / pwa / workers / spa（只读开发态检查，不启动进程、不改配置）
# --------------------------------------------------------------------------- #
def cmd_front_report(a, r: Result) -> Result:
    from core.plugins.front_dev import scan

    data = scan.report(c.new_config(), only=getattr(a, "domain", "") or "")
    r.data = data
    if not data["total"]:
        r.say(t("没有匹配的站点（检查 --domain 过滤）"))
        return r
    r.say(t("前端开发态 {n} 个站点：热更新 {hot} · 需处理 {issues}",
            n=data["total"], hot=data["vite_dev"], issues=data["issues"]))
    for it in data["sites"]:
        live = " livewire" if it.get("livewire") else ""
        labels = {
            "vite_dev": t("Vite 热更新"),
            "vite_stale": t("hot 文件残留"),
            "built": t("已构建"),
            "missing_assets": t("缺少前端产物"),
            "no_vite": t("未使用 Vite"),
            "static": t("静态站点"),
        }
        r.say(f"  {it['domain']:<28}{labels.get(it['mode'], it['mode'])}{live}")
    return r


def cmd_pwa_report(a, r: Result) -> Result:
    from core.plugins.pwa_ready import scan

    data = scan.report(c.new_config(), only=getattr(a, "domain", "") or "",
                       scheme=getattr(a, "scheme", "http") or "http",
                       timeout=getattr(a, "timeout", 2.0) or 2.0)
    r.data = data
    if not data["total"]:
        r.say(t("没有发现带 manifest 或 Service Worker 的站点"))
        return r
    r.say(t("PWA 检查 {n} 个站点：就绪 {ready} · 需处理 {issues}",
            n=data["total"], ready=data["ready"], issues=data["issues"]))
    for it in data["sites"]:
        notes = ",".join(it.get("issues") or []) or "ok"
        r.say(f"  {it['domain']:<28}{notes}")
    return r


def cmd_workers_list(a, r: Result) -> Result:
    from core.plugins.laravel_workers import scan

    data = scan.report(c.new_config())
    r.data = data
    if not data["total"]:
        r.say(t("没有发现带 artisan 的 Laravel 站点"))
        return r
    r.say(t("Laravel 项目 {n} 个：有进程 {running} · 进程总数 {processes}",
            n=data["total"], running=data["running"],
            processes=data["processes"]))
    for it in data["sites"]:
        r.say(f"  {it['domain']:<28}queue {it['queue']}  schedule {it['schedule']}")
    for it in data.get("unmatched") or []:
        r.note(t("未匹配到站点的进程：{pid} {kind}",
                 pid=it.get("pid"), kind=it.get("kind")))
    return r


def cmd_spa_report(a, r: Result) -> Result:
    from core.plugins.spa_pair import scan

    data = scan.report(c.new_config(), only=getattr(a, "domain", "") or "")
    r.data = data
    if not data["total"]:
        r.say(t("没有发现 SPA 站点"))
        return r
    r.say(t("SPA 配对 {n} 个站点：已配对 {paired} · 需处理 {issues}",
            n=data["total"], paired=data["paired"], issues=data["issues"]))
    for it in data["sites"]:
        notes = ",".join(it.get("issues") or []) or "ok"
        backend = it.get("backend") or "—"
        r.say(f"  {it['domain']:<28}{backend:<24}{notes}")
    return r


def register_observe(sub) -> None:
    # insights（nginx access.log 聚合，只读）
    g = sub.add_parser("insights", help="访问日志聚合（只读解析 nginx access.log）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "files", cmd_insights_files, "insights.files",
          "列出可分析的 nginx access 日志")
    _p = _leaf(gs, "report", cmd_insights_report, "insights.report",
               "聚合统计 access.log（状态码 / 热门路径 / 错误请求）")
    _p.add_argument("--file", default="", help="日志文件名（默认 access.log）")
    _p.add_argument("--lines", type=int, default=20000,
                    help="统计尾部行数（默认 20000）")
    _p.add_argument("--top", type=int, default=10, help="Top N（默认 10）")
    _p.add_argument("--errors", action="store_true",
                    help="只输出错误请求（4xx / 5xx）")

    # health（站点巡检：只读 HTTP(S) 探测 vhost 域名，不跟随重定向）
    g = sub.add_parser("health", help="站点巡检（只读 HTTP(S) 探测 vhost 域名）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "sites", cmd_health_sites, "health.sites",
          "列出可巡检的站点域名（不发起请求）")
    _p = _leaf(gs, "probe", cmd_health_probe, "health.probe",
               "探测站点可用性（状态码 / 耗时 / 证书剩余天数）")
    _p.add_argument("--domain", default="", help="按域名子串过滤")
    _p.add_argument("--scheme", choices=("http", "https"), default="http",
                    help="探测协议（默认 http）")
    _p.add_argument("--timeout", type=float, default=2.0,
                    help="单站点超时秒数（默认 2）")
    _p.add_argument("--limit", type=int, default=0,
                    help="最多探测多少个站点（默认全部）")

    # ports（端口占用：只读 netstat / lsof，不杀进程）
    g = sub.add_parser("ports", help="端口占用（只读 netstat / lsof）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _p = _leaf(gs, "list", cmd_ports_list, "ports.list",
               "列出本机 TCP 监听端口与占用进程")
    _p.add_argument("--only", default="", help="按端口号 / 进程名 / 地址子串过滤")
    _p.add_argument("--kind", default="",
                    choices=("nginx", "php", "redis", "mysql", "other"),
                    help="按归属过滤")
    _p.add_argument("--limit", type=int, default=0,
                    help="最多列出多少条（默认全部）")

    # errors（PHP 错误日志：只读尾部，按级别与消息聚合）
    g = sub.add_parser("errors", help="PHP 错误日志（只读尾部）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _p = _leaf(gs, "report", cmd_errors_report, "errors.report",
               "聚合各 PHP 版本与站点日志里的错误")
    _p.add_argument("--level", default="",
                    choices=("fatal", "error", "warning", "notice",
                             "deprecated", "other"),
                    help="只看某一级别")
    _p.add_argument("--only", default="", help="按日志路径子串过滤")
    _p.add_argument("--top", type=int, default=10, help="最多列出多少条聚合项")
    _p.add_argument("--limit", type=int, default=200,
                    help="最近错误保留条数（默认 200）")

    # certs（到期只读 + 托管证书续签）
    g = sub.add_parser("certs", help="站点证书：到期查询（只读）与托管证书续签",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _p = _leaf(gs, "list", cmd_certs_list, "certs.list",
               "按剩余天数列出各站点 SSL 证书（只读，不续期）")
    _p.add_argument("--within", type=int, default=0,
                    help="只看剩余天数不超过 N 天的证书（含已过期）")
    _p.add_argument("--only", default="", help="按站点名 / 证书路径子串过滤")
    _p = _leaf(gs, "renew", cmd_certs_renew, "certs.renew",
               "续签 Gearbox 托管目录内的本地证书（mkcert/openssl，需 --yes）")
    _p.add_argument("domain", help="证书对应的域名")
    _p.add_argument("--yes", action="store_true", help="确认覆盖现有证书")
    _p.add_argument("--dry-run", action="store_true", help="只报告将续签哪份证书")

    # repos（Git 工作区：只读 status / log）
    g = sub.add_parser("repos", help="Git 工作区（只读 status / log）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _p = _leaf(gs, "list", cmd_repos_list, "repos.list",
               "汇总各项目的分支 / 未提交 / 领先落后")
    _p.add_argument("--only", default="", help="按项目名或路径子串过滤")
    _p.add_argument("--limit", type=int, default=0,
                    help="最多查询多少个项目（默认全部）")
    # 与 core.plugins.git_status.repos.DEFAULT_TIMEOUT 一致
    _p.add_argument("--timeout", type=float, default=6.0,
                    help="单仓库超时秒数（默认 6）")
    _p = _leaf(gs, "show", cmd_repos_show, "repos.show",
               "查看单个项目的详情与变更文件")
    _p.add_argument("name", help="项目名（或路径）")
    _p.add_argument("--files", type=int, default=20,
                    help="最多列出多少个变更文件（默认 20，0 = 不列）")

    # front（前端开发态：只读 hot / 构建清单 / 本机端口）
    g = sub.add_parser("front", help="前端开发态（只读 Vite / 构建产物）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _p = _leaf(gs, "report", cmd_front_report, "front.report",
               "检查站点当前走 Vite 热更新还是已构建产物")
    _p.add_argument("--domain", default="", help="按域名或项目路径子串过滤")

    # pwa（PWA 就绪：manifest / SW / 缓存头）
    g = sub.add_parser("pwa", help="PWA 就绪（只读 manifest 与 Service Worker）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _p = _leaf(gs, "report", cmd_pwa_report, "pwa.report",
               "检查站点的 manifest、Service Worker 与缓存策略")
    _p.add_argument("--domain", default="", help="按域名子串过滤")
    _p.add_argument("--scheme", choices=("http", "https"), default="http",
                    help="探测协议（默认 http）")
    _p.add_argument("--timeout", type=float, default=2.0,
                    help="单次探测超时秒数（默认 2）")

    # workers（Laravel 队列 / 调度：只读进程快照）
    g = sub.add_parser("workers", help="Laravel 队列（只读进程列表）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "list", cmd_workers_list, "workers.list",
          "列出 Laravel 项目对应的 queue / schedule 进程")

    # spa（SPA 与 API 配对：只读 vhost）
    g = sub.add_parser("spa", help="SPA 接口配对（只读 vhost 与站点目录）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _p = _leaf(gs, "report", cmd_spa_report, "spa.report",
               "检查 SPA 站点是否把 /api 反代到对应后端")
    _p.add_argument("--domain", default="", help="按域名子串过滤")


def register_manage(sub) -> None:
    # plugin（内置插件）
    g = sub.add_parser("plugin", help="内置插件管理", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "list", cmd_plugin_list, "plugin.list", "列出插件与启用状态")
    p = _leaf(gs, "status", cmd_plugin_status, "plugin.status", "插件详情")
    p.add_argument("key", help="插件 key（如 keymouse）")
    for act, fn, hlp in (("enable", cmd_plugin_enable, "启用插件"),
                         ("disable", cmd_plugin_disable, "停用插件")):
        p = _leaf(gs, act, fn, f"plugin.{act}", hlp)
        p.add_argument("key", help="插件 key")
        p.add_argument("--dry-run", action="store_true", help="只报告将做什么")

    # keymouse（键鼠统计插件）
    g = sub.add_parser("keymouse", help="键鼠统计插件", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "status", cmd_keymouse_status, "keymouse.status",
          "采集状态与统计库概况")
    p = _leaf(gs, "summary", cmd_keymouse_summary, "keymouse.summary",
              "按范围汇总（今日 / 本周 / 本月 / 本年 / 全部）")
    p.add_argument("--range", choices=list(_KM_RANGES), default="today",
                   help="时间范围（默认 today）")
    p.add_argument("--top", type=int, default=10, help="键位排名条数（默认 10）")
    p = _leaf(gs, "export", cmd_keymouse_export, "keymouse.export",
              "导出 CSV 报告")
    p.add_argument("--range", choices=list(_KM_RANGES), default="today",
                   help="时间范围（默认 today）")
    p.add_argument("--out", required=True, help="导出的 CSV 路径")
    p.add_argument("--top", type=int, default=10, help="键位排名条数（默认 10）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    for act, fn, hlp in (("pause", cmd_keymouse_pause, "暂停键盘采集"),
                         ("resume", cmd_keymouse_resume, "恢复键盘采集")):
        p = _leaf(gs, act, fn, f"keymouse.{act}", hlp)
        p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "clear", cmd_keymouse_clear, "keymouse.clear",
              "清空全部统计记录（需 --yes）")
    p.add_argument("--yes", action="store_true", help="确认删除（必填）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = gs.add_parser("daemon", help="后台记录进程", parents=[COMMON])
    ds = p.add_subparsers(dest="daemon_action", metavar="<action>")
    for act, hlp in (("start", "启动后台记录"), ("stop", "停止后台记录"),
                     ("status", "查看后台状态")):
        q = ds.add_parser(act, help=hlp, parents=[COMMON])
        q.set_defaults(func=cmd_keymouse_daemon,
                       command=f"keymouse.daemon.{act}", daemon_action=act)
        q.add_argument("--dry-run", action="store_true", help="只报告将做什么")

    # launcher（项目启动器插件）
    g = sub.add_parser("launcher",
                       help="项目启动器（列出项目 / 打开站点 / 一键终端）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "list", cmd_launcher_list, "launcher.list",
              "列出本地项目（www 目录 + vhost root 去重）")
    p.add_argument("--www", help="覆盖 www 根目录")
    p.add_argument("--sort", choices=["name", "php", "domains", "recent"],
                   default="name", help="排序方式（recent = 最近使用优先）")
    p.add_argument("--limit", type=int, default=0, help="只输出前 N 个")
    p = _leaf(gs, "set-www", cmd_launcher_set_www, "launcher.set-www",
              "把扫描根目录持久化到插件设置")
    p.add_argument("--dir", help="项目扫描目录（绝对路径）")
    p.add_argument("--reset", action="store_true",
                   help="恢复默认（<Gearbox>/www）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "set-editor", cmd_launcher_set_editor, "launcher.set-editor",
              "设置打开项目用的编辑器命令（留空恢复自动探测）")
    # dest 必须避开 command：_leaf 用 set_defaults(command=...) 记录命令 id
    p.add_argument("--command", dest="command_text", help="如 code {path}")
    p.add_argument("--reset", action="store_true", help="恢复自动探测")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "editor", cmd_launcher_editor, "launcher.editor",
              "用编辑器 / IDE 打开项目目录")
    p.add_argument("--project", required=True, help="项目名或路径")
    p.add_argument("--editor", help="临时指定编辑器命令（不落盘）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "commands", cmd_launcher_commands, "launcher.commands",
              "列出某项目可用命令")
    p.add_argument("--project", required=True, help="项目名或路径")
    p = _leaf(gs, "add", cmd_launcher_add, "launcher.add",
              "添加自定义命令（不会自动执行）")
    p.add_argument("--label", required=True, help="显示名称")
    # dest 必须避开 command：_leaf 用 set_defaults(command="launcher.add") 记录命令 id
    p.add_argument("--command", dest="command_text", required=True,
                   help="命令文本")
    p.add_argument("--project", help="仅对某项目可见（项目名或路径）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "remove", cmd_launcher_remove, "launcher.remove",
              "删除自定义命令（需 --yes）")
    p.add_argument("--id", required=True, help="命令 id")
    p.add_argument("--yes", action="store_true", help="确认删除（必填）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "browse", cmd_launcher_browse, "launcher.browse",
              "在浏览器打开项目站点（URL 只来自 vhost 配置）")
    p.add_argument("--project", required=True, help="项目名或路径")
    p.add_argument("--url", help="指定站点 URL（见 launcher list 的 urls）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "open", cmd_launcher_open, "launcher.open",
              "在终端打开项目并运行指定命令")
    p.add_argument("--project", required=True, help="项目名或路径")
    p.add_argument("--id", required=True, help="命令 id（见 launcher commands）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")

    register_netsim(sub)
    register_guard(sub)


def _guard_fail(r: Result, result: dict) -> Result:
    return r.fail(str(result.get("error") or t("操作失败")))


def cmd_guard_scan(a, r: Result) -> Result:
    from core import site_guard
    data = site_guard.scan(c.new_config(), site=a.site or "")
    r.data = data
    r.say(t("扫描完成 · {n} 个可疑文件", n=len(data.get("findings") or [])))
    for item in data.get("findings") or []:
        r.say(f"{item.get('level')}  {item.get('rule')}  {item.get('path')}  {item.get('sha256')}")
    if data.get("truncated"):
        r.note(t("未扫完"))
    return r


def cmd_guard_quarantine(a, r: Result) -> Result:
    from core import site_guard
    if not a.dry_run and not a.yes:
        return r.fail(t("隔离文件需要确认"))
    result = site_guard.quarantine(a.path, a.sha256, confirm=bool(a.yes),
                                   dry_run=bool(a.dry_run), config=c.new_config())
    r.data = result
    if not result.get("ok"):
        return _guard_fail(r, result)
    r.say(t("文件已隔离") if not result.get("dry_run") else t("预览：不会移动文件"))
    return r


def cmd_guard_restore(a, r: Result) -> Result:
    from core import site_guard
    if not a.dry_run and not a.yes:
        return r.fail(t("恢复文件需要确认"))
    result = site_guard.restore(a.id, confirm=bool(a.yes), dry_run=bool(a.dry_run))
    r.data = result
    if not result.get("ok"):
        return _guard_fail(r, result)
    r.say(t("文件已恢复") if not result.get("dry_run") else t("预览：不会移动文件"))
    return r


def cmd_guard_purge(a, r: Result) -> Result:
    from core import site_guard
    if not a.dry_run and not a.yes:
        return r.fail(t("删除隔离文件需要确认"))
    result = site_guard.purge(a.id, confirm=bool(a.yes), dry_run=bool(a.dry_run))
    r.data = result
    if not result.get("ok"):
        return _guard_fail(r, result)
    r.say(t("隔离文件已删除") if not result.get("dry_run") else t("预览：不会删除文件"))
    return r


def cmd_guard_logs(a, r: Result) -> Result:
    from core import site_guard
    data = site_guard.inspect_logs(a.file or "access.log")
    r.data = data
    if not data.get("ok"):
        return r.fail(str(data.get("error") or t("操作失败")),
                      available=data.get("available") or [])
    r.say(t("日志检查完成 · {n} 个来源", n=len(data.get("hits") or [])))
    for item in data.get("hits") or []:
        r.say(f"{item.get('ip')}  {item.get('count')}  {','.join(item.get('kinds') or [])}")
    return r


def cmd_guard_blocks(a, r: Result) -> Result:
    from core import site_guard
    items = site_guard.list_blocks()
    r.data = {"blocks": items, "quarantine": site_guard.list_quarantine()}
    r.say(t("当前封禁：{items}", items=", ".join(items) or t("无")))
    return r


def cmd_guard_block(a, r: Result) -> Result:
    from core import site_guard
    if not a.dry_run and not a.yes:
        return r.fail(t("封禁地址需要确认"))
    result = site_guard.block_ip(a.ip, confirm=bool(a.yes), dry_run=bool(a.dry_run),
                                 config=c.new_config())
    r.data = result
    if not result.get("ok"):
        return _guard_fail(r, result)
    r.say(t("地址已封禁") if not result.get("dry_run") else t("预览：不会修改 nginx 配置"))
    return r


def cmd_guard_unblock(a, r: Result) -> Result:
    from core import site_guard
    if not a.dry_run and not a.yes:
        return r.fail(t("解除封禁需要确认"))
    result = site_guard.unblock_ip(a.ip, confirm=bool(a.yes), dry_run=bool(a.dry_run),
                                   config=c.new_config())
    r.data = result
    if not result.get("ok"):
        return _guard_fail(r, result)
    r.say(t("已解除封禁") if not result.get("dry_run") else t("预览：不会修改 nginx 配置"))
    return r


def register_guard(sub) -> None:
    g = sub.add_parser("guard", help="网站入侵检测与防范", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "scan", cmd_guard_scan, "guard.scan", "扫描站点目录中的可疑脚本")
    p.add_argument("--site", default="", help="按域名或配置文件名过滤站点")
    p = _leaf(gs, "quarantine", cmd_guard_quarantine, "guard.quarantine",
              "把扫描命中的文件移入隔离区")
    p.add_argument("--path", required=True, help="扫描结果中的文件路径")
    p.add_argument("--sha256", required=True, help="扫描结果中的内容哈希")
    p.add_argument("--yes", action="store_true", help="确认隔离")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "restore", cmd_guard_restore, "guard.restore", "把隔离文件放回原路径")
    p.add_argument("--id", required=True, help="隔离记录编号")
    p.add_argument("--yes", action="store_true", help="确认恢复")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "purge", cmd_guard_purge, "guard.purge", "彻底删除已隔离的文件")
    p.add_argument("--id", required=True, help="隔离记录编号")
    p.add_argument("--yes", action="store_true", help="确认删除")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "logs", cmd_guard_logs, "guard.logs", "检查访问日志中的攻击特征")
    p.add_argument("--file", default="access.log", help="nginx 日志目录中的日志文件名")
    _leaf(gs, "blocks", cmd_guard_blocks, "guard.blocks", "列出当前封禁地址和隔离记录")
    p = _leaf(gs, "block", cmd_guard_block, "guard.block", "封禁日志检测中出现的来源地址")
    p.add_argument("--ip", required=True, help="要封禁的来源地址")
    p.add_argument("--yes", action="store_true", help="确认封禁")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "unblock", cmd_guard_unblock, "guard.unblock", "解除地址封禁")
    p.add_argument("--ip", required=True, help="要解除封禁的地址")
    p.add_argument("--yes", action="store_true", help="确认解除")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")


def cmd_netsim_presets(a, r: Result) -> Result:
    from core import net_sim
    items = net_sim.list_presets()
    r.data = {"presets": items}
    for item in items:
        r.say("{name}  {bw} Kbit/s  {delay} ms  loss {loss}%".format(
            name=item["name"], bw=item["bandwidth_kbps"],
            delay=item["latency_ms"], loss=item["loss_percent"]))
    return r


def cmd_netsim_status(a, r: Result) -> Result:
    from core import net_sim
    data = net_sim.status()
    r.data = data
    if not data.get("active"):
        r.say(t("当前没有弱网模拟"))
        return r
    r.say(t("模拟中 · {mode} · 剩余 {sec} 秒",
            mode=data.get("mode") or "", sec=data.get("remaining_sec") or 0))
    if data.get("loss_note"):
        r.say(t("站点模式的丢包是延迟近似，不是真实的 IP 丢包"))
    for url in data.get("urls") or []:
        r.say(url)
    return r


def _netsim_overrides(a) -> dict:
    return {
        "bandwidth_kbps": getattr(a, "bandwidth", None),
        "latency_ms": getattr(a, "latency", None),
        "jitter_ms": getattr(a, "jitter", None),
        "loss_percent": getattr(a, "loss", None),
    }


def cmd_netsim_start(a, r: Result) -> Result:
    from core import net_sim
    mode = a.mode or "sites"
    if mode == "system" and not a.dry_run and not a.yes:
        return r.fail(t("系统级弱网模拟会影响整机网络，需要 --yes"),
                      needs_confirm=True)
    domains = [a.domain] if getattr(a, "domain", "") else None
    result = net_sim.start(
        mode=mode, preset=a.preset, duration=a.duration,
        domains=domains, dry_run=bool(a.dry_run),
        confirm=bool(a.yes) or bool(a.dry_run),
        config=c.new_config(), **_netsim_overrides(a))
    r.data = result
    if not result.get("ok"):
        return r.fail(str(result.get("error") or t("操作失败")))
    if result.get("dry_run"):
        r.say(t("预览：不会启动弱网模拟"))
    else:
        r.say(t("弱网模拟已启动"))
    for url in result.get("urls") or []:
        r.say(url)
    for cmd in result.get("commands") or []:
        r.say(cmd)
    if result.get("loss_note"):
        r.note(t("站点模式的丢包是延迟近似，不是真实的 IP 丢包"))
    return r


def cmd_netsim_stop(a, r: Result) -> Result:
    from core import net_sim
    result = net_sim.stop(dry_run=bool(a.dry_run))
    r.data = result
    if not result.get("ok"):
        return r.fail(str(result.get("error") or t("操作失败")))
    r.say(result.get("message") or t("弱网模拟已停止"))
    return r


def cmd_netsim_restore(a, r: Result) -> Result:
    from core import net_sim
    result = net_sim.restore(dry_run=bool(a.dry_run))
    r.data = result
    if not result.get("ok"):
        return r.fail(str(result.get("error") or t("操作失败")))
    r.say(result.get("message") or t("网络已恢复"))
    return r


def register_netsim(sub) -> None:
    g = sub.add_parser("netsim", help="弱网模拟（站点模式或需确认的系统模式）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "presets", cmd_netsim_presets, "netsim.presets", "列出弱网预设")
    _leaf(gs, "status", cmd_netsim_status, "netsim.status", "查看弱网模拟状态")
    p = _leaf(gs, "start", cmd_netsim_start, "netsim.start", "启动弱网模拟")
    p.add_argument("--mode", choices=("sites", "system"), default="sites",
                   help="sites = 只影响模拟端口上的本机站点；system = 整机出口")
    p.add_argument("--preset", default="cable-fault",
                   help="预设：cable-fault / 3g / high-latency / lossy / custom")
    p.add_argument("--duration", type=int, default=None,
                   help="持续秒数（默认 600，最长 3600）")
    p.add_argument("--bandwidth", type=int, default=None, help="带宽，单位 Kbit/s")
    p.add_argument("--latency", type=int, default=None, help="延迟，单位毫秒")
    p.add_argument("--jitter", type=int, default=None, help="抖动，单位毫秒")
    p.add_argument("--loss", type=int, default=None, help="丢包率，0–100")
    p.add_argument("--domain", default="", help="站点模式只列出该域名的访问地址")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p.add_argument("--yes", action="store_true", help="确认系统模式会影响整机网络")
    p = _leaf(gs, "stop", cmd_netsim_stop, "netsim.stop", "停止弱网模拟")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "restore", cmd_netsim_restore, "netsim.restore",
              "恢复网络并撤销弱网模拟")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")

