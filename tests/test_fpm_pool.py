# -*- coding: utf-8 -*-
"""每站点 PHP-FPM pool 文件后端（ADR 44）。"""
import os
import tempfile
import unittest
from unittest import mock

from core import fpm_pool as fp
from core.config import IS_WIN
from core.vhost_manager import VhostManager
from tests.fakes import FakeConfig, SUCCESS, make_layout, read


class HelpersTest(unittest.TestCase):
    def test_series_from_php(self):
        self.assertEqual(fp.series_from_php("php82"), "8.2")
        self.assertEqual(fp.series_from_php("php83", "8.3.12"), "8.3")
        self.assertEqual(fp.series_from_php("php8.1"), "8.1")

    def test_render_pool_contains_socket_and_ondemand(self):
        text = fp.render_pool(
            site_key="app.test", socket="/run/php/phpvm-app.test.sock",
            user="www-data", group="www-data", docroot="/www/app")
        self.assertIn("[app.test]", text)
        self.assertIn("listen = /run/php/phpvm-app.test.sock", text)
        self.assertIn("pm = ondemand", text)
        self.assertIn("phpvm managed", text)

    def test_backend_default_off(self):
        cfg = FakeConfig()
        self.assertEqual(fp.backend(cfg), "off")


@unittest.skipIf(IS_WIN, "Windows 不支持系统 PHP-FPM pool 文件后端")
class ApplyClearTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.pool_dir = os.path.join(self.root, "pool.d")
        os.makedirs(self.pool_dir)
        self.sock_dir = os.path.join(self.root, "run")
        os.makedirs(self.sock_dir)
        self.ng = make_layout(self.root, include_vhost=True)
        self.cfg = FakeConfig(settings={
            "fpm_pool_backend": "file",
            "fpm_pool_dir": self.pool_dir,
            "fpm_pool_socket_dir": self.sock_dir,
            "fpm_pool_user": "www-data",
            "fpm_pool_group": "www-data",
            "site_fpm_pools": {},
        })
        self.vm = VhostManager(self.cfg)
        self.vm.nginx = self.ng
        self.conf = os.path.join(self.ng.vhost_dir, "app.test.conf")
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(
                "server {\n"
                "  listen 80;\n"
                "  server_name app.test;\n"
                "  location ~ \\.php$ {\n"
                "    fastcgi_pass 127.0.0.1:9000;\n"
                "  }\n"
                "}\n"
            )
        self.ng.test_output = SUCCESS
        # apply_pool / clear_pool 内部会新建 VhostManager，必须挂上假 nginx，
        # 否则 Linux CI 会打到发行版 /etc/nginx 或缺失的 WNRP nginx。
        self._vm_patch = mock.patch.object(fp, "VhostManager", return_value=self.vm)
        self._vm_patch.start()

    def tearDown(self):
        self._vm_patch.stop()
        self.tmp.cleanup()

    def test_apply_writes_pool_and_switches_fastcgi(self):
        with mock.patch.object(fp.systemd_service, "unit_for", return_value=None):
            res = fp.apply_pool(
                config=self.cfg, site_key="app.test", php_name="php82",
                display="8.2.4", docroot="/www/app",
                vhost_path=self.conf, server_name="app.test",
                reload_fpm=True, reload_nginx=False)
        self.assertTrue(res["ok"], res)
        pool_path = res["pool_file"]
        self.assertTrue(os.path.exists(pool_path))
        self.assertIn("listen = ", read(pool_path))
        text = read(self.conf)
        self.assertIn("fastcgi_pass unix:", text)
        self.assertIn("phpvm-app.test.sock", text)
        self.assertIn("app.test", self.cfg.get_setting("site_fpm_pools"))

    def test_dry_run_writes_nothing(self):
        res = fp.apply_pool(
            config=self.cfg, site_key="app.test", php_name="php82",
            vhost_path=self.conf, server_name="app.test", dry_run=True)
        self.assertTrue(res["ok"] and res["dry_run"])
        self.assertTrue(res.get("writable"))
        self.assertFalse(os.path.exists(res["pool_file"]))
        self.assertIn("127.0.0.1:9000", read(self.conf))

    def test_write_explains_unwritable_pool_dir(self):
        with mock.patch("core.fpm_pool.directory_writable", return_value=False):
            dry = fp.apply_pool(
                config=self.cfg, site_key="app.test", php_name="php82",
                vhost_path=self.conf, server_name="app.test", dry_run=True)
            res = fp.apply_pool(
                config=self.cfg, site_key="app.test", php_name="php82",
                vhost_path=self.conf, server_name="app.test")
        self.assertTrue(dry["ok"] and dry["dry_run"])
        self.assertFalse(dry.get("writable"))
        self.assertTrue(dry.get("notes"))
        self.assertIn(self.pool_dir, dry["notes"][0])
        self.assertFalse(res["ok"], res)
        self.assertIn(self.pool_dir, res["message"])
        self.assertFalse(os.path.exists(os.path.join(self.pool_dir, "phpvm-app.test.conf")))

    def test_off_backend_rejects(self):
        self.cfg.set_setting("fpm_pool_backend", "off")
        res = fp.apply_pool(
            config=self.cfg, site_key="app.test", php_name="php82",
            vhost_path=self.conf, server_name="app.test")
        self.assertFalse(res["ok"])

    def test_clear_removes_pool_file(self):
        with mock.patch.object(fp.systemd_service, "unit_for", return_value=None):
            fp.apply_pool(
                config=self.cfg, site_key="app.test", php_name="php82",
                vhost_path=self.conf, server_name="app.test",
                reload_fpm=False, reload_nginx=False)
            res = fp.clear_pool(
                config=self.cfg, site_key="app.test",
                vhost_path=self.conf, server_name="app.test",
                fallback_port=9000, reload_fpm=False, reload_nginx=False)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["removed"])
        self.assertNotIn("app.test", self.cfg.get_setting("site_fpm_pools"))
        self.assertIn("127.0.0.1:9000", read(self.conf))


class CertRenewTest(unittest.TestCase):
    def test_renew_dry_run_and_path_guard(self):
        from core import cert_manager as cm
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(cm, "ssl_dir", return_value=root), \
                    mock.patch.object(cm, "cert_paths",
                                      return_value=(os.path.join(root, "a.crt"),
                                                    os.path.join(root, "a.key"))):
                res = cm.renew_site_cert("a.test", dry_run=True)
                self.assertTrue(res["ok"] and res["dry_run"])
                # 路径逃逸
                with mock.patch.object(
                        cm, "cert_paths",
                        return_value=("/etc/ssl/evil.crt", "/etc/ssl/evil.key")):
                    bad = cm.renew_site_cert("evil", force=True)
                self.assertFalse(bad["ok"])


if __name__ == "__main__":
    unittest.main()
