# -*- coding: utf-8 -*-
"""P0 / P1 / P2 缺陷修复回归测试。"""
import argparse
import gc
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from unittest import mock

import cli
from cli_app import cmd_ai, cmd_core, cmd_data, cmd_plugins, cmd_web
from cli_app.common import Result, set_root_parser
from core import backup_bundle, diag, file_backup, hosts_manager, nginx_layout
from core import project_config, site_service, ssh_manager
from core.config import Config, DEFAULT_SETTINGS
from core.db import facade, mysql_cli, sql_guard
from core.db.base import DriverError, QueryResult
from core.plugins.cert_watch import watch as cert_watch
from core.vhost_manager import VhostEntry, VhostManager


class CliArgAndCommandFixesTest(unittest.TestCase):
    def test_services_start_all_accepts_php_arg(self):
        parser = cli.build_parser()
        args = parser.parse_args(["services", "start-all", "--php", "newest", "--dry-run"])
        self.assertEqual(args.command, "services.start-all")
        self.assertEqual(args.php, "newest")
        self.assertTrue(args.dry_run)
        # systemd-status 不应再接受 --php
        with mock.patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["services", "systemd-status", "--php", "newest"])
        self.assertEqual(ctx.exception.code, 2)

    def test_keymouse_daemon_without_subcommand_does_not_stop(self):
        parser = cli.build_parser()
        args = parser.parse_args(["keymouse", "daemon"])
        self.assertIsNone(getattr(args, "func", None))
        # 直接调用 cmd_keymouse_daemon(daemon_action=None) 也不能落入 stop
        r = Result()
        ns = argparse.Namespace(daemon_action=None, dry_run=False)
        out = cmd_plugins.cmd_keymouse_daemon(ns, r)
        self.assertFalse(out.ok)

    def test_mcp_invoke_catches_system_exit(self):
        parser = cli.build_parser()
        set_root_parser(parser)
        res = cmd_ai._invoke(["site", "create", "--not-a-real-flag"])
        self.assertFalse(res["ok"])
        self.assertIn("error", res["data"])

    def test_module_enable_required_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(os.path.join(td, "config.json"))
            ns = argparse.Namespace(keys=["php"], dry_run=True)
            with mock.patch.object(cmd_core.c, "new_config", return_value=cfg):
                res = cmd_core.cmd_module_enable(ns, Result())
            self.assertTrue(res.ok)
            # 停用刚需模块仍应拒绝
            with mock.patch.object(cmd_core.c, "new_config", return_value=cfg):
                res_dis = cmd_core.cmd_module_disable(ns, Result())
            self.assertFalse(res_dis.ok)

    def test_config_set_rejects_multidot_and_bool_port(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(os.path.join(td, "config.json"))
            with mock.patch.object(cmd_core.c, "new_config", return_value=cfg):
                r1 = cmd_core.cmd_config_set(
                    argparse.Namespace(key="settings.a.b", value="1", dry_run=True),
                    Result(),
                )
                self.assertFalse(r1.ok)
                r2 = cmd_core.cmd_config_set(
                    argparse.Namespace(key="ports.php82", value="true", dry_run=True),
                    Result(),
                )
                self.assertFalse(r2.ok)

    def test_db_conn_add_ssh_stdin_does_not_crash(self):
        ns = argparse.Namespace(
            name="demo", engine="mysql", host="127.0.0.1", port=3306,
            user="root", database="", socket="", path="", mysql_cli="",
            ssh_host="10.0.0.1", ssh_port=22, ssh_user="deploy",
            ssh_auth="password", ssh_key_path="", access="readonly",
            password_stdin=False, ssh_password_stdin=True,
            ssh_passphrase_stdin=False, dry_run=True, yes=False,
        )
        with mock.patch("sys.stdin", io.StringIO("s3cr3t\n")), \
                mock.patch("core.db.facade.add_connection",
                           return_value={"dry_run": True, "connection": {"name": "demo", "engine": "mysql"}}) as m_add:
            res = cmd_data.cmd_db_conn_add(ns, Result())
        self.assertTrue(res.ok)
        self.assertEqual(m_add.call_args.kwargs["ssh_password"], "s3cr3t")

    def test_sqlite_cli_catches_sqlite_error(self):
        with tempfile.TemporaryDirectory() as td:
            bad = os.path.join(td, "corrupt.sqlite")
            with open(bad, "wb") as f:
                f.write(b"not a valid sqlite database file at all")
            res = cmd_data.cmd_sqlite_tables(argparse.Namespace(path=bad), Result())
            self.assertFalse(res.ok)
            self.assertIn("error", res.data)

    def test_hosts_add_dry_run_uses_custom_ip(self):
        ns = argparse.Namespace(domains=["app.test"], ip="10.0.0.2", dry_run=True)
        with mock.patch("core.hosts_manager.mapping_for_domains",
                        return_value={"app.test": "10.0.0.2"}):
            res = cmd_web.cmd_hosts_add(ns, Result())
        self.assertTrue(res.ok)
        self.assertEqual(res.data["already"], ["app.test"])
        self.assertEqual(res.data["conflict"], [])

    def test_site_sync_port_validates_range(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(os.path.join(td, "config.json"))
            ns = argparse.Namespace(old=9082, new=99999, dry_run=True, reload=False)
            with mock.patch.object(cmd_web.c, "new_config", return_value=cfg):
                res = cmd_web.cmd_site_sync_port(ns, Result())
            self.assertFalse(res.ok)


class SqlGuardAndMysqlDriverTest(unittest.TestCase):
    def test_executable_comments_blocked(self):
        self.assertTrue(sql_guard.writes_file("SELECT 1 /*!50000 INTO OUTFILE '/tmp/a' */"))
        self.assertEqual(
            sql_guard.classify_sql("SELECT 1 /*!50000 INTO OUTFILE '/tmp/a' */").kind,
            "forbidden",
        )
        stmts = sql_guard.split_statements("SELECT 1 /*!50000 ; DROP TABLE users */")
        self.assertEqual(len(stmts), 2)
        self.assertEqual(
            sql_guard.classify_sql("/*!50000 DROP TABLE users */").kind,
            "forbidden",
        )
        # 字符串内的 /*! 和普通块注释仍被视为正常查询
        self.assertEqual(
            sql_guard.classify_sql("SELECT '/*!50000 not comment */'").kind,
            "read",
        )
        self.assertEqual(
            sql_guard.classify_sql("SELECT /* harmless */ 1").kind,
            "read",
        )

    def test_mysql_driver_query_guards_and_no_blind_retry(self):
        drv = object.__new__(mysql_cli.MysqlCliDriver)
        drv.conn = {"engine": "mysql", "access_mode": "readonly"}
        drv.trust_ssh = False
        drv.cli = "mysql"

        # 拒绝 CTE 写操作
        with self.assertRaises(DriverError):
            drv.query("WITH cte AS (SELECT 1) DELETE FROM users")
        # 拒绝可执行注释
        with self.assertRaises(DriverError):
            drv.query("SELECT 1 /*!50000 INTO OUTFILE '/tmp/x' */")

        # 允许字符串字面量里的分号，且 auth 错误不重试
        calls = []

        def fake_exec(sql, **kwargs):
            calls.append(sql)
            raise DriverError("Access denied", kind="auth")

        drv._exec = fake_exec
        with self.assertRaises(DriverError) as ctx:
            drv.query("SELECT 'a;b' AS s")
        self.assertEqual(ctx.exception.kind, "auth")
        self.assertEqual(len(calls), 1)

    def test_mysql_select_table_limit_replacement_safe(self):
        drv = object.__new__(mysql_cli.MysqlCliDriver)
        drv.conn = {"engine": "mysql", "database": "app"}
        drv.trust_ssh = False
        drv.cli = "mysql"
        drv._exec = lambda sql, **kw: QueryResult(columns=["id"], rows=[["1"]], sql=sql)
        res = drv.select_table(
            "notes",
            filters=[mysql_cli.Filter(column="body", op="eq", value="LIMIT 11")],
            limit=10,
            offset=0,
        )
        self.assertIn("'LIMIT 11'", res.sql)
        self.assertTrue(res.sql.endswith("LIMIT 10 OFFSET 0"))


class SqliteConnectionClosingTest(unittest.TestCase):
    def test_facade_reads_emit_no_resource_warnings(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "sample.sqlite")
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("INSERT INTO items VALUES (1, 'alpha')")
            conn.commit()
            conn.close()

            store_path = os.path.join(td, "db_connections.json")
            audit_dir = os.path.join(td, "db_audit")
            with mock.patch("core.db.store.connections_path", return_value=store_path), \
                    mock.patch("core.db.audit.audit_dir", return_value=audit_dir):
                added = facade.add_connection({"name": "s", "engine": "sqlite", "path": db_path})
                cid = added["connection"]["id"]
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always", ResourceWarning)
                    self.assertTrue(facade.test_connection(cid)["ok"])
                    self.assertEqual(facade.list_databases(cid)["databases"], ["main"])
                    self.assertEqual(len(facade.list_tables(cid)["tables"]), 1)
                    self.assertEqual(len(facade.list_columns(cid, "items")["columns"]), 2)
                    self.assertEqual(facade.select_rows(cid, "items")["row_count"], 1)
                    self.assertEqual(facade.table_info(cid, "items")["table"], "items")
                    self.assertEqual(facade.query_sql(cid, "SELECT * FROM items")["row_count"], 1)
                    gc.collect()
            res_warns = [w for w in caught if issubclass(w.category, ResourceWarning)]
            self.assertEqual(res_warns, [])


class CoreRegressionFixesTest(unittest.TestCase):
    def test_config_deepcopy_and_validate_port_bool(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(os.path.join(td, "config.json"))
            cfg.settings["disabled_modules"].append("redis")
            self.assertNotIn("redis", DEFAULT_SETTINGS["disabled_modules"])
            self.assertIsNotNone(Config.validate_port(True))
            self.assertIsNotNone(Config.validate_port(False))
            self.assertIsNone(Config.validate_port(9082))

    def test_vhost_set_site_php_updates_all_matching_blocks(self):
        with tempfile.TemporaryDirectory() as td:
            conf = os.path.join(td, "app.test.conf")
            content = (
                "server {\n"
                "    listen 80;\n"
                "    server_name app.test;\n"
                "    location ~ \\.php$ {\n"
                "        fastcgi_pass 127.0.0.1:9081;\n"
                "    }\n"
                "}\n"
                "server {\n"
                "    listen 443 ssl;\n"
                "    server_name app.test;\n"
                "    location ~ \\.php$ {\n"
                "        fastcgi_pass 127.0.0.1:9081;\n"
                "    }\n"
                "}\n"
            )
            with open(conf, "w", encoding="utf-8") as f:
                f.write(content)
            vm = VhostManager(Config(os.path.join(td, "config.json")))
            vm.nginx.test_config = lambda: "test is successful"
            res = vm.set_site_php(conf, "app.test", 9084)
            self.assertTrue(res["ok"])
            with open(conf, "r", encoding="utf-8") as f:
                updated = f.read()
            self.assertEqual(updated.count("127.0.0.1:9084"), 2)
            self.assertNotIn("9081", updated)

    def test_remove_site_cleans_and_rolls_back_symlink(self):
        if os.name == "nt":
            self.skipTest("symlink layout test is POSIX-only")
        with tempfile.TemporaryDirectory() as td:
            sa = os.path.join(td, "sites-available")
            se = os.path.join(td, "sites-enabled")
            os.makedirs(sa)
            os.makedirs(se)
            conf = os.path.join(sa, "app.test.conf")
            with open(conf, "w", encoding="utf-8") as f:
                f.write("server { server_name app.test; }\n")
            layout = nginx_layout.NginxSiteLayout("sites-enabled", sa, se, True)
            nginx_layout.ensure_enabled_link(layout, conf)
            link = nginx_layout.enabled_link_path(layout, conf)
            self.assertTrue(os.path.lexists(link))

            fake_nginx = mock.MagicMock()
            fake_nginx.layout = layout
            fake_nginx.exe = __file__
            fake_nginx.test_config.return_value = "nginx: configuration file test failed"
            fake_vm = mock.MagicMock()
            fake_vm.main_conf = os.path.join(td, "nginx.conf")
            fake_vm.nginx = fake_nginx

            with mock.patch("core.site_service.VhostManager", return_value=fake_vm):
                res = site_service.remove_site(conf, reload=False)
            self.assertFalse(res["ok"])
            self.assertTrue(res["rolled_back"])
            self.assertTrue(os.path.isfile(conf))
            self.assertTrue(os.path.lexists(link))

            # 成功删除时应同步摘掉 symlink
            fake_nginx.test_config.return_value = "test is successful"
            with mock.patch("core.site_service.VhostManager", return_value=fake_vm):
                res_ok = site_service.remove_site(conf, reload=False)
            self.assertTrue(res_ok["ok"])
            self.assertFalse(os.path.exists(conf))
            self.assertFalse(os.path.lexists(link))

    def test_ssh_drain_respects_deadline_under_continuous_output(self):
        class FloodChan:
            def recv_ready(self):
                return True

            def recv(self, n):
                return b"x" * 16

            def recv_stderr_ready(self):
                return False

            def exit_status_ready(self):
                return False

            def recv_exit_status(self):
                return 0

        times = iter([100.0, 100.5, 102.0])
        with mock.patch("core.ssh_manager.time.time", side_effect=lambda: next(times)):
            _so, _se, status, truncated, timed_out = ssh_manager._drain(FloodChan(), 1.0, 1024)
        self.assertTrue(timed_out)
        self.assertTrue(truncated)
        self.assertEqual(status, -1)

    def test_backup_restore_removes_created_files_on_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(os.path.join(td, "config.json"))
            vhost_dir = os.path.join(td, "vhost")
            os.makedirs(vhost_dir)
            zpath = os.path.join(td, "bundle.zip")
            manifest = {"files": [{"kind": "vhost", "arc": "vhost/new.conf"}]}
            with zipfile.ZipFile(zpath, "w") as z:
                z.writestr("manifest.json", json.dumps(manifest))
                z.writestr("vhost/new.conf", "broken config")

            fake_vm = mock.MagicMock()
            fake_vm.vhost_dir = vhost_dir
            fake_vm.main_conf = os.path.join(td, "nginx.conf")
            fake_vm.nginx.exe = __file__
            fake_vm.nginx.test_config.return_value = "test failed"

            with mock.patch("core.backup_bundle.VhostManager", return_value=fake_vm):
                res = backup_bundle.restore_bundle(zpath, config=cfg)
            self.assertFalse(res["ok"])
            self.assertTrue(res["rolled_back"])
            self.assertFalse(os.path.exists(os.path.join(vhost_dir, "new.conf")))

    def test_project_config_no_implicit_hosts_write(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(os.path.join(td, "config.json"))
            vm = mock.MagicMock()
            vm.scan.return_value = []
            proj = {"php": "php82", "domains": ["demo.test"], "services": [], "hosts": True, "start": False}
            with mock.patch("core.project_config.hosts_manager.ensure_entries") as m_hosts:
                res = project_config.apply_project(proj, cfg, vm, hosts=False)
            self.assertTrue(res["ok"])
            m_hosts.assert_not_called()
            self.assertTrue(any("hosts" in w for w in res["warnings"]))

    def test_cert_watch_no_tool_keys(self):
        with mock.patch("core.plugins.cert_watch.watch.shutil.which", return_value=None):
            res = cert_watch.report()
        self.assertIs(res["ok"], False)
        self.assertEqual(res["valid"], 0)

    def test_diag_error_log_severity_direction(self):
        with tempfile.TemporaryDirectory() as td:
            err_log = os.path.join(td, "error.log")
            entry = VhostEntry(file="a.conf", server_name="app.test", port=9082, root="/tmp")
            with open(err_log, "w", encoding="utf-8") as f:
                f.write("app.test upstream 502 error\n" * 2)
            self.assertEqual(diag.check_error_log(entry, td).level, diag.LEVEL_WARN)
            with open(err_log, "w", encoding="utf-8") as f:
                f.write("app.test upstream 502 error\n" * 5)
            self.assertEqual(diag.check_error_log(entry, td).level, diag.LEVEL_ERR)

    def test_atomic_write_json_cleans_tmp_on_type_error(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, "out.json")
            with self.assertRaises(TypeError):
                file_backup.atomic_write_json(target, {"bad": object()})
            self.assertEqual(os.listdir(td), [])

    def test_i18n_scan_fail_under_equals_zero(self):
        proc = subprocess.run(
            [sys.executable, "_i18n_scan.py", "--fail-under=0"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[en]", proc.stdout)

    def test_i18n_scan_writes_lf_keys_file(self):
        """生成物一律 LF：Windows 文本模式会把 \n 翻成 \r\n，造成整份 _keys.json diff。"""
        proc = subprocess.run(
            [sys.executable, "_i18n_scan.py"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "i18n", "_keys.json"), "rb") as f:
            data = f.read()
        self.assertNotIn(b"\r\n", data)


if __name__ == "__main__":
    unittest.main()
