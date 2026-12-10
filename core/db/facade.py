# -*- coding: utf-8 -*-
"""数据库管理对外门面（CLI / GUI 共用）。

- 只读浏览（``select_rows`` / ``query_sql`` 等）不写审计；
- 写路径（``execute_sql_write`` / ``update_row`` / ``delete_rows``）必须同时满足：
  连接为读写模式（ADR 47）、显式确认（``confirm``）、先 ``audit.append(pending)`` 成功，
  执行后再追加 ``ok`` / ``error``（ADR 28）。审计写不进则拒绝执行。
"""
from __future__ import annotations

import os
import time
import uuid
from typing import Optional

from core.i18n import t

from . import audit, store, sql_guard, writes
from .base import ACCESS_MODES, ACCESS_READONLY, ACCESS_READWRITE, DriverError, Filter, ReadOnlyError
from .mysql_cli import MysqlCliDriver, find_mysql_cli
from .sqlite_file import SqliteFileDriver


def list_connections() -> dict:
    return {
        "connections": store.list_connections(include_secret=False),
        "path": store.connections_path(),
        "mysql_cli": find_mysql_cli(),
    }


def suggest_local_mysql() -> dict:
    """根据本机 MysqlManager 实例给出可一键添加的连接草稿（不含密码）。"""
    items = []
    try:
        from core.config import Config
        from core.mysql_manager import MysqlManager
        mgr = MysqlManager(config=Config())
        for inst in mgr.instances:
            items.append({
                "name": f"local-{inst.name}",
                "engine": "mysql",
                "host": "127.0.0.1",
                "port": int(inst.port or 3306),
                "user": "root",
                "database": "",
                "mysql_cli": inst.cli or "",
                "instance": inst.name,
                "running": bool(inst.running),
            })
    except Exception as e:  # noqa: BLE001
        return {"items": [], "error": str(e)}
    return {"items": items, "mysql_cli": find_mysql_cli()}


def add_connection(fields: dict, *, password: str = "",
                   ssh_password: str = "", ssh_passphrase: str = "",
                   dry_run: bool = False, confirm: bool = False) -> dict:
    data = dict(fields)
    if password:
        data["password"] = password
    if ssh_password:
        data["ssh_password"] = ssh_password
    if ssh_passphrase:
        data["ssh_passphrase"] = ssh_passphrase
    _require_confirm_for_readwrite(
        ACCESS_READONLY, access_mode_of(data), confirm=confirm, dry_run=dry_run,
    )
    return store.add(data, dry_run=dry_run)


def update_connection(conn_id: str, fields: dict, *,
                      password: Optional[str] = None,
                      ssh_password: Optional[str] = None,
                      ssh_passphrase: Optional[str] = None,
                      dry_run: bool = False, confirm: bool = False) -> dict:
    data = dict(fields)
    if password is not None:
        data["password"] = password
    if ssh_password is not None:
        data["ssh_password"] = ssh_password
    if ssh_passphrase is not None:
        data["ssh_passphrase"] = ssh_passphrase
    if data.get("access_mode"):
        cur = store.get(conn_id) or {}
        _require_confirm_for_readwrite(
            access_mode_of(cur), access_mode_of(data), confirm=confirm, dry_run=dry_run,
        )
    return store.update(conn_id, data, dry_run=dry_run)


def remove_connection(conn_id: str, *, yes: bool = False,
                      dry_run: bool = False) -> dict:
    return store.remove(conn_id, yes=yes, dry_run=dry_run)


def test_connection(conn_id: str, *, password: str = "",
                    trust_ssh: bool = False) -> dict:
    conn = _load_secret(conn_id, password_override=password)
    driver = _driver(conn, trust_ssh=trust_ssh)
    try:
        try:
            result = driver.test()
        except DriverError as e:
            return {
                "ok": False,
                "error": str(e),
                "error_kind": e.kind,
                "connection": store.public(conn),
            }
    finally:
        driver.close()
    # 记录一次 meta.test（只读探测，便于排查谁测过连接）
    try:
        audit.append({
            "kind": "meta.test",
            "engine": conn.get("engine"),
            "conn_id": conn.get("id"),
            "conn_name": conn.get("name"),
            "database": conn.get("database") or "",
            "result": "ok",
            "duration_ms": result.get("elapsed_ms") or 0,
            "preview": result.get("server") or result.get("path") or "",
        })
    except OSError:
        pass
    return {"ok": True, "connection": store.public(conn), **result}


def list_databases(conn_id: str, *, include_system: bool = False,
                   password: str = "") -> dict:
    conn = _load_secret(conn_id, password_override=password)
    driver = _driver(conn)
    try:
        names = driver.list_databases(include_system=include_system)
    finally:
        driver.close()
    return {
        "connection": store.public(conn),
        "databases": names,
    }


def list_tables(conn_id: str, *, database: str = "",
                password: str = "") -> dict:
    conn = _load_secret(conn_id, password_override=password)
    driver = _driver(conn)
    try:
        tables = driver.list_tables(database=database)
    finally:
        driver.close()
    return {
        "connection": store.public(conn),
        "database": database or conn.get("database") or "",
        "tables": [
            {
                "name": tbl.name,
                "kind": tbl.kind,
                "engine": tbl.engine,
                "rows_approx": tbl.rows_approx,
            }
            for tbl in tables
        ],
    }


def list_columns(conn_id: str, table: str, *, database: str = "",
                 password: str = "") -> dict:
    conn = _load_secret(conn_id, password_override=password)
    driver = _driver(conn)
    try:
        cols = driver.list_columns(table, database=database)
    finally:
        driver.close()
    return {
        "connection": store.public(conn),
        "database": database or conn.get("database") or "",
        "table": table,
        "columns": [
            {
                "name": c.name,
                "type": c.type,
                "nullable": c.nullable,
                "primary_key": c.primary_key,
                "default": c.default,
                "extra": c.extra,
            }
            for c in cols
        ],
    }


def select_rows(conn_id: str, table: str, *, database: str = "",
                filters: Optional[list] = None,
                order: str = "",
                limit: int = 200,
                offset: int = 0,
                password: str = "") -> dict:
    conn = _load_secret(conn_id, password_override=password)
    parsed = _parse_filters(filters)
    driver = _driver(conn)
    try:
        result = driver.select_table(
            table, database=database, filters=parsed,
            order=order, limit=limit, offset=offset,
        )
    finally:
        driver.close()
    return {
        "connection": store.public(conn),
        "database": database or conn.get("database") or "",
        "table": table,
        "columns": result.columns,
        "rows": result.rows,
        "truncated": result.truncated,
        "elapsed_ms": result.elapsed_ms,
        "sql": result.sql,
        "row_count": result.row_count,
        "limit": limit,
        "offset": offset,
    }


def table_info(conn_id: str, table: str, *, database: str = "",
               password: str = "") -> dict:
    """一次性返回表的列定义、索引与 DDL（减少 GUI 往返次数）。"""
    conn = _load_secret(conn_id, password_override=password)
    driver = _driver(conn)
    try:
        cols = driver.list_columns(table, database=database)
        indexes = []
        try:
            indexes = driver.list_indexes(table, database=database)
        except DriverError:
            indexes = []
        ddl = ""
        try:
            ddl = driver.table_ddl(table, database=database)
        except DriverError:
            ddl = ""
    finally:
        driver.close()
    return {
        "connection": store.public(conn),
        "database": database or conn.get("database") or "",
        "table": table,
        "columns": [
            {
                "name": c.name,
                "type": c.type,
                "nullable": c.nullable,
                "primary_key": c.primary_key,
                "default": c.default,
                "extra": c.extra,
            }
            for c in cols
        ],
        "indexes": [
            {
                "name": idx.name,
                "column": idx.column,
                "unique": idx.unique,
                "type": idx.index_type,
                "seq": idx.seq,
            }
            for idx in indexes
        ],
        "ddl": ddl,
    }


def query_sql(conn_id: str, sql: str, *, database: str = "",
              limit: int = 200, password: str = "") -> dict:
    conn = _load_secret(conn_id, password_override=password)
    driver = _driver(conn)
    try:
        result = driver.query(sql, database=database, limit=limit)
    finally:
        driver.close()
    return {
        "connection": store.public(conn),
        "database": database or conn.get("database") or "",
        "columns": result.columns,
        "rows": result.rows,
        "truncated": result.truncated,
        "elapsed_ms": result.elapsed_ms,
        "sql": result.sql,
        "row_count": result.row_count,
    }


def classify_sql(sql: str) -> dict:
    """只读判定一段 SQL 属于读 / 写 / 禁止（不触库；GUI 与 CLI 预检用）。"""
    return sql_guard.classify_sql(sql or "").as_dict()


def access_mode_of(conn: dict) -> str:
    """连接的访问模式；缺省与非法值一律视为只读（ADR 47）。"""
    mode = str((conn or {}).get("access_mode") or ACCESS_READONLY).strip().lower()
    return mode if mode in ACCESS_MODES else ACCESS_READONLY


def execute_sql_write(conn_id: str, sql: str, *, database: str = "",
                      password: str = "", confirm: bool = False,
                      dry_run: bool = False, allow_full_table: bool = False,
                      trust_ssh: bool = False) -> dict:
    """读写模式下执行单条 INSERT / UPDATE / DELETE / REPLACE（ADR 47）。

    - 只读连接直接拒绝（``ReadOnlyError``）；
    - 多语句、DDL、SELECT 等一律拒绝，需逐条提交；
    - 无 WHERE 的 UPDATE / DELETE 需 ``allow_full_table``；
    - ``dry_run`` 只返回判定结果，不触库、不写审计。
    """
    conn = _load_secret(conn_id, password_override=password)
    _require_readwrite(conn)
    cls = sql_guard.classify_sql(sql or "")
    if cls.kind == "empty":
        raise ValueError(cls.reason)
    if cls.kind == "read":
        raise DriverError(t("这是查询语句，请在只读查询中执行"), kind="invalid_sql")
    if not cls.is_write:
        raise DriverError(cls.reason or t("仅允许 INSERT / UPDATE / DELETE / REPLACE"),
                          kind="invalid_sql")
    if cls.full_table and not allow_full_table:
        raise ValueError(t("UPDATE / DELETE 没有 WHERE，将影响整张表；确认请加 --allow-full-table"))
    if dry_run:
        return {
            "dry_run": True,
            "connection": store.public(conn),
            "database": _write_database(conn, database),
            "verb": cls.verb,
            "full_table": cls.full_table,
            "sql": cls.statement,
        }
    _require_confirm(confirm)
    return _run_write(
        conn, statement=cls.statement, params=(), verb=cls.verb,
        display_sql=cls.statement, database=database, confirm=confirm,
        trust_ssh=trust_ssh,
        extra={"full_table": cls.full_table, "allow_full_table": bool(allow_full_table)},
    )


def update_row(conn_id: str, table: str, *, database: str = "",
               pk: dict, values: dict, password: str = "",
               confirm: bool = False, dry_run: bool = False,
               trust_ssh: bool = False) -> dict:
    """按主键更新一行；只提交 ``values`` 中的列（未改动的列不回写）。"""
    conn = _load_secret(conn_id, password_override=password)
    _require_readwrite(conn)
    db = _write_database(conn, database)
    cols = _table_columns(conn, table, db, trust_ssh=trust_ssh)
    pk_clean = _normalize_pk(pk, cols)
    values_clean = _normalize_values(values, cols)
    engine = (conn.get("engine") or "").lower()
    sql, params = writes.build_update(engine, db, table, pk=pk_clean, values=values_clean)
    display, _ = writes.build_update(engine, db, table, pk=pk_clean,
                                     values=values_clean, display=True)
    if dry_run:
        return {
            "dry_run": True,
            "connection": store.public(conn),
            "database": db,
            "table": table,
            "primary_key": pk_clean,
            "columns": sorted(values_clean),
            "sql": display,
        }
    _require_confirm(confirm)
    out = _run_write(
        conn, statement=sql, params=params, verb="update", display_sql=display,
        database=db, confirm=confirm, trust_ssh=trust_ssh,
        extra={"table": table, "primary_key": pk_clean, "columns": sorted(values_clean)},
    )
    if out["affected_rows"] != 1:
        out.setdefault("warnings", []).append(
            t("影响行数为 {n}（期望 1）：行可能已被修改或删除，或值未变化", n=out["affected_rows"]))
    return out


def delete_rows(conn_id: str, table: str, *, database: str = "",
                pks: list, password: str = "", confirm: bool = False,
                dry_run: bool = False, trust_ssh: bool = False) -> dict:
    """按主键删除一行或多行（逐行 pk 字典；上限见 ``writes.MAX_ROWS_PER_DELETE``）。"""
    conn = _load_secret(conn_id, password_override=password)
    _require_readwrite(conn)
    if not pks:
        raise ValueError(t("请先选中要删除的行"))
    db = _write_database(conn, database)
    cols = _table_columns(conn, table, db, trust_ssh=trust_ssh)
    pks_clean = [_normalize_pk(pk, cols) for pk in pks]
    engine = (conn.get("engine") or "").lower()
    sql, params = writes.build_delete(engine, db, table, pks=pks_clean)
    display, _ = writes.build_delete(engine, db, table, pks=pks_clean, display=True)
    if dry_run:
        return {
            "dry_run": True,
            "connection": store.public(conn),
            "database": db,
            "table": table,
            "rows": len(pks_clean),
            "sql": display,
        }
    _require_confirm(confirm)
    out = _run_write(
        conn, statement=sql, params=params, verb="delete", display_sql=display,
        database=db, confirm=confirm, trust_ssh=trust_ssh,
        extra={"table": table, "rows": len(pks_clean)},
    )
    if out["affected_rows"] != len(pks_clean):
        out.setdefault("warnings", []).append(
            t("影响行数为 {n}（期望 {m}）：部分行可能已不存在", n=out["affected_rows"], m=len(pks_clean)))
    return out


def list_audit(*, limit: int = 100, kind: str = "",
               conn_id: str = "") -> dict:
    rows = audit.list_entries(limit=limit, kind=kind, conn_id=conn_id)
    return {
        "entries": rows,
        "dir": audit.audit_dir(),
        "count": len(rows),
    }


# ------------------------------------------------------------------ #
def _load_secret(conn_id: str, *, password_override: str = "") -> dict:
    conn = store.get(conn_id, include_secret=True)
    if not conn:
        raise KeyError(t("未找到连接：{id}", id=conn_id))
    if password_override:
        conn = dict(conn)
        conn["password"] = password_override
    return conn


def _driver(conn: dict, *, trust_ssh: bool = False, writable: bool = False):
    engine = (conn.get("engine") or "").lower()
    if engine == "mysql":
        return MysqlCliDriver(conn, trust_ssh=trust_ssh)
    if engine == "sqlite":
        return SqliteFileDriver(conn, writable=writable)
    raise DriverError(t("不支持的引擎：{engine}", engine=engine))


def _require_readwrite(conn: dict) -> None:
    if access_mode_of(conn) != ACCESS_READWRITE:
        raise ReadOnlyError()


def _require_confirm(confirm: bool) -> None:
    if not confirm:
        raise ValueError(t("写操作需要确认（CLI 请加 --yes）"))


def _require_confirm_for_readwrite(previous: str, new: str, *,
                                   confirm: bool, dry_run: bool) -> None:
    """从只读切到读写（或新建为读写）必须显式确认；dry-run 只预览，不需要。"""
    if dry_run or confirm:
        return
    if new == ACCESS_READWRITE and previous != ACCESS_READWRITE:
        raise ValueError(t("切换为读写模式需要确认（CLI 请加 --yes）"))


def _write_database(conn: dict, database: str) -> str:
    return (database or conn.get("database") or "").strip()


def _table_columns(conn: dict, table: str, database: str, *, trust_ssh: bool) -> list:
    """读取表结构（用于主键校验与列名校验）；表不存在或无列直接报错。"""
    if not (table or "").strip():
        raise ValueError(t("请指定表名"))
    driver = _driver(conn, trust_ssh=trust_ssh)
    try:
        cols = driver.list_columns(table, database=database)
    finally:
        driver.close()
    if not cols:
        raise ValueError(t("未找到表：{table}", table=table))
    return cols


def _normalize_pk(pk: dict, cols: list) -> dict:
    """主键条件必须完整覆盖表的全部主键列（避免非唯一条件波及多行）。"""
    pk_cols = [c.name for c in cols if c.primary_key]
    if not pk_cols:
        raise ValueError(t("该表没有主键，无法按行定位；请改用 SQL 写入并自行加 WHERE"))
    by_lower = {c.name.lower(): c.name for c in cols}
    out: dict = {}
    for key, val in (pk or {}).items():
        real = by_lower.get(str(key).lower())
        if real is None:
            raise ValueError(t("未知列：{col}", col=key))
        out[real] = val
    if set(out) != set(pk_cols):
        raise ValueError(t("主键条件必须完整覆盖主键列：{cols}", cols=", ".join(pk_cols)))
    return out


def _normalize_values(values: dict, cols: list) -> dict:
    by_lower = {c.name.lower(): c.name for c in cols}
    out: dict = {}
    for key, val in (values or {}).items():
        real = by_lower.get(str(key).lower())
        if real is None:
            raise ValueError(t("未知列：{col}", col=key))
        out[real] = val
    if not out:
        raise ValueError(t("没有要更新的字段"))
    return out


def _audit_base(conn: dict, *, kind: str, display_sql: str, database: str,
                confirm: bool, extra: dict, op_id: str) -> dict:
    return {
        "kind": kind,
        "engine": conn.get("engine"),
        "conn_id": conn.get("id"),
        "conn_name": conn.get("name"),
        "database": database or conn.get("database") or "",
        "sql": display_sql,
        "params": {"op_id": op_id, **(extra or {})},
        "confirm": bool(confirm),
    }


def _run_write(conn: dict, *, statement: str, params, verb: str, display_sql: str,
               database: str, confirm: bool, trust_ssh: bool,
               extra: Optional[dict] = None) -> dict:
    """写路径的唯一执行入口（ADR 28）：pending 审计成功后才执行，之后追加 ok / error。

    ``statement`` / ``params`` 是真正执行的语句（SQLite 参数绑定）；``display_sql`` 只用于审计与返回。
    """
    op_id = uuid.uuid4().hex[:12]
    db = _write_database(conn, database)
    base = _audit_base(conn, kind=f"dml.{verb}", display_sql=display_sql,
                       database=db, confirm=confirm, extra=extra or {}, op_id=op_id)
    try:
        audit.append({**base, "result": "pending"})
    except OSError as e:
        raise DriverError(t("审计日志写入失败，已取消写操作：{err}", err=e),
                          kind="audit_failed") from e

    t0 = time.perf_counter()
    driver = None
    try:
        driver = _driver(conn, trust_ssh=trust_ssh, writable=True)
        affected = driver.execute_write(statement, params, database=db)
    except Exception as e:  # noqa: BLE001 - 失败也要留痕后再抛出
        _audit_outcome(base, "error", error=str(e),
                       duration_ms=(time.perf_counter() - t0) * 1000)
        raise
    finally:
        if driver is not None:
            driver.close()

    ms = round((time.perf_counter() - t0) * 1000, 1)
    warnings: list[str] = []
    try:
        audit.append({**base, "result": "ok", "duration_ms": ms,
                      "preview": f"affected_rows={affected}"})
    except OSError as e:
        # 数据已经写入，无法回滚：只能如实告警
        warnings.append(t("写入已成功，但审计记录失败：{err}", err=e))
    out = {
        "connection": store.public(conn),
        "database": db,
        "verb": verb,
        "sql": display_sql,
        "affected_rows": int(affected),
        "duration_ms": ms,
    }
    if warnings:
        out["warnings"] = warnings
    return out


def _audit_outcome(base: dict, result: str, *, error: str = "",
                   duration_ms: float = 0.0) -> None:
    try:
        audit.append({**base, "result": result, "error": error,
                      "duration_ms": round(duration_ms, 1)})
    except OSError:
        pass


def _parse_filters(raw) -> list[Filter]:
    """接受 list[Filter] / list[dict] / 「col=eq:value,col2=like:%x%」字符串。"""
    if not raw:
        return []
    if isinstance(raw, str):
        items = []
        for part in raw.split(","):
            part = part.strip()
            if not part or "=" not in part:
                continue
            col, rest = part.split("=", 1)
            if ":" in rest:
                op, val = rest.split(":", 1)
            else:
                op, val = "eq", rest
            items.append(Filter(column=col.strip(), op=op.strip(), value=val))
        return items
    out: list[Filter] = []
    for item in raw:
        if isinstance(item, Filter):
            out.append(item)
        elif isinstance(item, dict):
            out.append(Filter(
                column=str(item.get("column") or ""),
                op=str(item.get("op") or "eq"),
                value=str(item.get("value") or ""),
            ))
    return out
