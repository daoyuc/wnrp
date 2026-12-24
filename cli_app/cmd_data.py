# -*- coding: utf-8 -*-
"""数据与开发辅助服务命令：adminer / mail / redis / mysql / sqlite / db。"""
import os

from core import modules
from core.i18n import t
from . import common as c
from .common import (
    COMMON,
    Result,
    _flag,
    _leaf,
    _mysql_dict,
    _php_target,
    _pick,
    _redis_dict,
    human_size,
    read_stdin_secret,
)


def cmd_adminer_status(a, r: Result) -> Result:
    from core import adminer
    st = adminer.status(c.new_config())
    r.data = st
    r.say(t("Adminer 文件：{path}（{state}）", path=st["file"],
            state=t("已安装") if st["installed"] else t("未安装")))
    r.say(t("托管站点：{site}", site=st["server_name"] or t("（未托管）")))
    r.say(t("访问地址：{url}", url=st["url"]))
    return r


def cmd_adminer_install(a, r: Result) -> Result:
    from core import adminer
    cfg = c.new_config()
    res = adminer.install(cfg, domain=a.domain, php=getattr(a, "php", None),
                          hosts=a.hosts, dry_run=a.dry_run)
    r.ok = bool(res.get("ok"))
    r.data = res
    if not res.get("ok"):
        r.data["error"] = res.get("message", "")
    r.say(res.get("message", ""))
    for s in res.get("steps", []):
        mark = "·" if s.get("skip") else ("✓" if s.get("ok") else "✗")
        r.say(f"  {mark} [{s.get('tag')}] {s.get('message', '')}")
    for w in res.get("warnings") or []:
        r.note(w)
    r.note(t("Adminer 具备写库能力，仅供本地开发使用。"))
    return r


def cmd_adminer_open(a, r: Result) -> Result:
    import webbrowser
    from core import adminer
    st = adminer.status(c.new_config())
    r.data = st
    if not st["installed"] or not st["hosted"]:
        r.note(t("Adminer 尚未安装或未托管站点，可先执行 adminer install。"))
    url = st["url"]
    try:
        opened = webbrowser.open(url)
    except Exception:  # noqa: BLE001
        opened = False
    r.say(t("访问地址：{url}", url=url))
    r.data["opened"] = bool(opened)
    return r


def cmd_mail_list(a, r: Result) -> Result:
    from core import mail_catcher
    mails = mail_catcher.list_mails(limit=a.limit)
    r.data = {"count": len(mails), "mail_dir": mail_catcher.mail_dir(), "mails": mails}
    if not mails:
        r.note(t("暂无捕获到的邮件（邮件目录：{dir}）", dir=mail_catcher.mail_dir()))
        return r
    for m in mails:
        r.say(f"{human_size(m['size'])}  {m['subject'] or t('（无主题）')}")
        r.say(f"    from {m['from'] or '—'}  →  {m['to'] or '—'}")
        r.say(f"    {m['name']}")
    return r


def cmd_mail_show(a, r: Result) -> Result:
    from core import mail_catcher
    mails = mail_catcher.list_mails(limit=100000)
    if not mails:
        return r.fail(t("暂无捕获到的邮件"))
    target = (a.target or "latest").strip()
    if target.lower() in ("latest", ""):
        m = mails[0]
    else:
        hits = [x for x in mails if x["name"] == target or x["file"] == target]
        if not hits:
            return r.fail(t("未找到邮件：{name}", name=target),
                          available=[x["name"] for x in mails[:10]])
        m = hits[0]
    r.data = {**m, "content": mail_catcher.read_mail(m["file"])}
    r.say(m["file"])
    r.say(r.data["content"])
    return r


def cmd_mail_clear(a, r: Result) -> Result:
    from core import mail_catcher
    if not a.yes:
        return r.fail(t("清空捕获到的邮件需加 --yes 确认"))
    n = mail_catcher.clear_mails()
    r.data = {"removed": n, "mail_dir": mail_catcher.mail_dir()}
    r.say(t("已清空 {n} 封邮件", n=n))
    return r


def cmd_mail_status(a, r: Result) -> Result:
    from core import mail_catcher
    _, v = _php_target(a, r)
    if v is None:
        return r
    st = mail_catcher.status(v)
    r.data = {**st, "php": v.name}
    r.say(t("[{name}] 邮件捕获：{state}", name=v.name,
            state=t("已开启") if st["enabled"] else t("未开启")))
    if st["mode"] == "smtp":
        r.say(t("捕获方式：SMTP 127.0.0.1:{port}（服务{state}；随 Gearbox 运行）",
                port=st["sink_port"],
                state=t("运行中") if st["sink_running"] else t("未运行")))
    else:
        r.say(t("捕获方式：sendmail_path 垫片脚本"))
    r.say(t("邮件目录：{dir}（已捕获 {n} 封）", dir=st["mail_dir"], n=st["count"]))
    if st["current"]:
        r.say(st["current"] if st["mode"] == "smtp" else f"sendmail_path = {st['current']}")
    return r


def _mail_toggle(a, r: Result, on: bool) -> Result:
    from core import mail_catcher
    _, v = _php_target(a, r)
    if v is None:
        return r
    ok, msg, backup = (mail_catcher.enable(v) if on else mail_catcher.disable(v))
    r.ok = bool(ok)
    r.data = {"php": v.name, "enabled": on, "backup": backup,
              "mail_dir": mail_catcher.mail_dir()}
    if not ok:
        r.data["error"] = msg
    r.say(msg)
    return r


def cmd_mail_enable(a, r: Result) -> Result:
    return _mail_toggle(a, r, True)


def cmd_mail_disable(a, r: Result) -> Result:
    return _mail_toggle(a, r, False)


_REDIS_DANGEROUS = {"FLUSHALL", "FLUSHDB", "SHUTDOWN", "SLAVEOF",
                    "REPLICAOF", "DEBUG"}


def cmd_redis_list(a, r: Result) -> Result:
    cfg = c.new_config()
    if not modules.is_enabled("redis", cfg):
        return r.fail("Redis 模块已停用（settings.disabled_modules），"
                      "如需使用请在 GUI 设置页启用或 config set settings.disabled_modules []")
    from core.redis_manager import RedisManager
    mgr = RedisManager(config=cfg)
    insts = mgr.refresh_instances()
    r.data = {"count": len(insts), "instances": [_redis_dict(i, mgr) for i in insts]}
    for i in insts:
        d = _redis_dict(i, mgr)
        r.say(f"{'●' if d['running'] else '○'} {d['name']} · 端口 {d['port']} · {d['version']}")
    return r


def _redis_target(a, r: Result):
    cfg = c.new_config()
    if not modules.is_enabled("redis", cfg):
        return None, r.fail("Redis 模块已停用（settings.disabled_modules）")
    from core.redis_manager import RedisManager
    mgr = RedisManager(config=cfg)
    inst = _pick(mgr.refresh_instances(), a.name, r, "Redis")
    return mgr, inst


def cmd_redis_status(a, r: Result) -> Result:
    mgr, inst = _redis_target(a, r)
    if inst is None:
        return r
    r.data = _redis_dict(inst)
    r.say(f"{'●' if r.data['running'] else '○'} {inst.name} · 端口 {inst.port} · "
          f"{r.data['version']}")
    return r


def _redis_action(a, r: Result, action: str) -> Result:
    mgr, inst = _redis_target(a, r)
    if inst is None:
        return r
    try:
        msg = getattr(mgr, action)(inst)
    except Exception as e:  # noqa: BLE001
        return r.fail(f"Redis {action} 失败：{e}")
    running, pids = mgr.get_status(inst)
    r.data = {"name": inst.name, "action": action, "message": msg,
              "running": running, "pids": pids}
    r.say(msg or f"Redis {action} 完成")
    r.say(f"当前状态：{'运行中' if running else '已停止'}")
    failed = (
        (action in ("start", "restart") and not running)
        or (action == "stop" and running)
    )
    if failed:
        return r.fail(msg or f"Redis {action} 失败",
                      name=inst.name, action=action, running=running, pids=pids)
    return r


def cmd_redis_start(a, r: Result) -> Result:
    return _redis_action(a, r, "start")


def cmd_redis_stop(a, r: Result) -> Result:
    return _redis_action(a, r, "stop")


def cmd_redis_restart(a, r: Result) -> Result:
    return _redis_action(a, r, "restart")


def cmd_redis_ping(a, r: Result) -> Result:
    mgr, inst = _redis_target(a, r)
    if inst is None:
        return r
    out = mgr.ping(inst)
    r.ok = "PONG" in (out or "").upper()
    r.data = {"name": inst.name, "output": out, "ok": r.ok}
    if not r.ok:
        r.data["error"] = "PING 未返回 PONG"
    r.say(out.strip())
    return r


def cmd_redis_cmd(a, r: Result) -> Result:
    mgr, inst = _redis_target(a, r)
    if inst is None:
        return r
    cmd = (a.redis_command or "").strip()
    if not cmd:
        return r.fail("请提供 Redis 命令（--command，或用 -- <命令>）")
    head = cmd.split()[0].upper()
    if head in _REDIS_DANGEROUS and not a.force:
        return r.fail(f"命令 {head} 属高危操作，需显式加 --force 才会执行",
                      command=cmd)
    if a.dry_run:
        r.data = {"dry_run": True, "name": inst.name, "db": a.db, "command": cmd}
        r.say(f"[dry-run] redis-cli -p {inst.port} -n {a.db} <<< {cmd}")
        return r
    try:
        out = mgr.run_command(inst, db=a.db, command=cmd)
    except Exception as e:  # noqa: BLE001
        return r.fail(f"执行失败：{e}")
    r.data = {"name": inst.name, "port": inst.port, "db": a.db,
              "command": cmd, "output": out}
    r.say(out.strip() or "（无输出）")
    return r


def cmd_mysql_list(a, r: Result) -> Result:
    cfg = c.new_config()
    if not modules.is_enabled("mysql", cfg):
        return r.fail("MySQL 模块已停用（settings.disabled_modules）")
    from core.mysql_manager import MysqlManager
    mgr = MysqlManager(config=cfg)
    insts = mgr.refresh_instances()
    r.data = {"count": len(insts), "instances": [_mysql_dict(i, mgr) for i in insts]}
    for i in insts:
        d = _mysql_dict(i, mgr)
        r.say(f"{'●' if d['running'] else '○'} {d['name']} · 端口 {d['port']} · "
              f"{d['mode']} · {d['version']}")
    return r


def _mysql_target(a, r: Result):
    cfg = c.new_config()
    if not modules.is_enabled("mysql", cfg):
        return None, r.fail("MySQL 模块已停用（settings.disabled_modules）")
    from core.mysql_manager import MysqlManager
    mgr = MysqlManager(config=cfg)
    inst = _pick(mgr.refresh_instances(), a.name, r, "MySQL")
    return mgr, inst


def _mysql_action(a, r: Result, action: str) -> Result:
    mgr, inst = _mysql_target(a, r)
    if inst is None:
        return r
    try:
        msg = getattr(mgr, action)(inst)
    except Exception as e:  # noqa: BLE001
        return r.fail(f"MySQL {action} 失败：{e}")
    running, pids = mgr.get_status(inst)
    r.data = {"name": inst.name, "action": action, "message": msg,
              "running": running, "pids": pids, "mode": inst.mode}
    r.say(msg or f"MySQL {action} 完成")
    r.say(f"当前状态：{'运行中' if running else '已停止'}")
    return r


def cmd_mysql_start(a, r: Result) -> Result:
    return _mysql_action(a, r, "start")


def cmd_mysql_stop(a, r: Result) -> Result:
    return _mysql_action(a, r, "stop")


def cmd_mysql_restart(a, r: Result) -> Result:
    return _mysql_action(a, r, "restart")


def cmd_mysql_status(a, r: Result) -> Result:
    mgr, inst = _mysql_target(a, r)
    if inst is None:
        return r
    r.data = _mysql_dict(inst)
    r.say(f"{'●' if r.data['running'] else '○'} {inst.name} · 端口 {inst.port} · "
          f"{inst.mode}")
    return r


def cmd_mysql_log(a, r: Result) -> Result:
    mgr, inst = _mysql_target(a, r)
    if inst is None:
        return r
    path = mgr.error_log_path(inst)
    if not path or not os.path.isfile(path):
        return r.fail("未找到错误日志：" + str(path))
    text = mgr.tail_error_log(inst, max_lines=a.lines)
    r.data = {"name": inst.name, "file": path, "lines": a.lines, "content": text}
    r.say(text)
    return r


def _sqlite_open(path: str):
    from core.sqlite_manager import SqliteManager
    mgr = SqliteManager()  # 不传 config：避免写入 settings.sqlite_last_db
    mgr.open(path)
    return mgr


def cmd_sqlite_tables(a, r: Result) -> Result:
    import sqlite3
    try:
        mgr = _sqlite_open(a.path)
    except (OSError, ValueError, sqlite3.Error) as e:
        return r.fail(str(e))
    try:
        tabs = mgr.tables()
        items = []
        for t in tabs:
            items.append({"name": t.name, "kind": t.kind,
                          "rows": mgr.count_rows(t.name) if t.kind == "table" else None})
        r.data = {"path": mgr.path, "count": len(items), "tables": items}
        for i in items:
            r.say(f"  {i['kind']:5s} {i['name']}" +
                  (f"  （{i['rows']} 行）" if i["rows"] is not None else ""))
    except sqlite3.Error as e:
        return r.fail(f"读取失败：{e}")
    finally:
        mgr.close()
    return r


def cmd_sqlite_columns(a, r: Result) -> Result:
    import sqlite3
    try:
        mgr = _sqlite_open(a.path)
    except (OSError, ValueError, sqlite3.Error) as e:
        return r.fail(str(e))
    try:
        cols = mgr.columns(a.table)
        r.data = {"path": mgr.path, "table": a.table,
                  "columns": [{"name": c.name, "type": c.type, "notnull": c.notnull,
                               "pk": c.pk, "default": c.default} for c in cols]}
        for c in cols:
            r.say(f"  {c.name} {c.type}"
                  + (" NOT NULL" if c.notnull else "")
                  + (" PK" if c.pk else "")
                  + (f" DEFAULT {c.default}" if c.default else ""))
    except sqlite3.Error as e:
        return r.fail(f"读取失败：{e}")
    finally:
        mgr.close()
    return r


def cmd_sqlite_query(a, r: Result) -> Result:
    import sqlite3
    try:
        mgr = _sqlite_open(a.path)
    except (OSError, ValueError, sqlite3.Error) as e:
        return r.fail(str(e))
    from core.sqlite_manager import format_value
    try:
        res = mgr.query(a.sql, limit=a.limit, offset=a.offset)
    except ValueError as e:
        return r.fail(str(e))
    except sqlite3.Error as e:
        return r.fail(f"查询失败：{e}")
    finally:
        mgr.close()
    rows = [[format_value(v) for v in row] for row in res.rows]
    r.data = {"path": a.path, "columns": res.columns, "rows": rows,
              "truncated": res.truncated, "elapsed_ms": round(res.elapsed, 1),
              "row_count": len(rows)}
    if not _flag(a, "json", False):
        r.say(" | ".join(res.columns))
        for row in rows:
            r.say(" | ".join(row))
        r.say(f"（{len(rows)} 行" + ("，结果已截断" if res.truncated else "") + "）")
    if res.truncated:
        r.note(f"结果超过 limit={a.limit}，已截断；可用 --limit / --offset 翻页")
    return r


# --------------------------------------------------------------------------- #
# db（连接 / 只读浏览 / 审计；凭据独立存 db_connections.json，见 ADR 28）
# --------------------------------------------------------------------------- #
def _db_password(a) -> str:
    return read_stdin_secret(getattr(a, "password_stdin", False))


def _db_conn_fields(a, *, require_engine: bool = False) -> dict:
    """从 argparse 命名空间抽出非空连接字段（update 时未传的不算）。"""
    data = {}
    for key, attr in (
        ("name", "name"),
        ("engine", "engine"),
        ("host", "host"),
        ("user", "user"),
        ("database", "database"),
        ("socket", "socket"),
        ("path", "path"),
        ("mysql_cli", "mysql_cli"),
        ("ssh_host", "ssh_host"),
        ("ssh_user", "ssh_user"),
        ("ssh_auth", "ssh_auth"),
        ("ssh_key_path", "ssh_key_path"),
        ("access_mode", "access"),
    ):
        val = getattr(a, attr, None)
        if val is None:
            continue
        data[key] = val
    port = getattr(a, "port", None)
    if port is not None:
        data["port"] = port
    ssh_port = getattr(a, "ssh_port", None)
    if ssh_port is not None:
        data["ssh_port"] = ssh_port
    if getattr(a, "ssh", None) is not None:
        data["ssh_enabled"] = bool(a.ssh)
    if require_engine and "engine" not in data:
        data["engine"] = "mysql"
    return data


def _db_call(r: Result, fn, *args, **kwargs) -> Result:
    """统一把 facade 的 KeyError / ValueError / DriverError 转成 Result.fail。"""
    from core.db.base import DriverError
    try:
        r.data = fn(*args, **kwargs)
    except KeyError as e:
        return r.fail(str(e))
    except ValueError as e:
        return r.fail(str(e))
    except DriverError as e:
        return r.fail(str(e), error_kind=e.kind)
    return r


def cmd_db_conn_list(a, r: Result) -> Result:
    from core.db import facade
    out = facade.list_connections()
    r.data = out
    for c in out.get("connections") or []:
        eng = c.get("engine") or "?"
        mode = c.get("access_mode") or "readonly"
        if eng == "sqlite":
            r.say(f"{c.get('name')} · sqlite · {c.get('path') or '—'} · {mode}")
        else:
            ssh_tag = (
                f" · via {c.get('ssh_user') or '?'}@{c.get('ssh_host')}"
                if c.get("ssh_enabled") and c.get("ssh_host") else ""
            )
            r.say(f"{c.get('name')} · mysql · "
                  f"{c.get('user') or '?'}@{c.get('host')}:{c.get('port')}"
                  + (f"/{c.get('database')}" if c.get("database") else "")
                  + ssh_tag + f" · {mode}")
    if not out.get("connections"):
        r.say("（无连接）")
    if out.get("mysql_cli"):
        r.note(f"mysql 客户端：{out['mysql_cli']}")
    return r


def cmd_db_conn_suggest(a, r: Result) -> Result:
    from core.db import facade
    out = facade.suggest_local_mysql()
    r.data = out
    for item in out.get("items") or []:
        flag = "running" if item.get("running") else "stopped"
        r.say(f"{item.get('name')} · {item.get('host')}:{item.get('port')} "
              f"· {flag} · instance={item.get('instance')}")
    if not out.get("items"):
        r.say("（未发现本机 MySQL 实例）")
        if out.get("error"):
            r.note(out["error"])
    return r


def cmd_db_conn_add(a, r: Result) -> Result:
    from core.db import facade
    fields = _db_conn_fields(a, require_engine=True)
    if not fields.get("name"):
        return r.fail(t("连接名称不合法"))
    if fields.get("engine") == "sqlite" and not fields.get("path"):
        return r.fail(t("SQLite 连接需要数据库文件路径"))
    if fields.get("engine") != "sqlite" and not fields.get("user"):
        # add 必填 user；缺省 root 对本地开发更友好
        fields.setdefault("user", "root")
    res = _db_call(
        r, facade.add_connection, fields,
        password=_db_password(a),
        ssh_password=read_stdin_secret(bool(getattr(a, "ssh_password_stdin", False))),
        ssh_passphrase=read_stdin_secret(bool(getattr(a, "ssh_passphrase_stdin", False))),
        dry_run=bool(a.dry_run),
        confirm=bool(getattr(a, "yes", False)),
    )
    if not res.ok:
        return res
    conn = (r.data or {}).get("connection") or {}
    if (r.data or {}).get("dry_run"):
        r.say(f"[dry-run] 将新增连接 {conn.get('name')}（{conn.get('engine')}）")
    else:
        r.say(f"已新增连接 {conn.get('name')}（id={conn.get('id')}）")
    return r


def cmd_db_conn_update(a, r: Result) -> Result:
    from core.db import facade
    fields = _db_conn_fields(a)
    pwd = _db_password(a) if getattr(a, "password_stdin", False) else None
    ssh_pwd = read_stdin_secret(True) if getattr(a, "ssh_password_stdin", False) else None
    ssh_pp = read_stdin_secret(True) if getattr(a, "ssh_passphrase_stdin", False) else None
    if not fields and pwd is None and ssh_pwd is None and ssh_pp is None:
        return r.fail(t("请至少指定一个要更新的字段"))
    res = _db_call(
        r, facade.update_connection, a.target, fields,
        password=pwd, ssh_password=ssh_pwd, ssh_passphrase=ssh_pp,
        dry_run=bool(a.dry_run),
        confirm=bool(getattr(a, "yes", False)),
    )
    if not res.ok:
        return res
    conn = (r.data or {}).get("connection") or {}
    if (r.data or {}).get("dry_run"):
        r.say(f"[dry-run] 将更新连接 {conn.get('name')}")
    else:
        r.say(f"已更新连接 {conn.get('name')}")
    return r


def cmd_db_conn_remove(a, r: Result) -> Result:
    from core.db import facade
    res = _db_call(r, facade.remove_connection, a.target,
                   yes=bool(a.yes), dry_run=bool(a.dry_run))
    if not res.ok:
        return res
    conn = (r.data or {}).get("connection") or {}
    if (r.data or {}).get("dry_run"):
        r.say(f"[dry-run] 将删除连接 {conn.get('name')}")
    else:
        r.say(f"已删除连接 {conn.get('name')}")
    return r


def cmd_db_conn_test(a, r: Result) -> Result:
    from core.db import facade
    from core.db.base import DriverError
    try:
        out = facade.test_connection(
            a.target, password=_db_password(a),
            trust_ssh=bool(getattr(a, "trust_ssh_host", False)),
        )
    except KeyError as e:
        return r.fail(str(e))
    except DriverError as e:
        return r.fail(str(e), error_kind=e.kind)
    r.data = out
    if not out.get("ok"):
        return r.fail(out.get("error") or t("连接测试失败"),
                      error_kind=out.get("error_kind") or "failed")
    conn = out.get("connection") or {}
    r.say(f"连接成功 · {conn.get('name')} · {out.get('elapsed_ms')} ms"
          + (f" · {out.get('server')}" if out.get("server") else "")
          + (f" · {out.get('path')}" if out.get("path") else ""))
    return r


def cmd_db_databases(a, r: Result) -> Result:
    from core.db import facade
    res = _db_call(r, facade.list_databases, a.conn,
                   include_system=bool(a.include_system),
                   password=_db_password(a))
    if not res.ok:
        return res
    names = (r.data or {}).get("databases") or []
    for name in names:
        r.say(name)
    r.data["count"] = len(names)
    return r


def cmd_db_tables(a, r: Result) -> Result:
    from core.db import facade
    res = _db_call(r, facade.list_tables, a.conn,
                   database=a.database or "",
                   password=_db_password(a))
    if not res.ok:
        return res
    tables = (r.data or {}).get("tables") or []
    for tbl in tables:
        extra = []
        if tbl.get("kind") and tbl["kind"] != "table":
            extra.append(tbl["kind"])
        if tbl.get("engine"):
            extra.append(tbl["engine"])
        if tbl.get("rows_approx") is not None:
            extra.append(f"~{tbl['rows_approx']} rows")
        suffix = f"  ({', '.join(extra)})" if extra else ""
        r.say(f"{tbl.get('name')}{suffix}")
    r.data["count"] = len(tables)
    return r


def cmd_db_columns(a, r: Result) -> Result:
    from core.db import facade
    res = _db_call(r, facade.list_columns, a.conn, a.table,
                   database=a.database or "",
                   password=_db_password(a))
    if not res.ok:
        return res
    for col in (r.data or {}).get("columns") or []:
        flags = []
        if col.get("primary_key"):
            flags.append("PK")
        if not col.get("nullable", True):
            flags.append("NOT NULL")
        if col.get("extra"):
            flags.append(col["extra"])
        flag_s = (" " + " ".join(flags)) if flags else ""
        r.say(f"  {col.get('name')} {col.get('type') or ''}{flag_s}")
    return r


def cmd_db_query(a, r: Result) -> Result:
    from core.db import facade
    from core.db.base import DriverError
    pwd = _db_password(a)
    try:
        if a.sql:
            out = facade.query_sql(
                a.conn, a.sql, database=a.database or "", limit=a.limit, password=pwd,
            )
        elif a.table:
            out = facade.select_rows(
                a.conn, a.table,
                database=a.database or "",
                filters=a.filter or "",
                order=a.order or "",
                limit=a.limit,
                offset=a.offset,
                password=pwd,
            )
        else:
            return r.fail(t("请指定 --table 或 --sql"))
    except KeyError as e:
        return r.fail(str(e))
    except ValueError as e:
        return r.fail(str(e))
    except DriverError as e:
        return r.fail(str(e), error_kind=e.kind)
    r.data = out
    cols = out.get("columns") or []
    rows = out.get("rows") or []
    if not _flag(a, "json", False):
        if cols:
            r.say(" | ".join(str(c) for c in cols))
        for row in rows:
            r.say(" | ".join("" if v is None else str(v) for v in row))
        r.say(f"（{len(rows)} 行"
              + ("，结果已截断" if out.get("truncated") else "")
              + f"，{out.get('elapsed_ms')} ms）")
    if out.get("truncated"):
        r.note(f"结果超过 limit={a.limit}，已截断；可用 --limit / --offset 翻页")
    return r


def _kv_pairs(items, flag: str) -> dict:
    """解析重复的 COL=VAL 参数；值可为空串（按 split 第一个 = 切分）。"""
    out: dict = {}
    for raw in items or []:
        if "=" not in raw:
            raise ValueError(t("{flag} 格式应为 COL=VAL：{raw}", flag=flag, raw=raw))
        col, val = raw.split("=", 1)
        col = col.strip()
        if not col:
            raise ValueError(t("{flag} 缺少列名：{raw}", flag=flag, raw=raw))
        if col in out:
            raise ValueError(t("重复的列：{col}", col=col))
        out[col] = val
    return out


def _say_write_result(r: Result) -> Result:
    d = r.data or {}
    if d.get("dry_run"):
        r.say(t("[dry-run] 未执行。将执行：{sql}", sql=d.get("sql") or ""))
        if d.get("full_table"):
            r.note(t("该语句将影响整张表"))
        return r
    r.say(t("已执行 · 影响 {n} 行 · {ms} ms",
            n=d.get("affected_rows"), ms=d.get("duration_ms")))
    for w in d.get("warnings") or []:
        r.note(w)
    return r


def cmd_db_write_sql(a, r: Result) -> Result:
    from core.db import facade
    res = _db_call(
        r, facade.execute_sql_write, a.conn, a.sql,
        database=a.database or "",
        password=_db_password(a),
        confirm=bool(a.yes),
        dry_run=bool(a.dry_run),
        allow_full_table=bool(a.allow_full_table),
        trust_ssh=bool(getattr(a, "trust_ssh_host", False)),
    )
    if not res.ok:
        return res
    return _say_write_result(r)


def cmd_db_row_update(a, r: Result) -> Result:
    from core.db import facade
    try:
        pk = _kv_pairs(a.pk, "--pk")
        values = _kv_pairs(a.sets, "--set")
    except ValueError as e:
        return r.fail(str(e))
    for col in a.set_null or []:
        col = (col or "").strip()
        if not col:
            return r.fail(t("--set-null 缺少列名"))
        if col in values:
            return r.fail(t("同一列不能同时 --set 与 --set-null：{col}", col=col))
        values[col] = None
    if not pk:
        return r.fail(t("请用 --pk COL=VAL 指定主键列（须覆盖全部主键列）"))
    if not values:
        return r.fail(t("请用 --set COL=VAL 或 --set-null COL 指定要修改的列"))
    res = _db_call(
        r, facade.update_row, a.conn, a.table,
        database=a.database or "",
        pk=pk, values=values,
        password=_db_password(a),
        confirm=bool(a.yes),
        dry_run=bool(a.dry_run),
        trust_ssh=bool(getattr(a, "trust_ssh_host", False)),
    )
    if not res.ok:
        return res
    return _say_write_result(r)


def cmd_db_row_delete(a, r: Result) -> Result:
    from core.db import facade
    try:
        pk = _kv_pairs(a.pk, "--pk")
    except ValueError as e:
        return r.fail(str(e))
    if not pk:
        return r.fail(t("请用 --pk COL=VAL 指定主键列（须覆盖全部主键列）"))
    res = _db_call(
        r, facade.delete_rows, a.conn, a.table,
        database=a.database or "",
        pks=[pk],
        password=_db_password(a),
        confirm=bool(a.yes),
        dry_run=bool(a.dry_run),
        trust_ssh=bool(getattr(a, "trust_ssh_host", False)),
    )
    if not res.ok:
        return res
    return _say_write_result(r)


def cmd_db_audit_list(a, r: Result) -> Result:
    from core.db import facade
    out = facade.list_audit(limit=a.limit, kind=a.kind or "",
                            conn_id=a.conn or "")
    r.data = out
    for e in out.get("entries") or []:
        r.say(f"{e.get('ts')} · {e.get('kind')} · "
              f"{e.get('conn_name') or e.get('conn_id') or '—'} · "
              f"{e.get('result')}"
              + (f" · {e.get('preview')}" if e.get("preview") else ""))
    if not out.get("entries"):
        r.say("（无审计记录）")
    return r


def register_mail_adminer(sub) -> None:
    # adminer（数据库 GUI，F9）
    g = sub.add_parser("adminer", help="Adminer 数据库 GUI（单文件托管）", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "status", cmd_adminer_status, "adminer.status", "查看 Adminer 安装 / 托管状态")
    p = _leaf(gs, "install", cmd_adminer_install, "adminer.install",
              "下载 Adminer 并托管为站点（默认 adminer.test）")
    p.add_argument("--domain", default="adminer.test", help="站点域名（默认 adminer.test）")
    p.add_argument("--php", help="用于托管站点的 PHP 版本名（默认最新 / 在跑的）")
    p.add_argument("--hosts", action="store_true", help="同时写入 hosts（可能需要系统授权）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    _leaf(gs, "open", cmd_adminer_open, "adminer.open", "在浏览器打开 Adminer")

    # mail（邮件捕获 .eml，F11：Unix 用 sendmail_path 垫片，Windows 用内置 SMTP sink）
    g = sub.add_parser("mail", help="邮件捕获（.eml 落盘：Unix 走 sendmail_path，Windows 走 SMTP sink）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "list", cmd_mail_list, "mail.list", "列出捕获到的邮件")
    p.add_argument("--limit", type=int, default=50, help="最多列出多少封（默认 50）")
    p = _leaf(gs, "show", cmd_mail_show, "mail.show", "查看邮件原文（默认最新一封）")
    p.add_argument("target", nargs="?", default="latest", help="邮件文件名 / 路径，或 latest")
    p = _leaf(gs, "clear", cmd_mail_clear, "mail.clear", "清空捕获到的邮件（需 --yes）")
    p.add_argument("--yes", action="store_true", help="确认清空")
    p = _leaf(gs, "status", cmd_mail_status, "mail.status", "查看某版本的邮件捕获状态")
    p.add_argument("name", help="版本名，如 php82 / 8.2 / 82")
    for act, fn, hlp in (("enable", cmd_mail_enable,
                          "为该版本开启邮件捕获（Unix 写 sendmail_path / Windows 写 SMTP）"),
                         ("disable", cmd_mail_disable, "关闭邮件捕获并还原原有设置")):
        p = _leaf(gs, act, fn, f"mail.{act}", hlp)
        p.add_argument("name", help="版本名")


def register_stores(sub) -> None:
    # redis
    g = sub.add_parser("redis", help="Redis 管理", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "list", cmd_redis_list, "redis.list", "列出实例")
    p = _leaf(gs, "status", cmd_redis_status, "redis.status", "实例状态")
    p.add_argument("name", nargs="?", default="", help="实例名（默认第一个）")
    for act, fn, hlp in (("start", cmd_redis_start, "启动实例"),
                         ("stop", cmd_redis_stop, "停止实例"),
                         ("restart", cmd_redis_restart, "重启实例")):
        p = _leaf(gs, act, fn, f"redis.{act}", hlp)
        p.add_argument("name", nargs="?", default="", help="实例名（默认第一个）")
    p = _leaf(gs, "ping", cmd_redis_ping, "redis.ping", "PING 测试")
    p.add_argument("name", nargs="?", default="", help="实例名（默认第一个）")
    p = _leaf(gs, "cmd", cmd_redis_cmd, "redis.cmd", "执行单条命令")
    p.add_argument("name", nargs="?", default="", help="实例名（默认第一个）")
    p.add_argument("--command", dest="redis_command", help="Redis 命令，如 'GET foo'")
    p.add_argument("--db", type=int, default=0, help="逻辑库 0-15（默认 0）")
    p.add_argument("--force", action="store_true",
                   help="允许高危命令（FLUSHALL/FLUSHDB/SHUTDOWN 等）")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")

    # mysql
    g = sub.add_parser("mysql", help="MySQL 管理", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "list", cmd_mysql_list, "mysql.list", "列出实例")
    p = _leaf(gs, "status", cmd_mysql_status, "mysql.status", "实例状态")
    p.add_argument("name", nargs="?", default="", help="实例名（默认第一个）")
    for act, fn, hlp in (("start", cmd_mysql_start, "启动实例"),
                         ("stop", cmd_mysql_stop, "停止实例"),
                         ("restart", cmd_mysql_restart, "重启实例")):
        p = _leaf(gs, act, fn, f"mysql.{act}", hlp)
        p.add_argument("name", nargs="?", default="", help="实例名（默认第一个）")
    p = _leaf(gs, "log", cmd_mysql_log, "mysql.log", "查看错误日志尾部")
    p.add_argument("name", nargs="?", default="", help="实例名（默认第一个）")
    p.add_argument("--lines", type=int, default=100, help="尾部行数（默认 100）")


def register_databases(sub) -> None:
    # sqlite
    g = sub.add_parser("sqlite", help="SQLite 只读查询", parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(gs, "tables", cmd_sqlite_tables, "sqlite.tables", "列出表 / 视图")
    p.add_argument("path", help="数据库文件路径")
    p = _leaf(gs, "columns", cmd_sqlite_columns, "sqlite.columns", "查看表结构")
    p.add_argument("path", help="数据库文件路径")
    p.add_argument("table", help="表名")
    p = _leaf(gs, "query", cmd_sqlite_query, "sqlite.query",
              "执行只读查询（SELECT / WITH / PRAGMA / EXPLAIN / VALUES）")
    p.add_argument("path", help="数据库文件路径")
    p.add_argument("sql", help="SQL 语句（建议加引号）")
    p.add_argument("--limit", type=int, default=200, help="返回行数上限（默认 200）")
    p.add_argument("--offset", type=int, default=0, help="跳过前 N 行")

    # db（数据库连接 / 只读浏览 / 审计；凭据独立存 db_connections.json，见 ADR 28）
    g = sub.add_parser(
        "db",
        help="数据库连接与浏览（MySQL / SQLite；默认只读，读写模式下可写入，见 ADR 47）",
        parents=[COMMON],
    )
    objs = g.add_subparsers(dest="object", metavar="<object>")

    cg = objs.add_parser("conn", help="连接配置 / 测试")
    cs = cg.add_subparsers(dest="action", metavar="<action>")
    _leaf(cs, "list", cmd_db_conn_list, "db.conn.list", "列出已保存连接")
    _leaf(cs, "suggest", cmd_db_conn_suggest, "db.conn.suggest",
          "根据本机 MySQL 实例给出可添加的连接草稿")
    p = _leaf(cs, "add", cmd_db_conn_add, "db.conn.add",
              "新增连接（密码从 stdin 读，不进命令行历史）")
    p.add_argument("--name", required=True, help="连接名称")
    p.add_argument("--engine", choices=["mysql", "sqlite"], default="mysql",
                   help="引擎（默认 mysql）")
    p.add_argument("--host", default=None, help="主机（mysql，默认 127.0.0.1）")
    p.add_argument("--port", type=int, default=None, help="端口（mysql，默认 3306）")
    p.add_argument("--user", default=None, help="用户名（mysql，默认 root）")
    p.add_argument("--database", default=None, help="默认数据库（mysql，可选）")
    p.add_argument("--socket", default=None, help="Unix socket（mysql，可选）")
    p.add_argument("--path", default=None, help="数据库文件路径（sqlite 必填）")
    p.add_argument("--mysql-cli", dest="mysql_cli", default=None,
                   help="mysql 客户端路径（可选）")
    p.add_argument("--password-stdin", action="store_true",
                   help="从 stdin 读取一行作为密码（避免进命令行历史）")
    p.add_argument("--ssh", dest="ssh", action="store_true", default=None,
                   help="启用 SSH 隧道连接（仅 mysql）")
    p.add_argument("--ssh-host", dest="ssh_host", default=None,
                   help="SSH 跳板主机地址")
    p.add_argument("--ssh-port", dest="ssh_port", type=int, default=None,
                   help="SSH 端口（默认 22）")
    p.add_argument("--ssh-user", dest="ssh_user", default=None,
                   help="SSH 用户名")
    p.add_argument("--ssh-auth", dest="ssh_auth", choices=["key", "password"],
                   default=None, help="SSH 认证方式（key 或 password，默认 key）")
    p.add_argument("--ssh-key-path", dest="ssh_key_path", default=None,
                   help="SSH 私钥路径")
    p.add_argument("--ssh-password-stdin", dest="ssh_password_stdin",
                   action="store_true", help="从 stdin 读取 SSH 密码")
    p.add_argument("--ssh-passphrase-stdin", dest="ssh_passphrase_stdin",
                   action="store_true", help="从 stdin 读取 SSH 私钥口令")
    p.add_argument("--access", choices=["readonly", "readwrite"], default=None,
                   help="访问模式（默认 readonly；readwrite 允许写入，需 --yes）")
    p.add_argument("--yes", action="store_true",
                   help="确认以读写模式新建连接（非 dry-run 时 readwrite 必需）")
    p.add_argument("--dry-run", action="store_true", help="只校验不写入")
    p = _leaf(cs, "update", cmd_db_conn_update, "db.conn.update", "更新连接字段")
    p.add_argument("target", help="连接名或 id")
    p.add_argument("--name", default=None, help="新名称")
    p.add_argument("--engine", choices=["mysql", "sqlite"], default=None,
                   help="引擎")
    p.add_argument("--host", default=None, help="主机")
    p.add_argument("--port", type=int, default=None, help="端口")
    p.add_argument("--user", default=None, help="用户名")
    p.add_argument("--database", default=None, help="默认数据库")
    p.add_argument("--socket", default=None, help="Unix socket")
    p.add_argument("--path", default=None, help="数据库文件路径（sqlite）")
    p.add_argument("--mysql-cli", dest="mysql_cli", default=None,
                   help="mysql 客户端路径")
    p.add_argument("--password-stdin", action="store_true",
                   help="从 stdin 读取一行作为新密码")
    p.add_argument("--ssh", dest="ssh", action="store_true", default=None,
                   help="启用 SSH 隧道连接")
    p.add_argument("--no-ssh", dest="ssh", action="store_false",
                   help="关闭 SSH 隧道连接")
    p.add_argument("--ssh-host", dest="ssh_host", default=None,
                   help="SSH 跳板主机地址")
    p.add_argument("--ssh-port", dest="ssh_port", type=int, default=None,
                   help="SSH 端口")
    p.add_argument("--ssh-user", dest="ssh_user", default=None,
                   help="SSH 用户名")
    p.add_argument("--ssh-auth", dest="ssh_auth", choices=["key", "password"],
                   default=None, help="SSH 认证方式（key 或 password）")
    p.add_argument("--ssh-key-path", dest="ssh_key_path", default=None,
                   help="SSH 私钥路径")
    p.add_argument("--ssh-password-stdin", dest="ssh_password_stdin",
                   action="store_true", help="从 stdin 读取新 SSH 密码")
    p.add_argument("--ssh-passphrase-stdin", dest="ssh_passphrase_stdin",
                   action="store_true", help="从 stdin 读取新 SSH 私钥口令")
    p.add_argument("--access", choices=["readonly", "readwrite"], default=None,
                   help="访问模式：readonly / readwrite（切到读写需 --yes）")
    p.add_argument("--yes", action="store_true",
                   help="确认切换为读写模式（非 dry-run 时切到 readwrite 必需）")
    p.add_argument("--dry-run", action="store_true", help="只报告将改什么")
    p = _leaf(cs, "remove", cmd_db_conn_remove, "db.conn.remove",
              "删除连接（需 --yes）")
    p.add_argument("target", help="连接名或 id")
    p.add_argument("--yes", action="store_true", help="确认删除")
    p.add_argument("--dry-run", action="store_true", help="只报告将做什么")
    p = _leaf(cs, "test", cmd_db_conn_test, "db.conn.test", "测试连接")
    p.add_argument("target", help="连接名或 id")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读，不落盘）")
    p.add_argument("--trust-ssh-host", dest="trust_ssh_host", action="store_true",
                   help="首次通过 SSH 隧道连接时确认并保存主机指纹")

    p = _leaf(objs, "databases", cmd_db_databases, "db.databases",
              "列出数据库（mysql；sqlite 固定为 main）")
    p.add_argument("--conn", required=True, help="连接名或 id")
    p.add_argument("--include-system", action="store_true",
                   help="包含 mysql / information_schema 等系统库")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读）")

    p = _leaf(objs, "tables", cmd_db_tables, "db.tables", "列出表 / 视图")
    p.add_argument("--conn", required=True, help="连接名或 id")
    p.add_argument("--database", default="", help="数据库名（mysql 必填，除非连接已带）")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读）")

    p = _leaf(objs, "columns", cmd_db_columns, "db.columns", "查看表结构")
    p.add_argument("--conn", required=True, help="连接名或 id")
    p.add_argument("--table", required=True, help="表名")
    p.add_argument("--database", default="", help="数据库名（mysql）")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读）")

    p = _leaf(objs, "query", cmd_db_query, "db.query",
              "只读查询（--table 筛选分页，或 --sql 自由只读语句）")
    p.add_argument("--conn", required=True, help="连接名或 id")
    p.add_argument("--table", default=None, help="表名（结构化查询）")
    p.add_argument("--database", default="", help="数据库名（mysql）")
    p.add_argument("--filter", default="",
                   help="列筛选，逗号分隔：col=eq:val,col2=like:%x%,col3=isnull")
    p.add_argument("--order", default="", help="排序：col 或 col desc")
    p.add_argument("--sql", default=None,
                   help="自由只读 SQL（仅 SELECT/SHOW/DESCRIBE/EXPLAIN/WITH）")
    p.add_argument("--limit", type=int, default=200, help="返回行数上限（默认 200）")
    p.add_argument("--offset", type=int, default=0, help="跳过前 N 行")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读）")

    # 写路径（ADR 47）：连接须为读写模式；每条写都先落审计，再执行
    wg = objs.add_parser("write", help="读写模式：执行单条 INSERT / UPDATE / DELETE（连接须为读写模式）")
    wsub = wg.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(wsub, "sql", cmd_db_write_sql, "db.write.sql",
              "执行单条写语句（每次只能一条；无 WHERE 的 UPDATE/DELETE 需 --allow-full-table）")
    p.add_argument("--conn", required=True, help="连接名或 id（须为读写模式）")
    p.add_argument("--sql", required=True, help="单条写语句（建议加引号）")
    p.add_argument("--database", default="", help="数据库名（mysql）")
    p.add_argument("--allow-full-table", action="store_true",
                   help="允许无 WHERE 的 UPDATE / DELETE（会影响整张表）")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读）")
    p.add_argument("--trust-ssh-host", dest="trust_ssh_host", action="store_true",
                   help="首次通过 SSH 隧道连接时确认并保存主机指纹")
    p.add_argument("--dry-run", action="store_true", help="只报告将执行的语句，不触库")
    p.add_argument("--yes", action="store_true", help="确认执行写操作")

    rg = objs.add_parser("row", help="行级编辑：按主键定位一行（连接须为读写模式）")
    rsub = rg.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(rsub, "update", cmd_db_row_update, "db.row.update",
              "按主键更新一行（只写 --set / --set-null 指定的列）")
    p.add_argument("--conn", required=True, help="连接名或 id（须为读写模式）")
    p.add_argument("--table", required=True, help="表名（须有主键）")
    p.add_argument("--database", default="", help="数据库名（mysql）")
    p.add_argument("--pk", action="append", default=[], metavar="COL=VAL",
                   help="主键列及值（可重复；须覆盖全部主键列）")
    p.add_argument("--set", dest="sets", action="append", default=[], metavar="COL=VAL",
                   help="要写入的列及新值（可重复）")
    p.add_argument("--set-null", dest="set_null", action="append", default=[],
                   metavar="COL", help="把列设为 NULL（可重复）")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读）")
    p.add_argument("--trust-ssh-host", dest="trust_ssh_host", action="store_true",
                   help="首次通过 SSH 隧道连接时确认并保存主机指纹")
    p.add_argument("--dry-run", action="store_true", help="只报告将执行的语句，不触库")
    p.add_argument("--yes", action="store_true", help="确认执行写操作")
    p = _leaf(rsub, "delete", cmd_db_row_delete, "db.row.delete",
              "按主键删除一行（多行请用 db write sql 写 WHERE）")
    p.add_argument("--conn", required=True, help="连接名或 id（须为读写模式）")
    p.add_argument("--table", required=True, help="表名（须有主键）")
    p.add_argument("--database", default="", help="数据库名（mysql）")
    p.add_argument("--pk", action="append", default=[], metavar="COL=VAL",
                   help="主键列及值（可重复；须覆盖全部主键列）")
    p.add_argument("--password-stdin", action="store_true",
                   help="临时覆盖密码（从 stdin 读）")
    p.add_argument("--trust-ssh-host", dest="trust_ssh_host", action="store_true",
                   help="首次通过 SSH 隧道连接时确认并保存主机指纹")
    p.add_argument("--dry-run", action="store_true", help="只报告将执行的语句，不触库")
    p.add_argument("--yes", action="store_true", help="确认执行写操作")

    ag = objs.add_parser("audit", help="写操作审计（只读浏览）")
    aus = ag.add_subparsers(dest="action", metavar="<action>")
    p = _leaf(aus, "list", cmd_db_audit_list, "db.audit.list",
              "列出最近审计记录")
    p.add_argument("--limit", type=int, default=100, help="条数上限（默认 100）")
    p.add_argument("--kind", default="", help="按 kind 过滤（如 meta.test）")
    p.add_argument("--conn", default="", help="按连接名或 id 过滤")

