# -*- coding: utf-8 -*-
"""MySQL Driver：调用本机 ``mysql`` 客户端（标准库 subprocess，零第三方驱动）。

认证用临时 ``--defaults-extra-file``（0600），密码不进 argv / 进程列表。
缺客户端时 ``DriverError(kind=no_tool)``。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from typing import Optional

from core import file_backup, process_utils
from core.i18n import t

from . import sql_guard
from .base import (
    ACCESS_READWRITE,
    SYSTEM_SCHEMAS_MYSQL,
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


def find_mysql_cli(explicit: str = "") -> str:
    if explicit and os.path.isfile(explicit):
        return explicit
    which = shutil.which("mysql") or shutil.which("mysql.exe")
    if which:
        return which
    # macOS Homebrew keg-only（如 mysql-client 默认不软链到 PATH）
    for candidate in (
        "/opt/homebrew/opt/mysql-client/bin/mysql",
        "/opt/homebrew/opt/mysql-client@8.4/bin/mysql",
        "/opt/homebrew/opt/mysql-client@8.0/bin/mysql",
        "/opt/homebrew/bin/mysql",
        "/usr/local/opt/mysql-client/bin/mysql",
        "/usr/local/opt/mysql-client@8.4/bin/mysql",
        "/usr/local/opt/mysql-client@8.0/bin/mysql",
        "/usr/local/bin/mysql",
    ):
        if os.path.isfile(candidate):
            return candidate
    # 尝试本机 MysqlManager 已发现的实例
    try:
        from core.config import Config
        from core.mysql_manager import MysqlManager
        mgr = MysqlManager(config=Config())
        for inst in mgr.instances:
            if inst.cli and os.path.isfile(inst.cli):
                return inst.cli
    except Exception:  # noqa: BLE001
        pass
    return ""


class MysqlCliDriver:
    def __init__(self, conn: dict, *, trust_ssh: bool = False):
        self.conn = dict(conn)
        self.trust_ssh = bool(trust_ssh)
        self.cli = find_mysql_cli(self.conn.get("mysql_cli") or "")
        if not self.cli:
            raise DriverError(
                t("未找到 mysql 客户端；请安装 MySQL/MariaDB 客户端或配置 mysql_cli"),
                kind="no_tool",
            )

    def test(self) -> dict:
        t0 = time.perf_counter()
        out = self._exec("SELECT 1 AS ok", expect_table=True)
        ms = (time.perf_counter() - t0) * 1000
        return {
            "ok": True,
            "elapsed_ms": round(ms, 1),
            "server": self._server_version(),
            "rows": out.rows,
        }

    def list_databases(self, *, include_system: bool = False) -> list[str]:
        res = self._exec("SHOW DATABASES", expect_table=True)
        names = [str(r[0]) for r in res.rows if r]
        if include_system:
            return names
        return [n for n in names if n.lower() not in SYSTEM_SCHEMAS_MYSQL]

    def list_tables(self, database: str = "") -> list[TableInfo]:
        db = (database or self.conn.get("database") or "").strip()
        if not db:
            raise DriverError(t("请指定数据库（--database）"))
        sql = (
            "SELECT TABLE_NAME, TABLE_TYPE, ENGINE, TABLE_ROWS "
            "FROM information_schema.TABLES "
            f"WHERE TABLE_SCHEMA = {_lit(db)} ORDER BY TABLE_NAME"
        )
        res = self._exec(sql, expect_table=True)
        out: list[TableInfo] = []
        for row in res.rows:
            name = str(row[0])
            kind_raw = str(row[1] or "BASE TABLE").upper()
            kind = "view" if "VIEW" in kind_raw else "table"
            engine = str(row[2] or "")
            approx = None
            try:
                if row[3] is not None and str(row[3]) != "":
                    approx = int(row[3])
            except (TypeError, ValueError):
                approx = None
            out.append(TableInfo(name=name, kind=kind, engine=engine,
                                 rows_approx=approx))
        return out

    def list_columns(self, table: str, database: str = "") -> list[ColumnInfo]:
        db = (database or self.conn.get("database") or "").strip()
        if not db:
            raise DriverError(t("请指定数据库（--database）"))
        tbl = (table or "").strip()
        if not tbl:
            raise DriverError(t("请指定表名"))
        sql = (
            "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_KEY, "
            "COLUMN_DEFAULT, EXTRA FROM information_schema.COLUMNS "
            f"WHERE TABLE_SCHEMA = {_lit(db)} AND TABLE_NAME = {_lit(tbl)} "
            "ORDER BY ORDINAL_POSITION"
        )
        res = self._exec(sql, expect_table=True)
        cols: list[ColumnInfo] = []
        for row in res.rows:
            cols.append(ColumnInfo(
                name=str(row[0]),
                type=str(row[1] or ""),
                nullable=str(row[2] or "").upper() == "YES",
                primary_key=str(row[3] or "").upper() == "PRI",
                default=None if row[4] is None else str(row[4]),
                extra=str(row[5] or ""),
            ))
        return cols

    def list_indexes(self, table: str, database: str = "") -> list[IndexInfo]:
        db = (database or self.conn.get("database") or "").strip()
        if not db:
            raise DriverError(t("请指定数据库（--database）"))
        tbl = (table or "").strip()
        if not tbl:
            raise DriverError(t("请指定表名"))
        fq = f"{quote_ident(db)}.{quote_ident(tbl)}"
        res = self._exec(f"SHOW INDEX FROM {fq}", expect_table=True)
        col_idx = {c.lower(): i for i, c in enumerate(res.columns)}
        out: list[IndexInfo] = []
        for row in res.rows:
            def _get(key: str, default: str = "") -> str:
                idx = col_idx.get(key)
                if idx is None or idx >= len(row):
                    return default
                return "" if row[idx] is None else str(row[idx])

            non_unique = _get("non_unique", "1")
            seq_raw = _get("seq_in_index", "1")
            try:
                seq = int(seq_raw)
            except ValueError:
                seq = 1
            out.append(IndexInfo(
                name=_get("key_name"),
                column=_get("column_name"),
                unique=(non_unique == "0"),
                index_type=_get("index_type"),
                seq=seq,
            ))
        return out

    def table_ddl(self, table: str, database: str = "") -> str:
        db = (database or self.conn.get("database") or "").strip()
        if not db:
            raise DriverError(t("请指定数据库（--database）"))
        tbl = (table or "").strip()
        if not tbl:
            raise DriverError(t("请指定表名"))
        fq = f"{quote_ident(db)}.{quote_ident(tbl)}"
        res = self._exec(f"SHOW CREATE TABLE {fq}", expect_table=True)
        if res.rows and len(res.rows[0]) >= 2:
            # --batch 的转义在 _parse_batch 里已还原，这里不再做字符串替换
            return str(res.rows[0][1] or "")
        return ""

    def select_table(self, table: str, *, database: str = "",
                     filters: Optional[list[Filter]] = None,
                     order: str = "",
                     limit: int = 200,
                     offset: int = 0) -> QueryResult:
        db = (database or self.conn.get("database") or "").strip()
        if not db:
            raise DriverError(t("请指定数据库（--database）"))
        tbl = (table or "").strip()
        if not tbl:
            raise DriverError(t("请指定表名"))
        lim = clamp_limit(limit)
        off = max(0, int(offset or 0))
        where, _notes = build_where(filters or [], engine="mysql")
        order_sql = ""
        if order:
            # order: "col" or "col desc"
            parts = order.strip().split()
            col = parts[0]
            direction = parts[1].upper() if len(parts) > 1 else "ASC"
            if direction not in ("ASC", "DESC"):
                direction = "ASC"
            order_sql = f" ORDER BY {quote_ident(col, engine='mysql')} {direction}"
        fq = f"{quote_ident(db)}.{quote_ident(tbl)}"
        # 多取 1 行判断 truncated
        prefix = f"SELECT * FROM {fq}{where}{order_sql} "
        sql = f"{prefix}LIMIT {lim + 1} OFFSET {off}"
        res = self._exec(sql, expect_table=True)
        truncated = len(res.rows) > lim
        if truncated:
            res.rows = res.rows[:lim]
        res.truncated = truncated
        res.row_count = len(res.rows)
        res.sql = f"{prefix}LIMIT {lim} OFFSET {off}"
        return res

    def query(self, sql: str, *, database: str = "",
              limit: int = 200) -> QueryResult:
        """只读自由 SQL：仅允许单条 SELECT/SHOW/DESCRIBE/EXPLAIN/WITH。"""
        stmts = sql_guard.split_statements(sql or "")
        if len(stmts) != 1:
            raise DriverError(t("只允许单条只读语句"))
        text = stmts[0][2]
        if sql_guard.writes_file(text):
            raise DriverError(t("禁止 INTO OUTFILE / DUMPFILE（服务端写文件）"))
        cls = sql_guard.classify_sql(text)
        if cls.kind != "read" or cls.verb not in (
            "select", "show", "describe", "desc", "explain", "with",
        ):
            raise DriverError(t("自由 SQL 仅允许 SELECT / SHOW / DESCRIBE / EXPLAIN / WITH"))
        lim = clamp_limit(limit)
        # 仅纯 SELECT 外层包一层限制行数；仅语法类执行失败时回退原样执行，不重试认证/超时/SSH 错误
        if cls.verb == "select":
            wrapped = f"SELECT * FROM ({text}) AS _phpvm_q LIMIT {lim + 1}"
            try:
                res = self._exec(wrapped, expect_table=True, database=database)
                res.sql = text
            except DriverError as e:
                if e.kind != "failed":
                    raise
                res = self._exec(text, expect_table=True, database=database)
                res.sql = text
        else:
            res = self._exec(text, expect_table=True, database=database)
            res.sql = text
        if len(res.rows) > lim:
            res.rows = res.rows[:lim]
            res.truncated = True
        res.row_count = len(res.rows)
        return res

    # ------------------------------------------------------------------ #
    def execute_write(self, sql: str, params=(), *, database: str = "",
                      timeout: float = 120.0) -> int:
        """执行单条写语句，返回受影响行数（ADR 47）。

        与语句同一次 mysql 调用里追加 ``SELECT ROW_COUNT()``：ROW_COUNT 是会话级的，
        必须和写语句在同一会话里读取。``params`` 为 MySQL 不支持绑定，必须为空。
        """
        if (self.conn.get("access_mode") or "") != ACCESS_READWRITE:
            raise ReadOnlyError()
        if params:
            raise DriverError(t("MySQL 写入不接受绑定参数"), kind="invalid_sql")
        parts = sql_guard.split_statements(sql or "")
        if len(parts) != 1:
            raise DriverError(t("一次只能执行一条写语句（请逐条执行）"), kind="invalid_sql")
        if not sql_guard.classify_sql(parts[0][2]).is_write:
            raise DriverError(t("仅允许 INSERT / UPDATE / DELETE / REPLACE"), kind="invalid_sql")
        # 换行隔开：语句末尾若是 -- 注释，直接拼 ; 会把 SELECT 吃进注释里
        body = f"{parts[0][2]}\n;\nSELECT ROW_COUNT() AS affected_rows"
        res = self._exec(body, expect_table=True, timeout=timeout, database=database)
        try:
            return int(res.rows[0][0]) if res.rows else 0
        except (TypeError, ValueError, IndexError):
            return 0

    def close(self) -> None:
        """mysql 客户端按调用启停，无常驻连接；保留接口与 SQLite 驱动对齐。"""
        return None

    def _server_version(self) -> str:
        try:
            res = self._exec("SELECT VERSION()", expect_table=True)
            if res.rows and res.rows[0]:
                return str(res.rows[0][0])
        except DriverError:
            pass
        return ""

    def _ssh_host_dict(self) -> dict:
        return {
            "name": self.conn.get("name") or "",
            "host": (self.conn.get("ssh_host") or "").strip(),
            "port": int(self.conn.get("ssh_port") or 22),
            "user": (self.conn.get("ssh_user") or "").strip(),
            "auth": (self.conn.get("ssh_auth") or "key").strip().lower(),
            "key_path": (self.conn.get("ssh_key_path") or "").strip(),
            "password": self.conn.get("ssh_password") or "",
            "passphrase": self.conn.get("ssh_passphrase") or "",
        }

    def _exec(self, sql: str, *, expect_table: bool = False,
              timeout: float = 30.0, database: str = "") -> QueryResult:
        if self.conn.get("ssh_enabled"):
            return self._exec_via_ssh(
                sql, expect_table=expect_table, timeout=timeout, database=database,
            )
        return self._exec_direct(
            sql, expect_table=expect_table, timeout=timeout, database=database,
        )

    def _exec_via_ssh(self, sql: str, *, expect_table: bool = False,
                      timeout: float = 30.0, database: str = "") -> QueryResult:
        from core import ssh_manager
        ssh_host = self._ssh_host_dict()
        remote_host = (self.conn.get("host") or "127.0.0.1").strip()
        remote_port = int(self.conn.get("port") or 3306)
        try:
            with ssh_manager.open_tunnel(
                ssh_host, remote_host, remote_port,
                timeout=min(timeout, 15.0), trust=self.trust_ssh,
            ) as (local_host, local_port):
                return self._exec_direct(
                    sql,
                    expect_table=expect_table,
                    timeout=timeout,
                    database=database,
                    host_override=local_host,
                    port_override=local_port,
                    ignore_socket=True,
                )
        except DriverError:
            raise
        except ssh_manager.ParamikoMissing as e:
            raise DriverError(str(e), kind="no_tool") from e
        except ssh_manager.HostKeyNotTrusted as e:
            raise DriverError(
                t("SSH 主机指纹未信任：{host}（{fp}）。请确认后重试（CLI 可加 --trust-ssh-host）",
                  host=e.hostname, fp=e.fingerprint),
                kind="ssh_host_key",
            ) from e
        except ssh_manager.MissingCredential as e:
            raise DriverError(str(e), kind="ssh_credential") from e
        except Exception as e:  # noqa: BLE001
            kind = ssh_manager._classify(e)
            target = ssh_manager.target_label(ssh_host)
            msg = ssh_manager._error_text(e, kind, target, min(timeout, 15.0))
            raise DriverError(
                t("SSH 隧道连接失败：{err}", err=msg),
                kind=f"ssh_{kind}",
            ) from e

    def _exec_direct(self, sql: str, *, expect_table: bool = False,
                     timeout: float = 30.0, database: str = "",
                     host_override: str = "", port_override: int = 0,
                     ignore_socket: bool = False) -> QueryResult:
        cnf = self._write_cnf(
            host_override=host_override,
            port_override=port_override,
            ignore_socket=ignore_socket,
        )
        t0 = time.perf_counter()
        try:
            argv = [
                self.cli,
                f"--defaults-extra-file={cnf}",
                # 不用 --raw：batch 模式会转义单元格内的 \n \t \\ 等，_parse_batch 才能按字面切行列
                "--batch",
                "--default-character-set=utf8mb4",
                # 新客户端连老服务端（如 8.x 客户端 → 5.7）时连接字符集会协商成 utf8（mb3），
                # 4 字节字符（emoji）会被输出为 ?；连接后显式 SET NAMES 才可靠（对同会话所有语句生效）
                "--init-command=SET NAMES utf8mb4",
                "-e", sql,
            ]
            db = (database or self.conn.get("database") or "").strip()
            if db:
                argv.extend(["--database", db])
            try:
                # 按字节读取、自行解码：text 模式的通用换行会把单元格里的裸 CR 当成换行，导致行错位
                run_kw: dict = {
                    "capture_output": True,
                    "timeout": timeout,
                    "check": False,
                    "env": _clean_env(),
                }
                flags = process_utils.no_window_flags()
                if flags:
                    run_kw["creationflags"] = flags
                proc = subprocess.run(argv, **run_kw)
            except subprocess.TimeoutExpired as e:
                raise DriverError(t("查询超时（{sec}s）", sec=int(timeout)),
                                  kind="timeout") from e
            except FileNotFoundError as e:
                raise DriverError(t("未找到 mysql 客户端"), kind="no_tool") from e
        finally:
            try:
                os.remove(cnf)
            except OSError:
                pass

        ms = (time.perf_counter() - t0) * 1000
        err = _decode_output(proc.stderr).strip()
        if proc.returncode != 0:
            kind = "auth" if "Access denied" in err else "failed"
            raise DriverError(err or t("mysql 执行失败（退出码 {code}）",
                                       code=proc.returncode), kind=kind)

        columns, rows = _parse_batch(_decode_output(proc.stdout))
        return QueryResult(columns=columns, rows=rows, elapsed_ms=round(ms, 1),
                           sql=sql, row_count=len(rows))

    def _write_cnf(self, *, host_override: str = "", port_override: int = 0,
                   ignore_socket: bool = False) -> str:
        host = (host_override or self.conn.get("host") or "127.0.0.1").strip()
        port = int(port_override or self.conn.get("port") or 3306)
        user = (self.conn.get("user") or "").strip()
        password = self.conn.get("password") or ""
        socket = "" if ignore_socket else (self.conn.get("socket") or "").strip()
        lines = ["[client]", f"user={user}", f"host={host}", f"port={port}"]
        if ignore_socket:
            lines.append("protocol=tcp")
        if password:
            # 值可能含特殊字符：用引号包一层并转义
            safe = password.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'password="{safe}"')
        if socket:
            lines.append(f"socket={socket}")
        fd, path = tempfile.mkstemp(prefix="phpvm-mysql-", suffix=".cnf")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            file_backup.set_secret_permissions(path)
        except OSError:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        return path


def _first_keyword(sql: str) -> str:
    """去掉前导注释与空白后取首关键字（小写）。"""
    s = (sql or "").lstrip()
    while s:
        if s.startswith("--") or s.startswith("#"):
            nl = s.find("\n")
            if nl < 0:
                return ""
            s = s[nl + 1:].lstrip()
        elif s.startswith("/*"):
            end = s.find("*/")
            if end < 0:
                return ""
            s = s[end + 2:].lstrip()
        else:
            break
    if not s:
        return ""
    return s.split(None, 1)[0].strip("(;").lower()


def _lit(value: str) -> str:
    s = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return "'" + s + "'"


# mysql --batch（非 raw）对单元格做的转义：\0 \b \n \r \t \Z \\（其它反斜杠原样保留）
_BATCH_UNESCAPE = {"0": "\x00", "b": "\b", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a", "\\": "\\"}


def _unescape_batch(cell: str) -> str:
    """还原 ``mysql --batch`` 的单元格转义（从左到右扫描，避免 ``\\\\n`` 被误读成换行）。"""
    if "\\" not in cell:
        return cell
    out: list[str] = []
    i, n = 0, len(cell)
    while i < n:
        ch = cell[i]
        if ch == "\\" and i + 1 < n and cell[i + 1] in _BATCH_UNESCAPE:
            out.append(_BATCH_UNESCAPE[cell[i + 1]])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _decode_output(data) -> str:
    """子进程输出（bytes）按 UTF-8 解码；不做换行归一化，保留单元格里的原始字符。"""
    if not data:
        return ""
    if isinstance(data, str):
        return data
    return data.decode("utf-8", errors="replace")


def _parse_batch(text: str) -> tuple[list[str], list[list[str]]]:
    """解析 ``mysql --batch``（非 raw）输出：首行表头，制表符分列，换行分行，单元格反转义。

    因为单元格内的换行 / 制表符都已被转义，原始输出里的换行只会是行分隔、制表符只会是列分隔，
    所以按字面切分即可（不用 csv：单元格里的引号会吞掉后续内容）。
    字段数与表头不一致时直接报错，而不是补空 / 截断：错位的行若被展示或用于写入，
    行编辑 / 删除会定位到错误的主键（ADR 47）。
    """
    if not text or not text.strip():
        return [], []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    # 客户端不转义裸 CR / 退格 / Ctrl-Z，它们原样出现在单元格里；只有 Windows 文本模式下的
    # CRLF 行尾才需要剥掉。列名不会以 CR 结尾，表头以 CR 结尾即视为 CRLF 输出。
    if lines and lines[0].endswith("\r"):
        lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    table = [[_unescape_batch(c) for c in line.split("\t")] for line in lines]
    header = table[0]
    width = len(header)
    for idx, row in enumerate(table[1:], start=2):
        if len(row) != width:
            raise DriverError(
                t("mysql 输出解析失败：第 {n} 行字段数与表头不一致（{got}/{want}），已中止以避免数据错位",
                  n=idx, got=len(row), want=width),
                kind="parse")
    return header, table[1:]


def _clean_env() -> dict:
    env = dict(os.environ)
    env.pop("MYSQL_PWD", None)  # 避免继承不安全的明文环境变量抢优先
    return env
