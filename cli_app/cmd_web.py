# -*- coding: utf-8 -*-
"""Web 与站点命令：nginx / logs / backup / project / site / diag / hosts。"""
import argparse
import json
import os

from core import (
    backup_bundle,
    cert_manager,
    diag,
    disk_quota,
    file_backup,
    fpm_pool,
    hosts_manager,
    log_sources,
    modules,
    project_config,
    quota_hard,
    site_quotas,
    site_service,
    site_templates,
)
from core.config import Config
from core.i18n import t
from . import common as c
from .common import (
    COMMON,
    Result,
    _leaf,
    _nginx,
    _nginx_dict,
    _php_manager,
    _pick_php,
    _pick_site,
    _site_dict,
    _tail,
    _test_output_ok,
)


def cmd_nginx_status(a, r: Result) -> Result:
    ng = _nginx()
    data = _nginx_dict(ng)
    r.data = data
    r.say(f"nginx {'运行中' if data['running'] else '已停止'}"
          f"（{data['version'] or '未知版本'}）")
    r.say(f"  可执行文件：{data['exe']}" + ("" if data["exists"] else "（不存在）"))
    r.say(f"  前缀：{data['prefix']}（模式 {data['mode']}）")
    r.say(f"  主配置：{data['main_conf']}")
    r.say(f"  站点目录：{data['vhost_dir']}")
    r.say(f"  日志目录：{data['logs_dir']}")
    if data["pids"]:
        r.say("  PID：" + "、".join(map(str, data["pids"])))
    return r


def _nginx_action(a, r: Result, action: str) -> Result:
    ng = _nginx()
    if not os.path.exists(ng.exe):
        return r.fail("未找到 nginx 可执行文件：" + ng.exe, exe=ng.exe)
    try:
        msg = getattr(ng, action)()
    except Exception as e:  # noqa: BLE001
        return r.fail(f"nginx {action} 失败：{e}")
    running, pids = ng.get_status()
    r.data = {"action": action, "message": msg, "running": running, "pids": pids}
    r.say(msg or f"nginx {action} 完成")
    r.say(f"当前状态：{'运行中' if running else '已停止'}"
          + (f"（PID {pids}）" if pids else ""))
    failed = (
        (action in ("start", "restart", "reload") and not running)
        or (action == "stop" and running)
    )
    if failed:
        return r.fail(msg or f"nginx {action} 失败",
                      action=action, running=running, pids=pids)
    return r


def cmd_nginx_start(a, r: Result) -> Result:
    return _nginx_action(a, r, "start")


def cmd_nginx_stop(a, r: Result) -> Result:
    return _nginx_action(a, r, "stop")


def cmd_nginx_reload(a, r: Result) -> Result:
    return _nginx_action(a, r, "reload")


def cmd_nginx_test(a, r: Result) -> Result:
    ng = _nginx()
    if not os.path.exists(ng.exe):
        return r.fail("未找到 nginx 可执行文件：" + ng.exe, exe=ng.exe)
    out = ng.test_config()
    ok = _test_output_ok(out)
    r.ok = ok
    r.data = {"ok": ok, "output": out, "main_conf": ng.main_conf}
    if not ok:
        r.data["error"] = "nginx -t 未通过"
    r.say(out.strip() or "（无输出）")
    return r


def cmd_nginx_logs(a, r: Result) -> Result:
    ng = _nginx()
    logs_dir = ng.logs_dir
    if not os.path.isdir(logs_dir):
        return r.fail("日志目录不存在：" + logs_dir)
    files = sorted(f for f in os.listdir(logs_dir) if f.endswith(".log")
                   or ".log." in f)
    if a.list:
        r.data = {"logs_dir": logs_dir, "files": files}
        r.say("日志目录：" + logs_dir)
        for f in files:
            r.say("  " + f)
        return r
    name = a.file
    if not name:
        for cand in ("error.log", "access.log"):
            if cand in files:
                name = cand
                break
        name = name or (files[0] if files else "")
    if not name:
        return r.fail("日志目录下没有 .log 文件：" + logs_dir)
    path = name if os.path.isabs(name) else os.path.join(logs_dir, name)
    if not os.path.isfile(path):
        return r.fail("日志文件不存在：" + path)
    text = _tail(path, a.lines)
    r.data = {"logs_dir": logs_dir, "file": path, "lines": a.lines, "content": text}
    r.say(text)
    return r


# --------------------------------------------------------------------------- #
# logs（站点与应用日志聚合，只读）
# --------------------------------------------------------------------------- #
def cmd_logs_sources(a, r: Result) -> Result:
    cfg = c.new_config()
    groups = log_sources.collect(cfg)
    r.data = {
        "groups": {
            g: [{"label": s.label, "path": s.path, "kind": s.kind} for s in srcs]
            for g, srcs in groups.items()
        }
    }
    if not groups:
        r.say(t("未找到任何日志源"))
        return r
    r.say(t("可查看的日志源："))
    for g, srcs in groups.items():
        r.say(f"[{g}]")
        for s in srcs:
            r.say(f"  {s.label}  ({s.kind})  ->  {s.path}")
    return r


def cmd_logs_tail(a, r: Result) -> Result:
    path = a.path
    if not os.path.isfile(path):
        return r.fail(t("日志文件不存在：{path}", path=path))
    text = _tail(path, a.lines)
    r.data = {"file": path, "lines": a.lines, "content": text}
    r.say(text)
    return r


def cmd_backup_export(a, r: Result) -> Result:
    cfg = c.new_config()
    res = backup_bundle.export_bundle(a.zip, cfg)
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    if res.get("ok"):
        r.say(t("清单：{counts}", counts=json.dumps(res.get("counts", {}), ensure_ascii=False)))
    return r


def cmd_backup_restore(a, r: Result) -> Result:
    if not a.yes and not a.dry_run:
        r.fail(t("恢复会覆盖当前配置，需加 --yes 确认（可先 --dry-run 预览）"))
        return r
    cfg = c.new_config()
    res = backup_bundle.restore_bundle(a.zip, cfg, dry_run=a.dry_run)
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    for it in res.get("items", []) or []:
        r.say(f"  [{it['kind']}] {it['target']}")
    return r


# --------------------------------------------------------------------------- #
# project（项目级配置 .phpvm.json，F8）
# --------------------------------------------------------------------------- #
def _project_path(a, r: Result):
    """定位项目配置：--path（文件或目录）优先，否则从当前目录向上查找。"""
    given = getattr(a, "path", None)
    if given:
        p = os.path.abspath(os.path.expanduser(given))
        if os.path.isdir(p):
            p = os.path.join(p, project_config.PROJECT_FILE)
        if not os.path.isfile(p):
            r.fail(t("未找到项目配置：{path}", path=p))
            return None
        return p
    p = project_config.find_project_config(os.getcwd())
    if not p:
        r.fail(t("当前目录及上层未找到 {name}", name=project_config.PROJECT_FILE))
        return None
    return p


def cmd_project_show(a, r: Result) -> Result:
    path = _project_path(a, r)
    if not path:
        return r
    try:
        project = project_config.load_project(path)
    except project_config.ProjectConfigError as e:
        return r.fail(str(e))
    r.data = {"path": path, **project}
    r.say(t("项目配置：{path}", path=path))
    r.say(f"  php      = {project['php']}")
    r.say(f"  domains  = {'、'.join(project['domains']) or '—'}")
    r.say(f"  services = {'、'.join(project['services']) or '—'}")
    r.say(f"  hosts    = {project['hosts']}    start = {project['start']}")
    if project["env"]:
        r.say("  env      = " + json.dumps(project["env"], ensure_ascii=False))
    return r


def cmd_project_apply(a, r: Result) -> Result:
    path = _project_path(a, r)
    if not path:
        return r
    try:
        project = project_config.load_project(path)
    except project_config.ProjectConfigError as e:
        return r.fail(str(e))
    from core.mysql_manager import MysqlManager
    from core.nginx_manager import NginxManager
    from core.redis_manager import RedisManager
    cfg = c.new_config()
    res = project_config.apply_project(
        project, cfg, c.new_vhost_manager(cfg), _php_manager(cfg),
        nginx_mgr=NginxManager(cfg),
        redis_mgr=RedisManager(config=cfg) if modules.is_enabled("redis", cfg) else None,
        mysql_mgr=MysqlManager(config=cfg) if modules.is_enabled("mysql", cfg) else None,
        start=a.start, hosts=a.hosts, dry_run=a.dry_run)
    r.ok = bool(res.get("ok"))
    r.data = {"path": path, **res}
    if not res.get("ok"):
        r.data["error"] = res.get("error") or res.get("message", "")
    r.say(res.get("message", ""))
    for s in res.get("steps", []):
        mark = "·" if s.get("skip") else ("✓" if s.get("ok") else "✗")
        r.say(f"  {mark} [{s.get('tag')}] {s.get('message', '')}")
    for w in res.get("warnings", []):
        r.note(w)
    return r


def cmd_site_list(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    entries = vm.scan(include_disabled=True)
    items = [_site_dict(e) for e in entries]
    if a.domain:
        key = a.domain.lower()
        items = [i for i in items if key in i["server_name"].lower()]
    r.data = {"vhost_dir": vm.vhost_dir, "main_conf": vm.main_conf,
              "include": vm.include_status(), "count": len(items), "sites": items}
    for i in items:
        flag = "禁用" if i["disabled"] else "启用"
        r.say(f"[{flag}] {i['server_name']}  →  {i['file_rel']}")
        r.say(f"        root={i['root'] or '-'}  port={i['port'] or '-'}  "
              f"php={i['php_version'] or '-'}"
              + (f"  ⚠ {i['note']}" if i["note"] else ""))
    if not vm.include_status()["covered"]:
        r.note("生效 nginx.conf 尚未 include 站点目录，新站点不会被加载；"
               "可执行 site create（自动补 include）或手动添加 include。")
    return r


def cmd_site_show(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    data = _site_dict(e)
    try:
        with open(e.file, "r", encoding="utf-8", errors="replace") as f:
            data["content"] = f.read()
    except OSError as err:
        data["content"] = f"（读取失败：{err}）"
    real = [d for d in e.server_name.split() if not d.startswith("*.")]
    data["hosts"] = hosts_manager.mapping_for_domains(real)
    r.data = data
    r.say(f"{data['server_name']}（{data['file']}）")
    for k in ("root", "port", "php_version", "url", "disabled", "note"):
        r.say(f"  {k} = {data[k]}")
    for d, ip in data["hosts"].items():
        r.say(f"  hosts {d} → {ip or '未映射'}")
    r.say("---- 配置内容 ----")
    r.say(data["content"])
    return r


# --------------------------------------------------------------------------- #
# diag（一键体检 / 502 诊断，只读）
# --------------------------------------------------------------------------- #
_LEVEL_ORDER = {"ok": 0, "skip": 0, "warn": 1, "err": 2}


def _emit_diag(r: Result, entry, items) -> None:
    """把单站点诊断结果写入 r（文本 + JSON data）。"""
    r.data = {
        "server_name": entry.server_name,
        "file": entry.file,
        "summary": diag.summarize(items),
        "items": [it.to_dict() for it in items],
    }
    r.say(f"=== {entry.server_name} ({entry.file_rel}) ===")
    for it in items:
        line = f"[{diag.level_label(it.level)}] {it.name}"
        if it.detail:
            line += f"：{it.detail}"
        r.say(line)
        if it.fix:
            r.say(f"       ↳ {t('修复')}：{it.fix}")


def _ready_deps(cfg):
    """构造诊断所需的就绪数据（站点 / PHP 版本 / nginx 状态），避免每个站点重复扫描。"""
    from core.nginx_manager import NginxManager
    from core.php_manager import PhpManager
    vm = c.new_vhost_manager(cfg)
    pm = PhpManager(cfg)
    pm.scan_versions()
    pm.resolve(refresh_status=True, fast=False)
    nginx = NginxManager(cfg)
    return vm, pm.versions, nginx.get_status()[0], nginx.logs_dir


def cmd_diag_site(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    _vm, php_versions, nginx_running, logs_dir = _ready_deps(cfg)
    # 用同一 vm 实例保持一致；diagnose_site 内部缺省也会重建，这里显式传入
    items = diag.diagnose_site(
        e, config=cfg, vhost_mgr=vm,
        php_versions=php_versions,
        nginx_running=nginx_running,
        logs_dir=logs_dir,
    )
    _emit_diag(r, e, items)
    # 只读诊断只报告，不把「发现错误」当作业务失败（退出码仍按严重度给出提示）
    return r


def cmd_diag_all(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    entries = vm.scan(include_disabled=True)
    if not entries:
        r.say(t("未发现任何站点配置"))
        r.data = {"count": 0, "sites": []}
        return r
    _vm, php_versions, nginx_running, logs_dir = _ready_deps(cfg)
    sites = []
    worst = "ok"
    for e in entries:
        items = diag.diagnose_site(
            e, config=cfg, vhost_mgr=vm,
            php_versions=php_versions,
            nginx_running=nginx_running,
            logs_dir=logs_dir,
        )
        summary = diag.summarize(items)
        sites.append({
            "server_name": e.server_name,
            "file": e.file,
            "summary": summary,
            "items": [it.to_dict() for it in items],
        })
        if _LEVEL_ORDER[summary] > _LEVEL_ORDER[worst]:
            worst = summary
    r.data = {"count": len(sites), "summary": worst, "sites": sites}
    for s in sites:
        r.say(f"=== {s['server_name']} → {s['summary']} ===")
    return r


def _plan_site(a, r: Result):
    """解析并校验建站参数，返回 (doms, tpl, docroot, port, php_name, conf, socket)。"""
    doms = [d.strip().lower() for d in (a.domain or "").split() if d.strip()]
    if not doms:
        r.fail("请提供 --domain（可多个，空格分隔）")
        return None
    from core.vhost_manager import nginx_path, safe_conf_base, valid_domain
    bad = [d for d in doms if not valid_domain(d)]
    if bad:
        r.fail("域名不合法：" + "、".join(bad))
        return None
    tpl = site_templates.TEMPLATE_MAP.get((a.template or "").strip())
    if tpl is None:
        r.fail("未知模板：" + str(a.template),
               available=list(site_templates.TEMPLATE_MAP))
        return None
    root = os.path.abspath(os.path.expanduser(a.root)) if a.root else ""
    if not root:
        r.fail("请提供 --root（项目目录）")
        return None
    if not os.path.isdir(root):
        r.fail("项目目录不存在或不是文件夹：" + root)
        return None
    docroot = nginx_path(root.rstrip("\\/")) + tpl.get("root_suffix", "")
    if tpl.get("root_suffix") and not os.path.isdir(docroot):
        r.note(f"文档根 {docroot} 不存在；若项目入口就在项目根目录，"
               "请改用 --template php")
    port, php_name, socket = None, None, ""
    if a.no_php:
        port = None
    elif a.port:
        try:
            port = int(a.port)
        except (TypeError, ValueError):
            r.fail("--port 必须是整数：" + str(a.port))
            return None
        err = Config.validate_port(port)
        if err:
            r.fail(err)
            return None
    elif a.php:
        pm = _php_manager(c.new_config(), refresh=False)
        v = _pick_php(pm, a.php, r)
        if v is None:
            return None
        port, php_name = v.port, v.name
        socket = getattr(v, "socket", "") or ""
    elif tpl.get("needs_php", True):
        r.fail("该模板需要 PHP：请用 --php <版本名> 指定，"
               "或加 --no-php 明确创建静态站点")
        return None
    conf = (a.conf or safe_conf_base(doms[0]) + ".conf").strip()
    if not conf.endswith(".conf"):
        conf += ".conf"
    return doms, tpl, docroot, port, php_name, conf, socket


def _to_site_plan(a, doms, tpl, docroot, port, conf, r: Result | None = None,
                  socket: str = ""):
    """CLI 参数 → core 建站计划；配额参数非法时经 ``r.fail`` 返回 None。

    策略保持 CLI 的严格口径：生效主配置缺失时 include 记为失败
    （``allow_missing_main_conf=False``），以便尽早暴露环境问题。
    注意 ``site render`` 只有 ``site create`` 的部分参数（无 --hosts / --no-reload），
    因此这两个开关用 getattr 取默认值。
    """
    quota, err = site_quotas.validate_quotas(_quota_patch(a))
    if err:
        if r is not None:
            r.fail(err)
        return None
    return site_service.SitePlan(
        domains=doms, template_key=tpl["key"], docroot=docroot, port=port,
        socket=socket or "",
        conf_name=conf, https=bool(getattr(a, "https", False)),
        hosts=bool(getattr(a, "hosts", False)),
        reload=not getattr(a, "no_reload", False),
        allow_missing_main_conf=False,
        quotas=quota, site_key=conf[:-5] if conf.endswith(".conf") else conf)


def cmd_site_render(a, r: Result) -> Result:
    """只渲染配置文本，不做任何写入（AI 预览 / 评审用）。"""
    plan = _plan_site(a, r)
    if plan is None:
        return r
    doms, tpl, docroot, port, php_name, conf, socket = plan
    site_plan = _to_site_plan(a, doms, tpl, docroot, port, conf, r, socket=socket)
    if site_plan is None:
        return r
    content, cert_res = site_service.render_config_for(site_plan)
    if content is None:
        return r.fail((cert_res or {}).get("message", "配置渲染失败"),
                      cert=cert_res or {})
    r.data = {"template": tpl["key"], "domains": doms, "docroot": docroot,
              "port": port, "php": php_name, "socket": socket, "conf": conf,
              "https": bool(a.https), "content": content}
    r.say(content)
    return r


def cmd_site_create(a, r: Result) -> Result:
    plan = _plan_site(a, r)
    if plan is None:
        return r
    doms, tpl, docroot, port, php_name, conf, socket = plan
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    site_plan = _to_site_plan(a, doms, tpl, docroot, port, conf, r, socket=socket)
    if site_plan is None:
        return r

    if a.dry_run:
        content, cert_res = site_service.render_config_for(site_plan)
        if content is None:
            return r.fail((cert_res or {}).get("message", "配置渲染失败"),
                          cert=cert_res or {})
        blocked = vm.write_blocker()
        r.data = {"dry_run": True, "template": tpl["key"], "domains": doms,
                  "docroot": docroot, "port": port, "php": php_name,
                  "socket": socket, "conf": conf,
                  "path": os.path.join(vm.vhost_dir, conf),
                  "hosts": [d for d in doms if not d.startswith("*.")],
                  "content": content,
                  "writable": not bool(blocked)}
        r.say(f"[dry-run] 将写入 {os.path.join(vm.vhost_dir, conf)}")
        if blocked:
            r.note(blocked)
        r.say(content)
        return r

    if a.hosts and not [d for d in doms if not d.startswith("*.")]:
        r.note("域名均为泛解析，跳过 hosts 写入")
        site_plan.hosts = False

    # 编排与回滚都下沉在 core/site_service，与 GUI 向导共用同一实现
    res = site_service.create_site(site_plan, cfg)
    steps = res.steps
    rolled_back = False
    if res.fatal:
        rolled = site_service.rollback_site(res.rollback, cfg)
        for item in rolled:
            if item.get("message"):
                r.note(item["message"])
        rolled_back = any(item.get("ok") for item in rolled)
        r.note("配置检查未通过，已回滚本次对 vhost / nginx.conf 的修改")

    fatal = [s for tag, s in steps
             if tag in site_service.HARD_STEPS and not s.get("ok") and not s.get("skip")]
    r.ok = not res.fatal
    # 建站成功才把配额记入 config（失败回滚时不留孤儿记录）
    if r.ok and site_plan.site_key and any(_quota_patch(a).values()):
        site_quotas.set_quota(cfg, site_plan.site_key, site_plan.quotas)
    r.data = {
        "template": tpl["key"], "domains": doms, "docroot": docroot,
        "port": port, "php": php_name, "conf": conf,
        "quota": site_plan.quotas,
        "path": res.path, "https": bool(a.https),
        "rolled_back": rolled_back,
        "steps": [{"step": tag, **s} for tag, s in steps],
    }
    if fatal:
        r.data["error"] = "建站未通过校验：" + fatal[0].get("message", "")
    for tag, s in steps:
        mark = "✓" if s.get("ok") else ("-" if s.get("skip") else "✗")
        r.say(f"{mark} {tag}：{s.get('message', '')}")
    r.say("站点配置：" + str(res.path))
    return r


def cmd_site_remove(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    if not a.yes:
        return r.fail("删除站点需显式确认：加 --yes（会先备份为 .bak）",
                      file=e.file)
    backup = file_backup.backup_path(e.file)
    if a.dry_run:
        r.data = {"dry_run": True, "file": e.file, "backup": backup}
        r.say(f"[dry-run] 将删除 {e.file}（备份为 {backup}）")
        return r
    res = site_service.remove_site(
        e.file, config=cfg, reload=not a.no_reload)
    r.ok = bool(res.get("ok"))
    r.data = {
        "file": res.get("path") or e.file,
        "backup": res.get("backup") or backup,
        "test_output": res.get("output") or "",
        "rolled_back": bool(res.get("rolled_back")),
        "reloaded": bool(res.get("reloaded")),
    }
    if not r.ok:
        r.data["error"] = res.get("message") or "删除失败"
        if res.get("rolled_back"):
            r.note("nginx -t 未通过，已还原站点配置")
    r.say(res.get("message") or "")
    return r


def cmd_site_enable(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    res = vm.set_site_enabled(e.file, True)
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    return r


def cmd_site_disable(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    res = vm.set_site_enabled(e.file, False)
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    return r


def cmd_site_php(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    pm = _php_manager(cfg, refresh=False)
    v = _pick_php(pm, a.php, r)
    if v is None:
        return r
    sock = getattr(v, "socket", "") or ""
    res = vm.set_site_php(e.file, e.server_name, None if sock else v.port,
                          socket=sock)
    r.ok = bool(res.get("ok"))
    r.data = {"site": e.file, "server_name": e.server_name,
              "php": v.name, "port": v.port, "socket": sock, **res}
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    return r


def cmd_site_secure(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    real = [d for d in e.server_name.split() if d and not d.startswith("*.")]
    if a.dry_run:
        st = cert_manager.status()
        r.data = {"dry_run": True, "site": e.file, "server_name": e.server_name,
                  "domains": real, "cert": st, "action": "append-443"}
        r.say(t("将文件：{path}", path=e.file))
        r.say(t("将域名：{doms}", doms="、".join(real) or "—"))
        r.say(t("证书能力：{msg}", msg=st["message"]))
        return r
    res = site_service.secure_site(e, cfg)
    r.ok = bool(res.get("ok"))
    r.data = {"site": e.file, "server_name": e.server_name, **res}
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    if res.get("output"):
        r.say(res["output"])
    return r


def cmd_site_unsecure(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    if a.dry_run:
        try:
            with open(e.file, "r", encoding="utf-8", errors="replace") as f:
                has = "listen 443" in f.read()
        except OSError as err:
            return r.fail(t("读取配置失败：{err}", err=err))
        r.data = {"dry_run": True, "site": e.file, "server_name": e.server_name,
                  "has_https": has, "action": "remove-443"}
        r.say(t("将文件：{path}", path=e.file))
        r.say(t("当前 HTTPS：{state}", state=t("已启用") if has else t("未启用")))
        return r
    res = site_service.unsecure_site(e, cfg)
    r.ok = bool(res.get("ok"))
    r.data = {"site": e.file, "server_name": e.server_name, **res}
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    if res.get("output"):
        r.say(res["output"])
    return r


# --------------------------------------------------------------------------- #
# site quota：站点资源软限制（第一阶段，nginx 指令实现，ADR 25）
# --------------------------------------------------------------------------- #
_QUOTA_ARGS = ("rate_limit", "req_limit", "conn_limit", "max_body",
               "php_memory_limit", "php_max_execution", "cpu_quota", "memory_max")


def _site_key_of(entry) -> str:
    """用 vhost 文件名（去 .conf / .disabled）作为配额归属键。"""
    base = os.path.basename(getattr(entry, "file", "") or "")
    for suffix in (".conf.disabled", ".disabled", ".conf"):
        if base.endswith(suffix):
            return base[:-len(suffix)]
    return base


def _quota_patch(a) -> dict:
    return {key: getattr(a, key) for key in _QUOTA_ARGS
            if getattr(a, key, None) not in (None, "")}


def cmd_site_quota_set(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    patch = _quota_patch(a)
    if not patch:
        return r.fail("请至少给出一个配额参数（如 --rate-limit 1m --req-limit 10r/s）")
    site_key = _site_key_of(e)
    merged, err = site_quotas.validate_quotas(
        {**site_quotas.get_quota(cfg, site_key), **patch})
    if err:
        return r.fail(err)
    directives = site_quotas.active_directives(merged, site_key)
    zones = site_quotas.zone_directives(merged, site_key)
    hard_mode = quota_hard.backend(cfg) == "hard"
    hard_result = None
    if a.dry_run:
        r.data = {"dry_run": True, "site": e.file, "site_key": site_key,
                  "quota": merged, "directives": directives, "zones": zones,
                  "hard_backend": quota_hard.backend(cfg),
                  "hard_unit": quota_hard.unit_for(cfg, site_key)}
        r.say(f"[dry-run] 将给 {e.file} 设置配额：{merged}")
        return r
    res = site_service.apply_quota(
        e.file, merged, site_key, config=cfg, reload=not a.no_reload)
    if not res.get("ok"):
        return r.fail(res.get("message") or "配额写入失败",
                      site=e.file, site_key=site_key, detail=res)
    site_quotas.set_quota(cfg, site_key, merged)
    # 硬限制在软限制落盘后独立应用：失败只报告，不回滚已经写好的 nginx 配置
    if hard_mode:
        hard_ok, hard_result = quota_hard.apply(cfg, site_key, merged)
        if not hard_ok:
            r.note(t("cgroup 硬限制未生效：{err}",
                     err=hard_result.get("error", "")))
    r.data = {"site": e.file, "site_key": site_key, "quota": merged,
              "directives": directives, "zones": zones,
              "reloaded": bool(res.get("reload")), "backup": res.get("backup", ""),
              "hard_backend": quota_hard.backend(cfg),
              "hard_result": hard_result}
    r.say(t("已设置站点配额：{site} · {quota}", site=e.file, quota=merged))
    return r


def cmd_site_quota_get(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    site_key = _site_key_of(e)
    quota = site_quotas.get_quota(cfg, site_key)
    r.data = {"site": e.file, "site_key": site_key, "quota": quota,
              "directives": site_quotas.active_directives(quota, site_key),
              "zones": site_quotas.zone_directives(quota, site_key),
              "hard_backend": quota_hard.backend(cfg),
              "hard_status": quota_hard.status(cfg, site_key)
              if quota_hard.backend(cfg) == "hard" else None}
    r.say(f"{e.file} · {site_key}：{quota}")
    return r


def cmd_site_quota_clear(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    site_key = _site_key_of(e)
    if a.dry_run:
        r.data = {"dry_run": True, "site": e.file, "site_key": site_key}
        r.say(f"[dry-run] 将清除 {e.file} 的配额指令")
        return r
    res = site_service.apply_quota(
        e.file, {}, site_key, config=cfg, reload=not a.no_reload)
    if not res.get("ok"):
        return r.fail(res.get("message") or "清除配额失败",
                      site=e.file, site_key=site_key, detail=res)
    removed = site_quotas.clear_quota(cfg, site_key)
    hard_result = None
    if quota_hard.backend(cfg) == "hard":
        hard_ok, hard_result = quota_hard.clear(cfg, site_key)
        if not hard_ok:
            r.note(t("cgroup 硬限制清除失败：{err}",
                     err=hard_result.get("error", "")))
    r.data = {"site": e.file, "site_key": site_key, "removed": removed,
              "backup": res.get("backup", ""), "hard_result": hard_result}
    r.say(t("已清除站点配额：{site}", site=e.file))
    if not removed:
        r.note(t("配额记录本来就不存在（site_quotas 中无此项）"))
    return r


def cmd_site_quota_hard_status(a, r: Result) -> Result:
    cfg = c.new_config()
    data = quota_hard.report(cfg)
    if a.target:
        state = quota_hard.status(cfg, a.target)
        data["target"] = a.target
        data["status"] = state
    r.data = data
    lines = [t("硬限制后端：{b} · 可用：{a}",
               b=data["backend"], a="yes" if data["available"] else "no")]
    if data["reason"]:
        lines.append(t("  原因：{err}", err=data["reason"]))
    lines.append(t("  helper：{path}", path=data["helper"]))
    for key, unit in data["units"].items():
        lines.append(t("  {key} → {unit}", key=key, unit=unit))
    if "status" in data:
        lines.append(t("  当前属性：CPU={c} · 内存={m}",
                       c=data["status"].get("cpu_quota") or "—",
                       m=data["status"].get("memory_max") or "—"))
    r.say("\n".join(lines))
    return r


def cmd_site_quota_disk_probe(a, r: Result) -> Result:
    cfg = c.new_config()
    docroot = (a.docroot or "").strip()
    if not docroot:
        return r.fail(t("请给 --docroot（站点的文档根目录绝对路径）"))
    data = disk_quota.report(cfg, docroot)
    r.data = data
    lines = [t("磁盘配额后端：{b} · 白名单根：{root} · 可用：{a}",
               b=data["backend"], root=data["quota_root"],
               a="yes" if data["available"] else "no")]
    if data["reason"]:
        lines.append(t("  原因：{err}", err=data["reason"]))
    probe = data.get("probe")
    if probe:
        lines.append(t("  文件系统：{fs} · 挂载点：{mp} · prjquota：{p}",
                       fs=probe.get("fs_type") or "—",
                       mp=probe.get("mount_point") or "—",
                       p="yes" if probe.get("prjquota_enabled") else "no"))
        lines.append(t("  支持 project quota：{s}",
                       s="yes" if probe.get("supported") else "no"))
        if probe.get("reason"):
            lines.append(t("  说明：{err}", err=probe["reason"]))
    r.say("\n".join(lines))
    return r


def cmd_site_quota_disk_status(a, r: Result) -> Result:
    cfg = c.new_config()
    docroot = (a.docroot or "").strip()
    if not docroot:
        return r.fail(t("请给 --docroot（站点的文档根目录绝对路径）"))
    ok, data = disk_quota.status(cfg, docroot)
    r.ok = ok
    r.data = {"docroot": docroot, **data}
    if ok:
        r.say(data.get("report", ""))
    else:
        r.say(t("无法读取磁盘配额用量：{err}", err=data.get("error", "")))
    return r


def cmd_site_quota_list(a, r: Result) -> Result:
    quotas = site_quotas.load_quotas(c.new_config())
    items = [{"site_key": key, "quota": quota}
             for key, quota in sorted(quotas.items())]
    r.data = {"count": len(items), "quotas": items}
    if not items:
        r.say(t("尚未设置任何站点配额"))
        return r
    for item in items:
        r.say(f"{item['site_key']}：{item['quota']}")
    return r


# --------------------------------------------------------------------------- #
# site pool：每站点 PHP-FPM pool 文件（ADR 44，默认关闭）
# --------------------------------------------------------------------------- #
def cmd_site_pool_status(a, r: Result) -> Result:
    data = fpm_pool.status(c.new_config())
    r.data = data
    r.say(data.get("message") or "")
    for key, row in sorted((data.get("pools") or {}).items()):
        r.say(f"  {key}: {row.get('php')} → {row.get('socket')} ({row.get('pool_file')})")
    return r


def cmd_site_pool_get(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    site_key = _site_key_of(e)
    row = fpm_pool.get_pool(cfg, site_key)
    r.data = {"site_key": site_key, "pool": row or {},
              "backend": fpm_pool.backend(cfg)}
    if not row:
        r.say(t("站点 {site} 尚未配置独立 FPM pool", site=site_key))
        return r
    r.say(t("{site}：{php} → {sock}",
            site=site_key, php=row.get("php"), sock=row.get("socket")))
    r.say(f"  {row.get('pool_file')}")
    return r


def cmd_site_pool_set(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    pm = _php_manager(cfg, refresh=True)
    v = _pick_php(pm, a.php, r)
    if v is None:
        return r
    site_key = _site_key_of(e)
    children = getattr(a, "max_children", None) or 5
    res = fpm_pool.apply_pool(
        config=cfg, site_key=site_key, php_name=v.name,
        display=getattr(v, "display", "") or "",
        docroot=getattr(e, "root", "") or "",
        vhost_path=e.file, server_name=e.server_name,
        dry_run=bool(a.dry_run),
        reload_fpm=not bool(getattr(a, "no_reload", False)),
        reload_nginx=not bool(getattr(a, "no_reload", False)),
        pm_max_children=int(children),
    )
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    for note in res.get("notes") or []:
        r.note(note)
    return r


def cmd_site_pool_clear(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    e = _pick_site(vm, a.target, r)
    if e is None:
        return r
    site_key = _site_key_of(e)
    row = fpm_pool.get_pool(cfg, site_key) or {}
    fallback_socket = ""
    fallback_port = None
    php_name = (getattr(a, "php", None) or row.get("php") or "").strip()
    if php_name:
        pm = _php_manager(cfg, refresh=False)
        v = _pick_php(pm, php_name, r)
        if v is None:
            return r
        fallback_socket = getattr(v, "socket", "") or ""
        fallback_port = None if fallback_socket else v.port
    res = fpm_pool.clear_pool(
        config=cfg, site_key=site_key,
        vhost_path=e.file if (fallback_socket or fallback_port is not None) else "",
        server_name=e.server_name if (fallback_socket or fallback_port is not None) else "",
        fallback_port=fallback_port, fallback_socket=fallback_socket,
        dry_run=bool(a.dry_run),
        reload_fpm=not bool(getattr(a, "no_reload", False)),
        reload_nginx=not bool(getattr(a, "no_reload", False)),
    )
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    return r


def cmd_site_sync_port(a, r: Result) -> Result:
    cfg = c.new_config()
    vm = c.new_vhost_manager(cfg)
    try:
        old, new = int(a.old), int(a.new)
    except (TypeError, ValueError):
        return r.fail("--old / --new 必须是整数")
    for p in (old, new):
        err = Config.validate_port(p)
        if err:
            return r.fail(err)
    if a.dry_run:
        files = vm._find_files_with_port(old)  # noqa: SLF001 —— 只读探测
        r.data = {"dry_run": True, "old": old, "new": new, "files": files}
        r.say(f"[dry-run] 将把 {len(files)} 个文件中的 fastcgi_pass {old} → {new}")
        for f in files:
            r.say("  " + f)
        return r
    results = vm.sync_port(old, new)
    r.data = {"old": old, "new": new, "results": results}
    if not results:
        r.note(f"没有配置文件引用端口 {old}")
    ok = all(x.get("ok") for x in results)
    reloaded = False
    if ok and results and a.reload:
        ng = _nginx()
        if ng.get_status()[0]:
            r.data["reload"] = ng.reload()
            reloaded = True
    r.ok = ok
    if not ok:
        r.data["error"] = "部分文件同步失败（已自动还原）"
    for x in results:
        r.say(f"{'✓' if x.get('ok') else '✗'} {x['file']}：{x.get('message', '')}")
    if reloaded:
        r.say("已平滑重载 nginx")
    return r


# --------------------------------------------------------------------------- #
# hosts
# --------------------------------------------------------------------------- #
def cmd_hosts_status(a, r: Result) -> Result:
    doms = [d.strip().lower() for d in a.domains if d.strip()]
    if not doms:
        return r.fail("请提供至少一个域名")
    mapping = hosts_manager.mapping_for_domains(doms)
    r.data = {"hosts_path": hosts_manager.hosts_path(), "mapping": mapping}
    for d in doms:
        r.say(f"{d} → {mapping.get(d) or '未映射'}")
    return r


def cmd_hosts_add(a, r: Result) -> Result:
    doms = [d.strip().lower() for d in a.domains if d.strip()]
    if not doms:
        return r.fail("请提供至少一个域名")
    mapping = hosts_manager.mapping_for_domains(doms)
    if a.dry_run:
        r.data = {"dry_run": True,
                  "to_add": [d for d in doms if not mapping.get(d)],
                  "already": [d for d in doms if mapping.get(d) == a.ip],
                  "conflict": [d for d in doms
                               if mapping.get(d) not in (None, a.ip)]}
        r.say("[dry-run] " + json.dumps(r.data, ensure_ascii=False))
        return r
    res = hosts_manager.ensure_entries(doms, ip=a.ip)
    r.ok = bool(res.get("ok"))
    r.data = {"hosts_path": hosts_manager.hosts_path(), **res}
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    if res.get("conflict"):
        r.note("以下域名已指向其它 IP，未改动：" + "、".join(res["conflict"]))
    r.note("无写权限时会触发系统授权弹窗（macOS osascript / Windows UAC）")
    return r


def cmd_hosts_restore(a, r: Result) -> Result:
    """用写入前的备份整文件还原 hosts（Gearbox 每次写入 / 删除前都会备份）。"""
    backup = hosts_manager.backup_path()
    if not hosts_manager.has_backup():
        return r.fail("未找到 hosts 备份：" + backup, backup=backup)
    if a.dry_run:
        r.data = {"dry_run": True, "backup": backup, "hosts_path": hosts_manager.hosts_path()}
        r.say(f"[dry-run] 将用备份覆盖 hosts：{backup}")
        return r
    if not a.yes:
        return r.fail("还原 hosts 需显式确认：加 --yes（会用备份覆盖当前 hosts）",
                      backup=backup)
    ok, msg = hosts_manager.restore_backup()
    r.ok = bool(ok)
    r.data = {"hosts_path": hosts_manager.hosts_path(), "backup": backup,
              "message": msg}
    if not ok:
        r.data["error"] = msg
    r.say(msg)
    return r


def cmd_hosts_remove(a, r: Result) -> Result:
    doms = [d.strip().lower() for d in a.domains if d.strip()]
    if not doms:
        return r.fail("请提供至少一个域名")
    if a.dry_run:
        r.data = {"dry_run": True, "to_remove": doms}
        r.say("[dry-run] 将从 Gearbox 托管块移除：" + "、".join(doms))
        return r
    res = hosts_manager.remove_entries(doms)
    r.ok = bool(res.get("ok"))
    r.data = {"hosts_path": hosts_manager.hosts_path(), **res}
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", "") or ("已移除：" + "、".join(res.get("removed", []))))
    return r


def _site_create_args(p: argparse.ArgumentParser) -> None:
    """site render / create 共用参数。"""
    p.add_argument("--domain", required=True, help="域名，可多个（空格分隔，支持 *.dev 泛解析）")
    p.add_argument("--root", required=True,
                   help="项目目录（Laravel/ThinkPHP/Symfony/CodeIgniter/Slim 自动拼 /public；"
                        "Yii/Drupal 自动拼 /web）")
    p.add_argument("--template", default="laravel",
                   help="模板：laravel / wordpress / thinkphp / php / static / spa / "
                        "symfony / codeigniter / yii / drupal / hyperf / slim / "
                        "typecho / zblogphp / emlog")
    p.add_argument("--php", help="PHP 版本名（决定 fastcgi_pass 端口）")
    p.add_argument("--port", help="直接指定 FastCGI 端口（与 --php 二选一）")
    p.add_argument("--no-php", action="store_true", help="不使用 PHP（静态 / 纯前端站点）")
    p.add_argument("--conf", help="配置文件名（默认 <安全域名>.conf）")
    p.add_argument("--https", action="store_true", help="生成 443 变体（需 openssl / mkcert）")
    p.add_argument("--rate-limit", dest="rate_limit", help="带宽上限，如 1m / 500k")
    p.add_argument("--req-limit", dest="req_limit", help="请求速率，如 10r/s")
    p.add_argument("--conn-limit", dest="conn_limit", help="并发连接数，如 50")
    p.add_argument("--max-body", dest="max_body", help="上传大小上限，如 20m")
    p.add_argument("--php-memory-limit", dest="php_memory_limit",
                   help="PHP 内存上限，如 128M / 1G")
    p.add_argument("--php-max-execution", dest="php_max_execution",
                   help="PHP 执行超时秒数，如 30")
    p.add_argument("--cpu-quota", dest="cpu_quota",
                   help="cgroup CPU 上限百分比，如 50%%（需 quota_backend=hard）")
    p.add_argument("--memory-max", dest="memory_max",
                   help="cgroup 内存上限，如 512M（需 quota_backend=hard）")
    p.add_argument("--dry-run", action="store_true", help="只输出将要写入的配置，不落盘")


def register_nginx_logs(sub) -> None:
    # nginx
    g = sub.add_parser("nginx", help="Nginx 管理", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "status", cmd_nginx_status, "nginx.status", "运行状态与路径信息")
    _leaf(gs, "start", cmd_nginx_start, "nginx.start", "启动 nginx")
    _leaf(gs, "stop", cmd_nginx_stop, "nginx.stop", "停止 nginx")
    _leaf(gs, "reload", cmd_nginx_reload, "nginx.reload", "平滑重载配置")
    _leaf(gs, "test", cmd_nginx_test, "nginx.test", "配置检查（nginx -t）")
    p = _leaf(gs, "logs", cmd_nginx_logs, "nginx.logs", "查看日志尾部")
    p.add_argument("--file", help="日志文件名（默认优先 error.log）")
    p.add_argument("--lines", type=int, default=100, help="尾部行数（默认 100）")
    p.add_argument("--list", action="store_true", help="只列出日志文件")

    # logs（站点与应用日志聚合，只读）
    g = sub.add_parser("logs", help="站点与应用日志聚合（只读）", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "sources", cmd_logs_sources, "logs.sources",
          "列出可查看的日志文件（Nginx / PHP / 站点应用）")
    _p = _leaf(gs, "tail", cmd_logs_tail, "logs.tail", "查看任意日志文件尾部（只读）")
    _p.add_argument("path", help="日志文件绝对路径")
    _p.add_argument("--lines", type=int, default=200, help="尾部行数（默认 200）")


def register_project(sub) -> None:
    # backup（环境备份与迁移，仅配置）
    g = sub.add_parser("backup", help="环境备份与迁移（仅配置，不含数据库数据）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "export", cmd_backup_export, "backup.export",
              "导出环境配置（config.json / vhost / nginx.conf / php.ini）为 zip")
    p.add_argument("zip", help="导出目标 zip 路径")
    p = _leaf(gs, "restore", cmd_backup_restore, "backup.restore",
              "从 zip 恢复环境配置（改前备份，nginx -t 失败整体回滚）")
    p.add_argument("zip", help="备份 zip 路径")
    p.add_argument("--dry-run", action="store_true", help="只报告将恢复哪些文件")
    p.add_argument("--yes", action="store_true", help="确认恢复（覆盖当前配置）")

    # project（项目级配置 .phpvm.json，F8）
    g = sub.add_parser("project", help="项目级配置（.phpvm.json）", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "show", cmd_project_show, "project.show",
              "显示项目配置（--path 或从当前目录向上查找 .phpvm.json）")
    p.add_argument("--path", help="项目配置路径或所在目录")
    p = _leaf(gs, "apply", cmd_project_apply, "project.apply",
              "按项目配置对齐：切站点 PHP / 写 hosts / 启服务")
    p.add_argument("--path", help="项目配置路径或所在目录")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p.add_argument("--hosts", action="store_true", help="写入 hosts（可能需要系统授权）")
    p.add_argument("--start", action="store_true", help="启动配置中列出的服务")


def register_sites(sub) -> None:
    # site
    g = sub.add_parser("site", help="站点（vhost）管理", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "list", cmd_site_list, "site.list", "列出全部站点与 hosts/include 状态")
    p.add_argument("--domain", help="按域名过滤")
    p = _leaf(gs, "show", cmd_site_show, "site.show", "查看单个站点详情与配置内容")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p = _leaf(gs, "render", cmd_site_render, "site.render",
              "只渲染站点配置文本，不写入（预览用）")
    _site_create_args(p)
    p = _leaf(gs, "create", cmd_site_create, "site.create",
              "创建站点：写 vhost → 补 include → nginx -t → hosts → 重载")
    _site_create_args(p)
    p.add_argument("--hosts", action="store_true",
                   help="同时写入 hosts（可能需要系统授权弹窗）")
    p.add_argument("--no-reload", action="store_true", help="创建成功后不重载 nginx")
    p = _leaf(gs, "remove", cmd_site_remove, "site.remove", "删除站点配置（需 --yes，自动备份）")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p.add_argument("--yes", action="store_true", help="确认删除")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p.add_argument("--no-reload", action="store_true", help="删除成功后不重载 nginx")
    for act, fn, hlp in (("enable", cmd_site_enable, "启用站点"),
                         ("disable", cmd_site_disable, "禁用站点（改名 .conf.disabled）")):
        p = _leaf(gs, act, fn, f"site.{act}", hlp)
        p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    for act, fn, hlp in (
            ("secure", cmd_site_secure, "为既有站点启用 HTTPS（生成证书 + 追加 443 server 块）"),
            ("unsecure", cmd_site_unsecure, "关闭既有站点的 HTTPS（移除 443 server 块）")):
        p = _leaf(gs, act, fn, f"site.{act}", hlp)
        p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
        p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "php", cmd_site_php, "site.php", "切换站点使用的 PHP 版本（改 fastcgi_pass）")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p.add_argument("--php", required=True, help="目标 PHP 版本名")
    p = _leaf(gs, "sync-port", cmd_site_sync_port, "site.sync-port",
              "一键把引用旧端口的 fastcgi_pass 替换为新端口")
    p.add_argument("--old", required=True, help="旧端口")
    p.add_argument("--new", required=True, help="新端口")
    p.add_argument("--reload", action="store_true", help="同步成功后平滑重载 nginx")
    p.add_argument("--dry-run", action="store_true", help="只列出将被修改的文件")

    p = _leaf(gs, "quota-set", cmd_site_quota_set, "site.quota-set",
              "设置站点资源软限制（带宽/请求/并发/上传/PHP 参数）")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p.add_argument("--rate-limit", dest="rate_limit", help="带宽上限，如 1m / 500k")
    p.add_argument("--req-limit", dest="req_limit", help="请求速率，如 10r/s")
    p.add_argument("--conn-limit", dest="conn_limit", help="并发连接数，如 50")
    p.add_argument("--max-body", dest="max_body", help="上传大小上限，如 20m")
    p.add_argument("--php-memory-limit", dest="php_memory_limit",
                   help="PHP 内存上限，如 128M / 1G")
    p.add_argument("--php-max-execution", dest="php_max_execution",
                   help="PHP 执行超时秒数，如 30")
    p.add_argument("--cpu-quota", dest="cpu_quota",
                   help="cgroup CPU 上限百分比，如 50%% / 150%%（需 quota_backend=hard）")
    p.add_argument("--memory-max", dest="memory_max",
                   help="cgroup 内存上限，如 512M / 2G（需 quota_backend=hard）")
    p.add_argument("--dry-run", action="store_true", help="只报告将改什么")
    p.add_argument("--no-reload", action="store_true", help="写入后不重载 nginx")
    p = _leaf(gs, "quota-get", cmd_site_quota_get, "site.quota-get",
              "查看站点的资源配额与将生效的 nginx 指令")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p = _leaf(gs, "quota-clear", cmd_site_quota_clear, "site.quota-clear",
              "清除站点配额（需显式指令，自动备份）")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p.add_argument("--dry-run", action="store_true", help="只报告将改什么")
    p.add_argument("--no-reload", action="store_true", help="写入后不重载 nginx")
    _leaf(gs, "quota-list", cmd_site_quota_list, "site.quota-list",
          "列出全部已设置的站点配额")
    p = _leaf(gs, "quota-hard-status", cmd_site_quota_hard_status,
              "site.quota-hard-status", "查看 cgroup 硬限制后端 / helper / unit 状态（只读）")
    p.add_argument("target", nargs="?", default="",
                   help="可选站点标识：附带查看该站点 unit 的当前属性")
    p = _leaf(gs, "quota-disk-probe", cmd_site_quota_disk_probe,
              "site.quota-disk-probe", "只读探测 docroot 的文件系统是否支持 project quota")
    p.add_argument("--docroot", default="", help="站点文档根目录的绝对路径")
    p = _leaf(gs, "quota-disk-status", cmd_site_quota_disk_status,
              "site.quota-disk-status", "只读查看 project quota 用量报表")
    p.add_argument("--docroot", default="", help="站点文档根目录的绝对路径")

    # 每站点 FPM pool（ADR 44；默认 fpm_pool_backend=off）
    _leaf(gs, "pool-status", cmd_site_pool_status, "site.pool-status",
          "查看 FPM pool 后端与已登记的站点 pool（只读）")
    p = _leaf(gs, "pool-get", cmd_site_pool_get, "site.pool-get",
              "查看单个站点的独立 FPM pool")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p = _leaf(gs, "pool-set", cmd_site_pool_set, "site.pool-set",
              "为站点写独立 PHP-FPM pool 并切换 fastcgi_pass（需 fpm_pool_backend=file）")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p.add_argument("--php", required=True, help="PHP 版本名（决定 reload 哪个 FPM 单元）")
    p.add_argument("--max-children", dest="max_children", type=int, default=5,
                   help="pm.max_children（默认 5）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p.add_argument("--no-reload", action="store_true",
                   help="写完不 reload php-fpm / nginx")
    p = _leaf(gs, "pool-clear", cmd_site_pool_clear, "site.pool-clear",
              "删除站点的独立 FPM pool（可选 --php 把 fastcgi 切回版本默认）")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    p.add_argument("--php", default="", help="清除后切回该 PHP 版本的默认 socket/端口")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p.add_argument("--no-reload", action="store_true",
                   help="删完不 reload php-fpm / nginx")

    # diag（一键体检 / 502 诊断，只读）
    g = sub.add_parser("diag", help="一键体检 / 502 诊断（只读）", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "site", cmd_diag_site, "diag.site", "诊断单个站点的 502 原因")
    p.add_argument("target", help="域名 / 配置文件名 / 配置文件路径")
    _leaf(gs, "all", cmd_diag_all, "diag.all", "对全部站点做只读体检")

    # hosts
    g = sub.add_parser("hosts", help="hosts 映射管理", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "status", cmd_hosts_status, "hosts.status", "查询域名映射")
    p.add_argument("domains", nargs="+", help="域名列表")
    p = _leaf(gs, "add", cmd_hosts_add, "hosts.add", "写入映射（只动 Gearbox 托管块）")
    p.add_argument("domains", nargs="+", help="域名列表")
    p.add_argument("--ip", default="127.0.0.1", help="目标 IP（默认 127.0.0.1）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "remove", cmd_hosts_remove, "hosts.remove", "移除托管块内的映射")
    p.add_argument("domains", nargs="+", help="域名列表")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(gs, "restore", cmd_hosts_restore, "hosts.restore",
              "用写入前的备份还原 hosts（整文件覆盖）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p.add_argument("--yes", action="store_true", help="确认覆盖当前 hosts")

