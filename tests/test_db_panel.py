# -*- coding: utf-8 -*-
"""数据库面板：模块登记、SQLyog 编辑器/工具逻辑、结构 DDL 与自动刷新契约。"""
import csv
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n
from core import modules
from core.db import facade, mysql_cli, store
from tests import tk_support

load_tests = tk_support.load_module_in_fresh_interpreter("tests.test_db_panel")
from ui import db_sql_utils as sqlu


class DbModuleTest(unittest.TestCase):
    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")

    def tearDown(self):
        _i18n.set_language(self._lang)

    def test_db_is_registered_in_site_group(self):
        keys = {m["key"] for m in modules.MODULES}
        self.assertIn("db", keys)
        self.assertEqual(modules.group_of("db"), "site")
        self.assertFalse(modules.MODULES[
            next(i for i, m in enumerate(modules.MODULES) if m["key"] == "db")
        ]["required"])

    def test_sqlite_is_legacy_and_default_disabled(self):
        from core.config import DEFAULT_SETTINGS
        meta = next(m for m in modules.MODULES if m["key"] == "sqlite")
        self.assertTrue(meta.get("legacy"))
        self.assertIn("sqlite", DEFAULT_SETTINGS["disabled_modules"])
        self.assertIn("已并入", modules.label(meta))


class DbFilterComposeTest(unittest.TestCase):
    """筛选控件 → DSL，不依赖 Tk 显示。"""

    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")

    def tearDown(self):
        _i18n.set_language(self._lang)

    def test_compose_helpers_via_source(self):
        import inspect
        from ui import db_panel
        src = inspect.getsource(db_panel.DbPanel._compose_filter)
        self.assertIn("_NULL_OPS", src)
        self.assertIn("like", src)
        self.assertIn("isnull", "".join(op for _lab, op in db_panel._FILTER_OPS))
        build = inspect.getsource(db_panel.DbPanel._build)
        self.assertNotIn('text=t("加载表")', build)
        self.assertIn("_filter_col_cb", build)
        self.assertIn("EmptyState", build)
        self.assertIn("读写模式下的增删改会记录在这里", build)
        # 确认已使用 QueueDrainer 而不是手写轮询
        init_src = inspect.getsource(db_panel.DbPanel.__init__)
        self.assertIn("QueueDrainer", init_src)


class DbSqlUtilsTest(unittest.TestCase):
    """SQLyog 编辑器纯逻辑：多语句切分、光标提取、高亮、格式化、导出与排序。"""

    def test_split_statements_ignores_strings_and_comments(self):
        sql = (
            "-- comment with ; semicolon\n"
            "SELECT 'a;b' AS x FROM t1;\n"
            "/* block ; comment */\n"
            "SELECT \"c;d\" FROM t2 WHERE name = 'o''reilly;1';\n"
            "SELECT 3"
        )
        stmts = sqlu.split_statements(sql)
        self.assertEqual(len(stmts), 3)
        self.assertIn("SELECT 'a;b'", stmts[0][2])
        self.assertIn("FROM t2", stmts[1][2])
        self.assertEqual(stmts[2][2], "SELECT 3")

    def test_extract_statement_at_cursor(self):
        sql = "SELECT 1;\n\nSELECT 2;\nSELECT 3;"
        # 光标在第一条语句中
        self.assertEqual(sqlu.extract_statement_at(sql, 4), "SELECT 1")
        # 光标在第一条分号后
        self.assertEqual(sqlu.extract_statement_at(sql, 9), "SELECT 1")
        # 光标在第二条语句中
        pos2 = sql.index("SELECT 2") + 3
        self.assertEqual(sqlu.extract_statement_at(sql, pos2), "SELECT 2")
        # 光标在末尾
        self.assertEqual(sqlu.extract_statement_at(sql, len(sql)), "SELECT 3")

    def test_tokenize_sql_kinds(self):
        sql = "-- hi\nSELECT COUNT(*) FROM users WHERE id = 42 AND name = 'alice'"
        toks = sqlu.tokenize_sql(sql)
        kinds = {k for k, _s, _e in toks}
        self.assertTrue({"comment", "keyword", "function", "number", "string"} <= kinds)

    def test_format_sql_preserves_strings_and_uppercases_keywords(self):
        raw = "select id, name from users where status = 'select from' and age > 18 order by id desc;"
        formatted = sqlu.format_sql(raw)
        self.assertIn("SELECT id, name", formatted)
        self.assertIn("\nFROM users", formatted)
        self.assertIn("\nWHERE status = 'select from'", formatted)
        self.assertIn("\n  AND age > 18", formatted)
        self.assertIn("\nORDER BY id DESC;", formatted)

    def test_generate_sql_templates(self):
        s_mysql = sqlu.generate_sql("select", "users", database="app",
                                    columns=["id", "email"], engine="mysql")
        self.assertIn("`app`.`users`", s_mysql)
        self.assertIn("`id`, `email`", s_mysql)

        s_sqlite = sqlu.generate_sql("ddl", "users", engine="sqlite")
        self.assertIn("sqlite_master", s_sqlite)

        s_cnt = sqlu.generate_sql("count", "orders", engine="sqlite")
        self.assertIn('COUNT(*)', s_cnt)
        self.assertIn('"orders"', s_cnt)

    def test_row_formatters_and_csv_export(self):
        cols = ["id", "name", "note"]
        row = [1, "Alice", "NULL"]
        self.assertEqual(sqlu.format_row_tsv(row), "1\tAlice\tNULL")
        parsed = json.loads(sqlu.format_row_json(cols, row))
        self.assertEqual(parsed, {"id": 1, "name": "Alice", "note": None})

        ins = sqlu.format_row_insert("users", cols, [1, "O'Neil", None], engine="sqlite")
        self.assertEqual(
            ins,
            'INSERT INTO "users" ("id", "name", "note") VALUES (\'1\', \'O\'\'Neil\', NULL);',
        )

        with tempfile.TemporaryDirectory() as td:
            out_path = os.path.join(td, "out.csv")
            n = sqlu.export_rows_csv(out_path, cols, [[1, "Alice", "ok"], [2, "Bob", None]])
            self.assertEqual(n, 2)
            with open(out_path, "r", encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], cols)
            self.assertEqual(rows[1], ["1", "Alice", "ok"])
            self.assertEqual(rows[2], ["2", "Bob", ""])

    def test_sort_rows_numeric_and_nulls_last(self):
        rows = [["10", "b"], ["2", "a"], ["NULL", "z"], ["1", "c"]]
        asc = sqlu.sort_rows(rows, 0, reverse=False)
        self.assertEqual([r[0] for r in asc], ["1", "2", "10", "NULL"])
        desc = sqlu.sort_rows(rows, 0, reverse=True)
        self.assertEqual([r[0] for r in desc], ["10", "2", "1", "NULL"])

    def test_mysql_first_keyword_skips_comments(self):
        self.assertEqual(
            mysql_cli._first_keyword("-- comment\n/* block */ SELECT 1"),
            "select",
        )
        self.assertEqual(mysql_cli._first_keyword("# hash\nSHOW TABLES"), "show")


class DbTableInfoSqliteTest(unittest.TestCase):
    """验证 facade.table_info（列 + 索引 + DDL）与 query_sql(database=...)。"""

    def setUp(self):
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
        self.addCleanup(mock.patch.stopall)

        self._db_path = os.path.join(self._tmp.name, "demo.sqlite")
        con = sqlite3.connect(self._db_path)
        con.execute(
            "CREATE TABLE users ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "email TEXT NOT NULL UNIQUE, "
            "name TEXT DEFAULT ''"
            ")"
        )
        con.execute("CREATE INDEX idx_users_name ON users(name)")
        con.execute("INSERT INTO users (email, name) VALUES ('a@b.com', 'Alice')")
        con.commit()
        con.close()

        added = facade.add_connection({"name": "demo", "engine": "sqlite", "path": self._db_path})
        self._cid = added["connection"]["id"]

    def test_table_info_returns_columns_indexes_and_ddl(self):
        info = facade.table_info(self._cid, "users", database="main")
        col_names = [c["name"] for c in info["columns"]]
        self.assertEqual(col_names, ["id", "email", "name"])
        idx_names = {i["name"] for i in info["indexes"]}
        self.assertIn("idx_users_name", idx_names)
        self.assertIn("CREATE TABLE users", info["ddl"])

    def test_query_sql_accepts_database_param(self):
        res = facade.query_sql(self._cid, "SELECT email, name FROM users", database="main")
        self.assertEqual(res["columns"], ["email", "name"])
        self.assertEqual(res["rows"], [["a@b.com", "Alice"]])


class DbPanelSmokeTest(unittest.TestCase):
    """无显示环境时跳过；有显示时真建一次面板并验证多标签、排序、结构与主题切换。"""

    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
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
        self.addCleanup(mock.patch.stopall)

    def tearDown(self):
        _i18n.set_language(self._lang)

    def test_panel_builds_and_exercises_sqlyog_features(self):
        if not tk_support.has_display():
            self.skipTest("no display")
        try:
            root = tk_support.new_root()
        except Exception:  # noqa: BLE001
            self.skipTest("no display")
        try:
            from ui import theme
            from ui.db_panel import DbPanel
            store.add({"name": "app", "engine": "sqlite",
                       "path": os.path.join(self._tmp.name, "missing.sqlite")})
            notes = []
            panel = DbPanel(root, lambda msg, level="info": notes.append((msg, level)))
            self.assertTrue(hasattr(panel, "auto_refresh"))
            self.assertTrue(hasattr(panel, "refresh_theme"))
            panel.auto_refresh()
            self.assertEqual(len(panel._connections), 1)

            # 多标签编辑器：新建、设置 SQL、格式化、历史、关闭
            self.assertEqual(panel._editor.tab_count(), 1)
            panel._editor.new_tab(title="Tab 2", initial_sql="select 1 from dual;")
            self.assertEqual(panel._editor.tab_count(), 2)
            panel._editor.format_current()
            self.assertIn("SELECT 1", panel._editor.current_statement())
            panel._editor.push_history("SELECT 1;")
            panel._editor.close_current_tab()
            self.assertEqual(panel._editor.tab_count(), 1)

            # 结果网格渲染 + 列排序
            panel._render_grid({
                "columns": ["id", "name"],
                "rows": [["10", "Bob"], ["2", "Alice"]],
                "elapsed_ms": 1.5,
                "truncated": False,
            }, mode="sql")
            panel._sort_grid_by("id")
            self.assertEqual([r[0] for r in panel._grid_rows], ["2", "10"])

            # 结构 + 索引 + DDL 渲染
            panel._render_structure({
                "columns": [{"name": "id", "type": "INTEGER", "nullable": False, "primary_key": True}],
                "indexes": [{"name": "idx_id", "column": "id", "unique": True, "type": "BTREE"}],
                "ddl": "CREATE TABLE demo (id INTEGER PRIMARY KEY);",
            })
            self.assertEqual(len(panel._coltree.get_children()), 1)
            self.assertEqual(len(panel._idxtree.get_children()), 1)

            # 消息历史
            panel._append_message(ctx="app/main", ok=True, rows=2, ms=1.5,
                                  detail="SELECT * FROM demo", sql="SELECT * FROM demo")
            self.assertEqual(len(panel._msgtree.get_children()), 1)

            # 明/暗主题热切换
            theme.set_mode("dark")
            panel.refresh_theme()
            theme.set_mode("light")
            panel.refresh_theme()

            panel.destroy()
        finally:
            tk_support.destroy_root(root)


class DbSshTunnelTest(unittest.TestCase):
    """数据库连接可选 SSH 隧道：存储校验、脱敏与隧道转发调用。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("PHPVM_DB_CONNECTIONS")
        os.environ["PHPVM_DB_CONNECTIONS"] = os.path.join(self._tmp.name, "db_connections.json")

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("PHPVM_DB_CONNECTIONS", None)
        else:
            os.environ["PHPVM_DB_CONNECTIONS"] = self._old_env
        self._tmp.cleanup()

    def test_store_ssh_fields_validation_and_redaction(self) -> None:
        # 启用 SSH 但缺少 ssh_host/ssh_user 应校验失败
        with self.assertRaises(ValueError):
            store.add({
                "name": "bad-ssh",
                "engine": "mysql",
                "host": "127.0.0.1",
                "user": "root",
                "ssh_enabled": True,
            })

        out = store.add({
            "name": "prod-tunnel",
            "engine": "mysql",
            "host": "10.0.0.5",
            "port": 3306,
            "user": "app",
            "password": "db-secret",
            "ssh_enabled": True,
            "ssh_host": "bastion.example.com",
            "ssh_user": "deploy",
            "ssh_auth": "key",
            "ssh_key_path": "~/.ssh/id_ed25519",
            "ssh_passphrase": "key-secret",
        })
        pub = out["connection"]
        self.assertTrue(pub["ssh_enabled"])
        self.assertEqual(pub["ssh_port"], 22)
        self.assertNotIn("password", pub)
        self.assertNotIn("ssh_password", pub)
        self.assertNotIn("ssh_passphrase", pub)
        self.assertTrue(pub["has_password"])
        self.assertTrue(pub["has_ssh_passphrase"])
        self.assertTrue(pub["credential_ready"])

        # 编辑时不传 ssh_passphrase（None）应保留原值
        store.update(pub["id"], {"ssh_port": 2222, "ssh_passphrase": None})
        raw = store.get(pub["id"], include_secret=True)
        self.assertEqual(raw["ssh_port"], 2222)
        self.assertEqual(raw["ssh_passphrase"], "key-secret")

    def test_mysql_cli_uses_ssh_tunnel_and_local_port(self) -> None:
        import contextlib
        from unittest import mock

        captured = {}

        @contextlib.contextmanager
        def _fake_tunnel(ssh_host, remote_host, remote_port, timeout=15.0, trust=False):
            captured["ssh_host"] = ssh_host
            captured["remote"] = (remote_host, remote_port)
            captured["trust"] = trust
            yield ("127.0.0.1", 43210)

        def _fake_run(argv, **kw):
            for arg in argv:
                if arg.startswith("--defaults-extra-file="):
                    cnf_path = arg.split("=", 1)[1]
                    with open(cnf_path, "r", encoding="utf-8") as f:
                        captured["cnf"] = f.read()
            return mock.Mock(returncode=0, stdout="ok\n1\n", stderr="")

        conn = {
            "name": "intranet-db",
            "engine": "mysql",
            "host": "10.0.1.8",
            "port": 3307,
            "user": "readonly",
            "password": "pw",
            "socket": "/tmp/should-ignore.sock",
            "ssh_enabled": True,
            "ssh_host": "jump.example.com",
            "ssh_port": 2222,
            "ssh_user": "ops",
            "ssh_auth": "key",
            "ssh_key_path": "/Users/test/.ssh/id_rsa",
        }
        with mock.patch.object(mysql_cli, "find_mysql_cli", return_value="/usr/bin/mysql"), \
             mock.patch("core.ssh_manager.open_tunnel", side_effect=_fake_tunnel), \
             mock.patch.object(mysql_cli.subprocess, "run", side_effect=_fake_run):
            drv = mysql_cli.MysqlCliDriver(conn, trust_ssh=True)
            res = drv.test()

        self.assertTrue(res["ok"])
        self.assertEqual(captured["remote"], ("10.0.1.8", 3307))
        self.assertEqual(captured["ssh_host"]["host"], "jump.example.com")
        self.assertEqual(captured["ssh_host"]["port"], 2222)
        self.assertTrue(captured["trust"])
        self.assertIn("host=127.0.0.1", captured["cnf"])
        self.assertIn("port=43210", captured["cnf"])
        self.assertIn("protocol=tcp", captured["cnf"])
        self.assertNotIn("socket=", captured["cnf"])


if __name__ == "__main__":
    unittest.main()
