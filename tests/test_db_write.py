# -*- coding: utf-8 -*-
"""读写模式（ADR 47）：默认只读、确认门禁、审计留痕、行级增删改、SQL 分类。"""
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n
from core.db import audit, facade, sql_guard, store, writes
from core.db.base import ColumnInfo, DriverError, ReadOnlyError
from core.db.mysql_cli import MysqlCliDriver
from core.db.sqlite_file import SqliteFileDriver


def _audit_rows(kind_prefix: str = "") -> list[dict]:
    rows = audit.list_entries(limit=1000)
    return [r for r in rows if r.get("kind", "").startswith(kind_prefix)]


class _SqliteRwBase(unittest.TestCase):
    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(_i18n.set_language, self._lang)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

        self.db = os.path.join(self._tmp.name, "demo.sqlite")
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, status TEXT)")
        conn.execute("CREATE TABLE logs (msg TEXT)")  # 无主键
        conn.executemany(
            "INSERT INTO users(name, status) VALUES (?, ?)",
            [("alice", "active"), ("bob", "inactive"), ("carol", "active")],
        )
        conn.execute("INSERT INTO logs(msg) VALUES ('hello')")
        conn.commit()
        conn.close()

        env = mock.patch.dict(os.environ, {
            "PHPVM_DB_CONNECTIONS": os.path.join(self._tmp.name, "db_connections.json"),
            "PHPVM_DB_AUDIT_DIR": os.path.join(self._tmp.name, "db_audit"),
        })
        env.start()
        self.addCleanup(env.stop)
        from core import file_backup
        mock.patch.object(file_backup, "set_secret_permissions", return_value=True).start()
        self.addCleanup(mock.patch.stopall)

        out = store.add({"name": "app", "engine": "sqlite", "path": self.db})
        self.ro_id = out["connection"]["id"]

    def _make_rw(self) -> str:
        """把 app 切为读写（带确认）。"""
        facade.update_connection(self.ro_id, {"access_mode": "readwrite"}, confirm=True)
        return self.ro_id

    def _sql(self, sql: str, params=()):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()


class DefaultAccessTest(_SqliteRwBase):
    def test_new_connection_defaults_to_readonly(self):
        row = store.get(self.ro_id, include_secret=True)
        self.assertEqual(row["access_mode"], "readonly")
        self.assertEqual(store.public(row)["access_mode"], "readonly")

    def test_invalid_access_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            store.add({"name": "bad", "engine": "sqlite", "path": self.db,
                       "access_mode": "superuser"})

    def test_readonly_refuses_sql_write_even_with_confirm(self):
        with self.assertRaises(ReadOnlyError):
            facade.execute_sql_write(self.ro_id, "DELETE FROM users WHERE id = 1",
                                     confirm=True)
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)

    def test_readonly_refuses_row_update_and_delete(self):
        with self.assertRaises(ReadOnlyError):
            facade.update_row(self.ro_id, "users", pk={"id": "1"},
                              values={"name": "x"}, confirm=True)
        with self.assertRaises(ReadOnlyError):
            facade.delete_rows(self.ro_id, "users", pks=[{"id": "1"}], confirm=True)
        self.assertEqual(self._sql("SELECT name FROM users WHERE id = 1"), [("alice",)])

    def test_sqlite_driver_opened_readonly_cannot_write(self):
        drv = SqliteFileDriver(dict(store.get(self.ro_id, include_secret=True)))
        try:
            with self.assertRaises(DriverError):
                drv.execute_write("UPDATE users SET name = 'x' WHERE id = 1")
        finally:
            drv.close()
        self.assertEqual(self._sql("SELECT name FROM users WHERE id = 1"), [("alice",)])


class ConfirmGateTest(_SqliteRwBase):
    def test_switch_to_readwrite_requires_confirm(self):
        with self.assertRaises(ValueError):
            facade.update_connection(self.ro_id, {"access_mode": "readwrite"})
        self.assertEqual(store.get(self.ro_id)["access_mode"], "readonly")

    def test_switch_dry_run_does_not_need_confirm_and_does_not_persist(self):
        out = facade.update_connection(self.ro_id, {"access_mode": "readwrite"}, dry_run=True)
        self.assertTrue(out["dry_run"])
        self.assertEqual(store.get(self.ro_id)["access_mode"], "readonly")

    def test_switch_with_confirm_persists(self):
        facade.update_connection(self.ro_id, {"access_mode": "readwrite"}, confirm=True)
        self.assertEqual(store.get(self.ro_id)["access_mode"], "readwrite")

    def test_switching_back_to_readonly_needs_no_confirm(self):
        self._make_rw()
        facade.update_connection(self.ro_id, {"access_mode": "readonly"})
        self.assertEqual(store.get(self.ro_id)["access_mode"], "readonly")

    def test_add_readwrite_connection_requires_confirm(self):
        with self.assertRaises(ValueError):
            facade.add_connection({"name": "rw", "engine": "sqlite", "path": self.db,
                                   "access_mode": "readwrite"})
        out = facade.add_connection({"name": "rw", "engine": "sqlite", "path": self.db,
                                     "access_mode": "readwrite"}, confirm=True)
        self.assertEqual(out["connection"]["access_mode"], "readwrite")

    def test_sql_write_requires_confirm(self):
        self._make_rw()
        with self.assertRaises(ValueError):
            facade.execute_sql_write(self.ro_id, "DELETE FROM users WHERE id = 1")
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)
        self.assertEqual(_audit_rows("dml."), [])


class SqlWriteTest(_SqliteRwBase):
    def test_dry_run_changes_nothing_and_writes_no_audit(self):
        self._make_rw()
        out = facade.execute_sql_write(self.ro_id, "DELETE FROM users WHERE id = 1",
                                       dry_run=True)
        self.assertTrue(out["dry_run"])
        self.assertFalse(out["full_table"])
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)
        self.assertEqual(_audit_rows("dml."), [])

    def test_update_by_where_persists_and_audits_pending_then_ok(self):
        self._make_rw()
        out = facade.execute_sql_write(
            self.ro_id, "UPDATE users SET status = 'gone' WHERE id = 2", confirm=True)
        self.assertEqual(out["affected_rows"], 1)
        self.assertEqual(self._sql("SELECT status FROM users WHERE id = 2"), [("gone",)])
        rows = [r for r in reversed(_audit_rows("dml.update"))]
        self.assertEqual([r["result"] for r in rows], ["pending", "ok"])
        self.assertEqual(rows[0]["kind"], "dml.update")
        self.assertIn("UPDATE users", rows[0]["sql"])
        self.assertTrue(rows[0]["confirm"])

    def test_full_table_delete_is_refused_without_flag(self):
        self._make_rw()
        with self.assertRaises(ValueError):
            facade.execute_sql_write(self.ro_id, "DELETE FROM users", confirm=True)
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)

    def test_full_table_delete_with_flag_runs(self):
        self._make_rw()
        out = facade.execute_sql_write(self.ro_id, "DELETE FROM users", confirm=True,
                                       allow_full_table=True)
        self.assertEqual(out["affected_rows"], 3)
        self.assertEqual(self._sql("SELECT * FROM users"), [])

    def test_select_ddl_and_multi_statement_are_refused(self):
        self._make_rw()
        for sql in ("SELECT * FROM users",
                    "DROP TABLE users",
                    "DELETE FROM users WHERE id = 1; DELETE FROM users WHERE id = 2",
                    "PRAGMA journal_mode = DELETE"):
            with self.subTest(sql=sql), self.assertRaises((DriverError, ValueError)):
                facade.execute_sql_write(self.ro_id, sql, confirm=True,
                                         allow_full_table=True)
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)
        self.assertTrue(os.path.isfile(self.db))

    def test_execution_error_is_audited_as_error(self):
        self._make_rw()
        with self.assertRaises(DriverError):
            facade.execute_sql_write(self.ro_id, "UPDATE users SET no_such_col = 1 WHERE id = 1",
                                     confirm=True)
        results = [r["result"] for r in reversed(_audit_rows("dml.update"))]
        self.assertEqual(results, ["pending", "error"])

    def test_audit_failure_aborts_before_execution(self):
        self._make_rw()
        with mock.patch.object(audit, "append", side_effect=OSError("disk full")):
            with self.assertRaises(DriverError) as cm:
                facade.execute_sql_write(self.ro_id, "DELETE FROM users WHERE id = 1",
                                         confirm=True)
        self.assertEqual(cm.exception.kind, "audit_failed")
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)

    def test_ok_audit_failure_reports_warning_after_write(self):
        self._make_rw()
        real_append = audit.append
        calls = {"n": 0}

        def flaky(entry):
            calls["n"] += 1
            if entry.get("result") == "ok":
                raise OSError("no space")
            return real_append(entry)

        with mock.patch.object(audit, "append", side_effect=flaky):
            out = facade.execute_sql_write(self.ro_id, "DELETE FROM users WHERE id = 1",
                                           confirm=True)
        self.assertEqual(out["affected_rows"], 1)
        self.assertTrue(out.get("warnings"))
        self.assertEqual(len(self._sql("SELECT * FROM users")), 2)


class RowOpsTest(_SqliteRwBase):
    def test_update_row_by_pk_sends_only_changed_columns(self):
        self._make_rw()
        out = facade.update_row(self.ro_id, "users", pk={"id": "1"},
                                values={"name": "ALICE", "status": None}, confirm=True)
        self.assertEqual(out["affected_rows"], 1)
        self.assertEqual(self._sql("SELECT name, status FROM users WHERE id = 1"),
                         [("ALICE", None)])
        self.assertEqual(self._sql("SELECT name FROM users WHERE id = 2"), [("bob",)])

    def test_update_row_pk_must_cover_primary_key(self):
        self._make_rw()
        with self.assertRaises(ValueError):
            facade.update_row(self.ro_id, "users", pk={"name": "alice"},
                              values={"status": "x"}, confirm=True)

    def test_update_row_unknown_column_is_refused(self):
        self._make_rw()
        with self.assertRaises(ValueError):
            facade.update_row(self.ro_id, "users", pk={"id": "1"},
                              values={"nope": "x"}, confirm=True)

    def test_table_without_primary_key_cannot_be_row_edited(self):
        self._make_rw()
        with self.assertRaises(ValueError):
            facade.update_row(self.ro_id, "logs", pk={"msg": "hello"},
                              values={"msg": "bye"}, confirm=True)
        with self.assertRaises(ValueError):
            facade.delete_rows(self.ro_id, "logs", pks=[{"msg": "hello"}], confirm=True)
        self.assertEqual(self._sql("SELECT msg FROM logs"), [("hello",)])

    def test_update_row_requires_confirm(self):
        self._make_rw()
        with self.assertRaises(ValueError):
            facade.update_row(self.ro_id, "users", pk={"id": "1"}, values={"name": "x"})
        self.assertEqual(self._sql("SELECT name FROM users WHERE id = 1"), [("alice",)])

    def test_update_row_dry_run_returns_readable_sql(self):
        self._make_rw()
        out = facade.update_row(self.ro_id, "users", pk={"id": "1"},
                                values={"name": "O'Neil"}, dry_run=True)
        self.assertTrue(out["dry_run"])
        self.assertIn("'O''Neil'", out["sql"])
        self.assertNotIn("?", out["sql"])
        self.assertEqual(self._sql("SELECT name FROM users WHERE id = 1"), [("alice",)])

    def test_delete_rows_by_pk(self):
        self._make_rw()
        out = facade.delete_rows(self.ro_id, "users",
                                 pks=[{"id": "1"}, {"id": "2"}], confirm=True)
        self.assertEqual(out["affected_rows"], 2)
        self.assertEqual(self._sql("SELECT id FROM users"), [(3,)])

    def test_delete_missing_row_warns(self):
        self._make_rw()
        out = facade.delete_rows(self.ro_id, "users", pks=[{"id": "99"}], confirm=True)
        self.assertEqual(out["affected_rows"], 0)
        self.assertTrue(out.get("warnings"))
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)

    def test_row_delete_dry_run_changes_nothing(self):
        self._make_rw()
        out = facade.delete_rows(self.ro_id, "users", pks=[{"id": "1"}], dry_run=True)
        self.assertEqual(out["rows"], 1)
        self.assertEqual(len(self._sql("SELECT * FROM users")), 3)


class MysqlWriteMockTest(unittest.TestCase):
    """MySQL 走本机 mysql 客户端；这里 mock 掉进程调用，只校验 SQL 形状与计数解析。"""

    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(_i18n.set_language, self._lang)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        env = mock.patch.dict(os.environ, {
            "PHPVM_DB_CONNECTIONS": os.path.join(self._tmp.name, "db_connections.json"),
            "PHPVM_DB_AUDIT_DIR": os.path.join(self._tmp.name, "db_audit"),
        })
        env.start()
        self.addCleanup(env.stop)
        from core import file_backup
        mock.patch.object(file_backup, "set_secret_permissions", return_value=True).start()
        mock.patch("core.db.mysql_cli.find_mysql_cli", return_value="/usr/bin/mysql").start()
        self.addCleanup(mock.patch.stopall)
        self.conn = {
            "id": "c1", "name": "shop", "engine": "mysql", "host": "127.0.0.1",
            "port": 3306, "user": "root", "database": "shop", "access_mode": "readwrite",
        }

    def _result(self, rows):
        from core.db.base import QueryResult
        return QueryResult(columns=["affected_rows"], rows=rows, elapsed_ms=1.0,
                           sql="", row_count=len(rows))

    def test_execute_write_appends_row_count_and_parses_it(self):
        drv = MysqlCliDriver(self.conn)
        captured = {}

        def fake_exec(sql, **kw):
            captured["sql"] = sql
            return self._result([["5"]])

        with mock.patch.object(MysqlCliDriver, "_exec", side_effect=fake_exec):
            n = drv.execute_write("UPDATE users SET a = 1 WHERE id = 1", database="shop")
        self.assertEqual(n, 5)
        self.assertIn("UPDATE users SET a = 1 WHERE id = 1", captured["sql"])
        self.assertTrue(captured["sql"].rstrip().endswith("SELECT ROW_COUNT() AS affected_rows"))

    def test_execute_write_readonly_connection_refused(self):
        conn = dict(self.conn, access_mode="readonly")
        drv = MysqlCliDriver(conn)
        with mock.patch.object(MysqlCliDriver, "_exec") as ex:
            with self.assertRaises(ReadOnlyError):
                drv.execute_write("DELETE FROM users WHERE id = 1")
            ex.assert_not_called()

    def test_execute_write_refuses_select_multi_and_bound_params(self):
        drv = MysqlCliDriver(self.conn)
        with mock.patch.object(MysqlCliDriver, "_exec") as ex:
            with self.assertRaises(DriverError):
                drv.execute_write("SELECT 1")
            with self.assertRaises(DriverError):
                drv.execute_write("DELETE FROM a WHERE id = 1; DELETE FROM b WHERE id = 1")
            with self.assertRaises(DriverError):
                drv.execute_write("DELETE FROM a WHERE id = %s", params=("1",))
            ex.assert_not_called()

    def test_query_path_rejects_outfile(self):
        drv = MysqlCliDriver(self.conn)
        with mock.patch.object(MysqlCliDriver, "_exec") as ex:
            with self.assertRaises(DriverError):
                drv.query("SELECT * FROM users INTO OUTFILE '/tmp/x.csv'")
            ex.assert_not_called()

    def test_facade_update_row_builds_mysql_statement(self):
        captured = {}

        def fake_exec(sql, **kw):
            captured.setdefault("sql", []).append(sql)
            return self._result([["1"]])

        cols = [
            ColumnInfo(name="id", type="int", nullable=False, primary_key=True),
            ColumnInfo(name="name", type="varchar(20)", nullable=True, primary_key=False),
        ]
        with mock.patch.object(MysqlCliDriver, "list_columns", return_value=cols), \
                mock.patch.object(MysqlCliDriver, "_exec", side_effect=fake_exec):
            conn_id = self._seed_mysql_connection()
            out = facade.update_row(conn_id, "users", pk={"id": "7"},
                                    values={"name": "x"}, confirm=True)
        self.assertEqual(out["affected_rows"], 1)
        stmt = captured["sql"][0]
        self.assertIn("UPDATE `shop`.`users` SET `name` = _utf8mb4 X'78'", stmt)
        self.assertIn("WHERE `id` = _utf8mb4 X'37' LIMIT 1", stmt)

    def _seed_mysql_connection(self) -> str:
        out = store.add({
            "name": "shop-rw", "engine": "mysql", "host": "127.0.0.1", "port": 3306,
            "user": "root", "database": "shop", "access_mode": "readwrite",
        })
        return out["connection"]["id"]


class WriteBuilderTest(unittest.TestCase):
    def test_mysql_literal_is_hex_and_null_is_bare(self):
        self.assertEqual(writes.mysql_literal("ab"), "_utf8mb4 X'6162'")
        self.assertEqual(writes.mysql_literal(None), "NULL")
        self.assertEqual(writes.mysql_literal(""), "_utf8mb4 X''")

    def test_display_literal_escapes_quote(self):
        self.assertEqual(writes.display_literal("O'Neil"), "'O''Neil'")
        self.assertEqual(writes.display_literal(None), "NULL")

    def test_sqlite_update_uses_bound_params(self):
        sql, params = writes.build_update("sqlite", "", "users",
                                          pk={"id": "3"}, values={"name": "x", "s": None})
        self.assertEqual(sql, 'UPDATE "users" SET "name" = ?, "s" = NULL WHERE "id" = ?')
        self.assertEqual(params, ["x", "3"])

    def test_mysql_update_and_delete_have_limit(self):
        sql, params = writes.build_update("mysql", "shop", "users",
                                          pk={"id": "3"}, values={"name": "x"})
        self.assertTrue(sql.startswith("UPDATE `shop`.`users` SET `name` = "))
        self.assertTrue(sql.endswith("LIMIT 1"))
        self.assertEqual(params, [])
        sql, _ = writes.build_delete("mysql", "shop", "users", pks=[{"id": "1"}, {"id": "2"}])
        self.assertTrue(sql.endswith("LIMIT 2"))
        self.assertIn(" OR ", sql)

    def test_sqlite_delete_multi_pk_or_with_params(self):
        sql, params = writes.build_delete("sqlite", "", "users",
                                          pks=[{"id": "1"}, {"id": "2"}])
        self.assertEqual(sql, 'DELETE FROM "users" WHERE ("id" = ?) OR ("id" = ?)')
        self.assertEqual(params, ["1", "2"])

    def test_delete_limits_row_count(self):
        pks = [{"id": str(i)} for i in range(writes.MAX_ROWS_PER_DELETE + 1)]
        with self.assertRaises(ValueError):
            writes.build_delete("sqlite", "", "users", pks=pks)

    def test_display_mode_inlines_values_and_drops_params(self):
        sql, params = writes.build_update("sqlite", "", "users",
                                          pk={"id": "3"}, values={"name": "x"},
                                          display=True)
        self.assertEqual(sql, 'UPDATE "users" SET "name" = \'x\' WHERE "id" = \'3\'')
        self.assertEqual(params, [])


class ClassifySqlTest(unittest.TestCase):
    def test_plain_reads(self):
        for sql in ("SELECT 1", "show tables", "WITH x AS (SELECT 1) SELECT * FROM x",
                    "EXPLAIN SELECT 1"):
            with self.subTest(sql=sql):
                self.assertEqual(sql_guard.classify_sql(sql).kind, "read")

    def test_dml_is_write_with_verb(self):
        c = sql_guard.classify_sql("insert into t(a) values (1)")
        self.assertEqual((c.kind, c.verb), ("write", "insert"))
        c = sql_guard.classify_sql("REPLACE INTO t VALUES (1)")
        self.assertEqual((c.kind, c.verb), ("write", "replace"))

    def test_with_dml_is_write(self):
        c = sql_guard.classify_sql(
            "WITH x AS (SELECT id FROM t) DELETE FROM t WHERE id IN (SELECT id FROM x)")
        self.assertEqual((c.kind, c.verb, c.has_where), ("write", "delete", True))

    def test_where_inside_string_or_comment_does_not_count(self):
        self.assertTrue(sql_guard.classify_sql(
            "DELETE FROM t WHERE note = 'where'").has_where)
        self.assertTrue(sql_guard.classify_sql("DELETE FROM t /* where */").full_table)
        self.assertTrue(sql_guard.classify_sql("UPDATE t SET a = 1 -- where").full_table)

    def test_semicolon_inside_string_is_not_a_separator(self):
        c = sql_guard.classify_sql("DELETE FROM t WHERE x = 'a;b'")
        self.assertEqual(c.kind, "write")

    def test_forbidden_shapes(self):
        for sql in ("SELECT 1; DROP TABLE t", "DROP TABLE t", "SET autocommit = 0",
                    "CREATE TABLE x (a int)", "SELECT * INTO OUTFILE '/tmp/x' FROM t",
                    "LOAD DATA INFILE '/etc/passwd' INTO TABLE t"):
            with self.subTest(sql=sql):
                self.assertEqual(sql_guard.classify_sql(sql).kind, "forbidden")

    def test_empty(self):
        self.assertEqual(sql_guard.classify_sql("   ").kind, "empty")


if __name__ == "__main__":
    unittest.main()
