# -*- coding: utf-8 -*-
"""行级写操作的 SQL 构造（纯函数；ADR 47）。

- 行定位一律走主键（``pk`` 字典），调用方（facade / GUI）负责确认表确有主键；
- 执行模式（``display=False``）：
  - MySQL 值用 ``_utf8mb4 X'…'`` 十六进制字面量，不依赖 ``sql_mode``（NO_BACKSLASH_ESCAPES
    等）与引号转义；``NULL`` 直接写 ``NULL``；UPDATE / DELETE 追加 ``LIMIT``；
  - SQLite 值与条件走 ``?`` 绑定参数，返回 ``(sql, params)``；
- 展示模式（``display=True``）：值渲染为可读字面量，仅用于审计 / 预览，**不可执行**，
  参数列表恒为空。
"""
from __future__ import annotations

from core.i18n import t

from .base import quote_ident

MAX_ROWS_PER_DELETE = 500


def table_ref(engine: str, database: str, table: str) -> str:
    tbl = (table or "").strip()
    if not tbl:
        raise ValueError(t("请指定表名"))
    qtbl = quote_ident(tbl, engine=engine)
    db = (database or "").strip()
    if engine == "mysql" and db:
        return f"{quote_ident(db, engine=engine)}.{qtbl}"
    return qtbl


def mysql_literal(value: str | None) -> str:
    """MySQL 字符串值的安全字面量：十六进制 + utf8mb4 导入器，None 为 NULL。"""
    if value is None:
        return "NULL"
    data = str(value).replace("\x00", "").encode("utf-8")
    return "_utf8mb4 X'" + data.hex().upper() + "'"


def display_literal(value: str | None) -> str:
    """仅用于审计 / 预览的可读字面量（不可执行）。"""
    if value is None:
        return "NULL"
    s = str(value).replace("\\", "\\\\").replace("'", "''")
    return f"'{s}'"


def _value_sql(engine: str, value, *, display: bool, params: list) -> str:
    """把单个值变成 SQL 片段；执行模式下 SQLite 把值压入 params 并返回 ``?``。"""
    if display:
        return display_literal(None if value is None else str(value))
    if engine == "sqlite":
        if value is None:
            return "NULL"
        params.append(str(value))
        return "?"
    return mysql_literal(None if value is None else str(value))


def pk_conditions(engine: str, pk: dict, *, display: bool = False) -> tuple[str, list]:
    """主键等值条件（AND 连接）；返回 (sql, params)。"""
    if not pk:
        raise ValueError(t("缺少主键条件，无法定位行"))
    parts: list[str] = []
    params: list = []
    for col, val in pk.items():
        ident = quote_ident(str(col), engine=engine)
        if val is None:
            parts.append(f"{ident} IS NULL")
        else:
            rhs = _value_sql(engine, val, display=display, params=params)
            parts.append(f"{ident} = {rhs}")
    return " AND ".join(parts), params


def build_update(engine: str, database: str, table: str, *,
                 pk: dict, values: dict, display: bool = False) -> tuple[str, list]:
    """按主键更新一行。``values`` 中值为 None 表示设为 NULL。"""
    if not values:
        raise ValueError(t("没有要更新的字段"))
    sets: list[str] = []
    params: list = []
    for col, val in values.items():
        ident = quote_ident(str(col), engine=engine)
        rhs = _value_sql(engine, val, display=display, params=params)
        sets.append(f"{ident} = {rhs}")
    where, wparams = pk_conditions(engine, pk, display=display)
    sql = f"UPDATE {table_ref(engine, database, table)} SET {', '.join(sets)} WHERE {where}"
    if engine != "sqlite":
        sql += " LIMIT 1"
    return sql, params + wparams


def build_delete(engine: str, database: str, table: str, *,
                 pks: list[dict], display: bool = False) -> tuple[str, list]:
    """按主键删除一行或多行（多行时各行条件 OR 连接，MySQL 以行数作 LIMIT）。"""
    if not pks:
        raise ValueError(t("请先选中要删除的行"))
    if len(pks) > MAX_ROWS_PER_DELETE:
        raise ValueError(t("一次最多删除 {n} 行", n=MAX_ROWS_PER_DELETE))
    ors: list[str] = []
    params: list = []
    for pk in pks:
        cond, p = pk_conditions(engine, pk, display=display)
        ors.append(f"({cond})")
        params.extend(p)
    sql = f"DELETE FROM {table_ref(engine, database, table)} WHERE {' OR '.join(ors)}"
    if engine != "sqlite":
        sql += f" LIMIT {len(pks)}"
    return sql, params
