# -*- coding: utf-8 -*-
"""Linux 发行版 nginx 站点布局：探测 / symlink 启停 / 不改发行版主配置（ADR 43）。"""
import os
import tempfile
import unittest
from unittest import mock

from core import nginx_layout as nl
from core.config import IS_WIN
from core.nginx_manager import NginxManager
from core.vhost_manager import VhostManager
from tests.fakes import FakeConfig, SUCCESS, read


class DetectTest(unittest.TestCase):
    def test_non_system_mode_stays_vhost(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "sites-available"))
            os.makedirs(os.path.join(root, "sites-enabled"))
            layout = nl.detect(root, root, setting="auto", mode="brew")
            self.assertEqual(layout.kind, "vhost")
            self.assertTrue(layout.available_dir.endswith("vhost"))

    def test_auto_prefers_sites_enabled(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "sites-available"))
            os.makedirs(os.path.join(root, "sites-enabled"))
            layout = nl.detect(root, root, setting="auto", mode="system")
            self.assertEqual(layout.kind, "sites-enabled")
            self.assertTrue(layout.manages_symlink)

    def test_auto_falls_back_to_confd(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "conf.d"))
            layout = nl.detect(root, root, setting="auto", mode="system")
            self.assertEqual(layout.kind, "conf.d")
            self.assertFalse(layout.manages_symlink)

    def test_forced_vhost_on_system(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "sites-available"))
            os.makedirs(os.path.join(root, "sites-enabled"))
            layout = nl.detect(root, root, setting="vhost", mode="system")
            self.assertEqual(layout.kind, "vhost")


class SymlinkEnableTest(unittest.TestCase):
    def test_ensure_and_remove_relative_symlink(self):
        with tempfile.TemporaryDirectory() as root:
            sa = os.path.join(root, "sites-available")
            se = os.path.join(root, "sites-enabled")
            os.makedirs(sa)
            os.makedirs(se)
            conf = os.path.join(sa, "app.test.conf")
            with open(conf, "w", encoding="utf-8") as f:
                f.write("server {}\n")
            layout = nl._sites_layout(root)
            res = nl.ensure_enabled_link(layout, conf)
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["changed"])
            link = res["path"]
            self.assertTrue(os.path.islink(link))
            self.assertEqual(os.readlink(link),
                             os.path.join("..", "sites-available", "app.test.conf"))
            self.assertTrue(nl.is_site_enabled(layout, conf))
            rem = nl.remove_enabled_link(layout, conf)
            self.assertTrue(rem["ok"] and rem["changed"])
            self.assertFalse(nl.is_site_enabled(layout, conf))


@unittest.skipIf(IS_WIN, "Windows 的 site_base 固定走 prefix/conf，发行版 include 探测只在 posix system 布局上成立")
class DistroIncludeTest(unittest.TestCase):
    def test_sites_enabled_include_counts_as_covered(self):
        with tempfile.TemporaryDirectory() as root:
            sa = os.path.join(root, "sites-available")
            se = os.path.join(root, "sites-enabled")
            os.makedirs(sa)
            os.makedirs(se)
            main = os.path.join(root, "nginx.conf")
            with open(main, "w", encoding="utf-8") as f:
                f.write("http {\n    include sites-enabled/*;\n}\n")
            cfg = FakeConfig(settings={"nginx_site_layout": "sites-enabled"})
            vm = VhostManager(cfg)
            ng = NginxManager(cfg)
            ng.prefix = root
            ng.mode = "system"
            ng.exe = os.path.join(root, "nginx")
            open(ng.exe, "w").close()
            vm.nginx = ng
            status = vm.include_status()
            self.assertTrue(status["covered"], status)
            ens = vm.ensure_include()
            self.assertFalse(ens["changed"])
            self.assertTrue(ens["ok"])

    def test_distro_layout_does_not_rewrite_main_conf(self):
        with tempfile.TemporaryDirectory() as root:
            sa = os.path.join(root, "sites-available")
            se = os.path.join(root, "sites-enabled")
            os.makedirs(sa)
            os.makedirs(se)
            main = os.path.join(root, "nginx.conf")
            with open(main, "w", encoding="utf-8") as f:
                f.write("http {\n    include mime.types;\n}\n")
            before = read(main)
            cfg = FakeConfig(settings={"nginx_site_layout": "sites-enabled"})
            vm = VhostManager(cfg)
            ng = NginxManager(cfg)
            ng.prefix = root
            ng.mode = "system"
            ng.exe = os.path.join(root, "nginx")
            open(ng.exe, "w").close()
            vm.nginx = ng
            ens = vm.ensure_include()
            self.assertFalse(ens["ok"])
            self.assertFalse(ens["changed"])
            self.assertEqual(read(main), before)


class WriteVhostSymlinkTest(unittest.TestCase):
    def test_write_vhost_creates_enabled_link(self):
        with tempfile.TemporaryDirectory() as root:
            sa = os.path.join(root, "sites-available")
            se = os.path.join(root, "sites-enabled")
            os.makedirs(sa)
            os.makedirs(se)
            main = os.path.join(root, "nginx.conf")
            with open(main, "w", encoding="utf-8") as f:
                f.write("http {\n    include sites-enabled/*;\n}\n")
            cfg = FakeConfig(settings={"nginx_site_layout": "sites-enabled"})
            vm = VhostManager(cfg)
            ng = NginxManager(cfg)
            ng.prefix = root
            ng.mode = "system"
            ng.exe = os.path.join(root, "nginx")
            open(ng.exe, "w").close()
            ng.test_config = mock.Mock(return_value=SUCCESS)
            vm.nginx = ng
            res = vm.write_vhost("app.test.conf", "server { listen 80; }\n")
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["link_changed"])
            self.assertTrue(os.path.islink(res["enabled_link"]))
            disabled = vm.set_site_enabled(res["path"], False)
            self.assertTrue(disabled["ok"], disabled)
            self.assertFalse(nl.is_site_enabled(ng.layout, res["path"]))


class SystemFpmAndTemplateTest(unittest.TestCase):
    def test_render_uses_unix_socket(self):
        from core import site_templates
        text = site_templates.render_config(
            "php", server_name="app.test", docroot="/www/app",
            port=9000, socket="/run/php/php8.2-fpm.sock")
        self.assertIn("fastcgi_pass unix:/run/php/php8.2-fpm.sock;", text)
        self.assertNotIn("127.0.0.1:9000", text)

    def test_version_unit_candidates(self):
        from core import systemd_service as ss
        self.assertEqual(
            ss.version_unit_candidates("php82")[0], "php8.2-fpm.service")
        self.assertIn("php8.3-fpm.service", ss.version_unit_candidates("php83"))
        self.assertEqual(ss.version_unit_candidates("redis"), [])

    def test_fpm_name_and_socket_helpers(self):
        from core import php_manager as pm
        self.assertEqual(pm._fpm_series_from_path("/usr/sbin/php-fpm8.2"), "8.2")
        self.assertEqual(pm._fpm_series_from_path("/usr/sbin/php8.3-fpm"), "8.3")
        self.assertEqual(pm._fpm_short_name("8.2"), "php82")
        socks = pm._fpm_socket_candidates("8.2")
        self.assertIn("/run/php/php8.2-fpm.sock", socks)


if __name__ == "__main__":
    unittest.main()
