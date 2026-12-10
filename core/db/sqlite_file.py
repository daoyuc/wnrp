# -*- coding: utf-8 -*-
"""SQLite Driver：复用 ``core.sqlite_manager`` 的只读打开与查询能力。"""
from __future__ import annotations

import os
import time
from typing import Optional

from core.i18n import t
from core.sqlite_manager import SqliteManager, format_value

from . import sql_guard
from .base import (
    ACCESS_READWRITE,
    ColumnInfo,
    DriverError,
    Filter,
    IndexInfo,
    QueryResult,
    ReadOnlyError,
    TableInfo,
    build_where,
    clamp_limit,
    quote_ident,
)


class SqliteFileDriver:
    def __init__(self, conn: dict, *, writable: bool = False):
        """``writable=True`` 仅用于读写模式连接的写操作（ADR 47）；其余一律只读打开。"""
        self.conn = dict(conn)
        path = os.path.expanduser((conn.get("path") or "").strip())
        if not path:
            raise DriverError(t("SQLite 连接需要数据库文件路径"))
        if not os.path.isfile(path):
            raise DriverError(t("数据库文件不存在：{path}", path=path))
        self.path = path
        self._mgr = SqliteManager()  # 不传 config，避免写 settings.sqlite_last_db
        try:
            self._mgr.open(path, writable=bool(writable))
        except Exception as e:  # noqa: BLE001
            raise DriverError(str(e)) from e

    def close(self) -> None:
        self._mgr.close()

    def execute_write(self, sql: str, params=(), *, database: str = "",
                      timeout: float = 30.0) -> int:
        """执行单条参数化写语句，返回受影响行数（ADR 47）。"""
        if (self.conn.get("access_mode") or "") != ACCESS_READWRITE:
            raise ReadOnlyError()
        if not self._mgr.writable:
            raise ReadOnlyError(t("驱动以只读方式打开，无法写入"))
        if not sql_guard.classify_sql(sql).is_write:
            raise DriverError(t("仅允许 INSERT / UPDATE / DELETE / REPLACE"), kind="invalid_sql")
        try:
            return self._mgr.execute_write(sql, params, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            raise DriverError(str(e)) from e

    def test(self) -> dict:
        t0 = time.perf_counter()
        tables = self.list_tables()
        ms = (time.perf_counter() - t0) * 1000
        return {
            "ok": True,
            "elapsed_ms": round(ms, 1),
            "path": self.path,
            "table_count": len(tables),
        }

    def list_databases(self, *, include_system: bool = False) -> list[str]:
        return ["main"]

    def list_tables(self, database: str = "") -> list[TableInfo]:
        try:
            items = self._mgr.tables()
        except Exception as e:  # noqa: BLE001
            raise DriverError(str(e)) from e
        out: list[TableInfo] = []
        for it in items:
            approx = None
            try:
                approx = self._mgr.count_rows(it.name)
            except Exception:  # noqa: BLE001
                approx = None
            out.append(TableInfo(name=it.name, kind=it.kind,
                                 rows_approx=approx))
        return out

    def list_columns(self, table: str, database: str = "") -> list[ColumnInfo]:
        try:
            cols = self._mgr.columns(table)
        except Exception as e:  # noqa: BLE001
            raise DriverError(str(e)) from e
        return [
            ColumnInfo(
                name=c.name,
                type=c.type,
                nullable=not c.notnull,
                primary_key=c.pk,
                default=c.default if c.default != "" else None,
            )
            for c in cols
        ]

    def list_indexes(self, table: str, database: str = "") -> list[IndexInfo]:
        tbl = (table or "").strip()
        if not tbl:
            raise DriverError(t("请指定表名"))
        out: list[IndexInfo] = []
        try:
            idx_list = self._mgr.query(
                f"PRAGMA index_list({quote_ident(tbl, engine='sqlite')})",
                limit=200,
            )
            for row in idx_list.rows:
                # seq, name, unique, origin, partial
                if len(row) < 3:
                    continue
                idx_name = str(row[1] or "")
                unique = bool(row[2])
                origin = str(row[3] or "") if len(row) > 3 else ""
                info = self._mgr.query(
                    f"PRAGMA index_info({quote_ident(idx_name, engine='sqlite')})",
                    limit=100,
                )
                if not info.rows:
                    out.append(IndexInfo(
                        name=idx_name, column="", unique=unique,
                        index_type=origin, seq=1,
                    ))
                else:
                    for col_row in info.rows:
                        # seqno, cid, name
                        seq = int(col_row[0]) + 1 if col_row and col_row[0] is not None else 1
                        col_name = str(col_row[2] or "") if len(col_row) > 2 else ""
                        out.append(IndexInfo(
                            name=idx_name, column=col_name, unique=unique,
                            index_type=origin, seq=seq,
                        ))
        except Exception as e:  # noqa: BLE001
            raise DriverError(str(e)) from e
        return out

    def table_ddl(self, table: str, database: str = "") -> str:
        tbl = (table or "").strip()
        if not tbl:
            raise DriverError(t("请指定表名"))
        lit = "'" + tbl.replace("'", "''") + "'"
        try:
            res = self._mgr.query(
                f"SELECT sql FROM sqlite_master WHERE name = {lit} "
                "AND type IN ('table', 'view')",
                limit=1,
            )
            if res.rows and res.rows[0] and res.rows[0][0]:
                return str(res.rows[0][0])
        except Exception as e:  # noqa: BLE001
            raise DriverError(str(e)) from e
        return ""

    def select_table(self, table: str, *, database: str = "",
                     filters: Optional[list[Filter]] = None,
                     order: str = "",
                     limit: int = 200,
                     offset: int = 0) -> QueryResult:
        tbl = (table or "").strip()
        if not tbl:
            raise DriverError(t("请指定表名"))
        lim = clamp_limit(limit)
        off = max(0, int(offset or 0))
        where, _ = build_where(filters or [], engine="sqlite")
        order_sql = ""
        if order:
            parts = order.strip().split()
            col = parts[0]
            direction = parts[1].upper() if len(parts) > 1 else "ASC"
            if direction not in ("ASC", "DESC"):
                direction = "ASC"
            order_sql = f" ORDER BY {quote_ident(col, engine='sqlite')} {direction}"
        sql = (f"SELECT * FROM {quote_ident(tbl, engine='sqlite')}"
               f"{where}{order_sql} LIMIT {lim + 1} OFFSET {off}")
        return self.query(sql, limit=lim)

    def query(self, sql: str, *, database: str = "",
              limit: int = 200) -> QueryResult:
        lim = clamp_limit(limit)
        t0 = time.perf_counter()
        try:
            result = self._mgr.query(sql, limit=lim + 1)
        except Exception as e:  # noqa: BLE001
            raise DriverError(str(e)) from e
        ms = (time.perf_counter() - t0) * 1000
        truncated = bool(result.truncated) or len(result.rows) > lim
        rows = result.rows[:lim]
        # 统一成可 JSON 的字符串格子
        str_rows = [[format_value(c) for c in row] for row in rows]
        return QueryResult(
            columns=list(result.columns),
            rows=str_rows,
            truncated=truncated,
            elapsed_ms=round(ms, 1),
            sql=sql,
            row_count=len(str_rows),
        )
