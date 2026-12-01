# -*- coding: utf-8 -*-
"""站点资源软限制：数据模型 + nginx 指令注入 + 就地应用（ADR 25）。"""
import io
import os
import tempfile
import unittest

from core import nginx_conf, site_quotas, site_service, site_templates
from tests.fakes import FakeConfig

FULL = {
    "rate_limit": "1m", "req_limit": "10r/s", "conn_limit": 50,
    "max_body": "20m", "php_memory_limit": "128M",
    "php_max_execution": 30,
}


class QuotaModelTest(unittest.TestCase):
    def test_validate_normalizes(self):
        quota, err = site_quotas.validate_quotas(FULL)
        self.assertEqual(err, "")
        self.assertEqual(quota["conn_limit"], 50)
        self.assertEqual(quota["php_max_execution"], 30)
        self.assertEqual(quota["rate_limit"], "1m")

    def test_unknown_fields_ignored_and_blank_means_unlimited(self):
        quota, err = site_quotas.validate_quotas({
            "rate_limit": "", "conn_limit": "0", "bogus": "x"})
        self.assertEqual(err, "")
        self.assertEqual(quota["conn_limit"], 0)
        self.assertNotIn("bogus", quota)

    def test_invalid_values_rejected(self):
        for field, value in (("rate_limit", "abc"), ("req_limit", "10r/h"),
                             ("conn_limit", "9999999"), ("php_memory_limit", "128MB")):
            with self.subTest(field=field):
                quota, err = site_quotas.validate_quotas({field: value})
                self.assertNotEqual(err, "")
                self.assertEqual(quota, {})

    def test_config_load_persists_across_instances(self):
        """回归：Config._load() 只加载 DEFAULT_SETTINGS 里登记的键，漏登记会静默丢数据。"""
        from core.config import Config, DEFAULT_SETTINGS
        self.assertIn("site_quotas", DEFAULT_SETTINGS)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.json")
            first = Config(path)
            site_quotas.set_quota(first, "app.test", FULL)
            second = Config(path)  # 重新加载（模拟下一条 CLI 命令）
            self.assertEqual(site_quotas.get_quota(second, "app.test")["rate_limit"],
                             "1m")

    def test_store_roundtrip_and_clear(self):
        cfg = FakeConfig()
        self.assertEqual(site_quotas.load_quotas(cfg), {})
        quota, err = site_quotas.set_quota(cfg, "app.test", FULL)
        self.assertEqual(err, "")
        self.assertEqual(site_quotas.get_quota(cfg, "app.test")["rate_limit"], "1m")
        self.assertEqual(site_quotas.load_quotas(cfg)["app.test"]["conn_limit"], 50)
        self.assertTrue(site_quotas.clear_quota(cfg, "app.test"))
        self.assertFalse(site_quotas.clear_quota(cfg, "app.test"))


class DirectiveTest(unittest.TestCase):
    def test_directives_and_zones(self):
        quota, _ = site_quotas.validate_quotas(FULL)
        directives = dict(site_quotas.active_directives(quota, "app.test"))
        self.assertEqual(directives["limit_rate"], "1m")
        self.assertEqual(directives["client_max_body_size"], "20m")
        self.assertIn("burst=20", directives["limit_req"])
        self.assertIn("50", directives["limit_conn"])
        zones = dict(site_quotas.zone_directives(quota, "app.test"))
        self.assertIn("rate=10r/s", zones["limit_req_zone"])
        self.assertIn("limit_conn_zone", zones)

    def test_php_value_directive(self):
        quota, _ = site_quotas.validate_quotas(FULL)
        text = site_quotas.php_value_directive(quota)
        self.assertIn("memory_limit=128M", text)
        self.assertIn("max_execution_time=30", text)
        self.assertEqual(site_quotas.php_value_directive({}), "")

    def test_zone_names_are_distinct_per_site(self):
        self.assertNotEqual(site_quotas.req_zone_name("a"),
                            site_quotas.req_zone_name("b"))

    def test_ensure_directive_line_keeps_same_name_siblings(self):
        text = "http {\n    limit_req_zone a;\n}\n"
        text, action = nginx_conf.ensure_directive_line(
            text, "limit_req_zone", "b", nginx_conf.HTTP)
        self.assertEqual(action, "inserted")
        self.assertIn("limit_req_zone a;", text)
        self.assertIn("limit_req_zone b;", text)
        text, action = nginx_conf.ensure_directive_line(
            text, "limit_req_zone", "b", nginx_conf.HTTP)
        self.assertEqual(action, "unchanged")
        self.assertEqual(text.count("limit_req_zone b;"), 1)


class TemplateTest(unittest.TestCase):
    def test_render_with_quota_and_roundtrip_strip(self):
        quota, _ = site_quotas.validate_quotas(FULL)
        body = site_templates.render_config(
            "laravel", server_name="app.test", docroot="/www/app/public",
            port=9000, quota=quota, site_key="app.test")
        self.assertIn("limit_rate 1m;", body)
        self.assertIn("PHP_VALUE", body)
        self.assertNotIn("limit_req_zone", body)  # zone 只写进 http 块
        stripped = site_templates.strip_quota(body)
        self.assertNotIn("limit_rate 1m;", stripped)
        self.assertNotIn("PHP_VALUE", stripped)
        self.assertIn("fastcgi_pass 127.0.0.1:9000;", stripped)

    def test_inject_quota_is_idempotent(self):
        quota, _ = site_quotas.validate_quotas(FULL)
        body = site_templates.render_config(
            "php", server_name="a.test", docroot="/www/a", port=9000)
        once = site_templates.inject_quota(body, quota, "a.test")
        twice = site_templates.inject_quota(once, quota, "a.test")
        self.assertEqual(once, twice)
        self.assertEqual(once.count("limit_rate 1m;"), 1)


class ApplyQuotaTest(unittest.TestCase):
    def test_apply_and_clear_vhost_in_place(self):
        with tempfile.TemporaryDirectory() as td:
            vhost = os.path.join(td, "app.test.conf")
            main = os.path.join(td, "nginx.conf")
            with io.open(vhost, "w", encoding="utf-8") as f:
                f.write("server {\n    listen 80;\n    root /www/app;\n"
                        "    fastcgi_pass 127.0.0.1:9000;\n}\n")
            with io.open(main, "w", encoding="utf-8") as f:
                f.write("http {\n    include vhost/*.conf;\n}\n")
            cfg = FakeConfig()
            # 用一个假 VhostManager，避免依赖本机 nginx 安装
            from unittest import mock
            fake_vm = mock.Mock()
            fake_vm.main_conf = main
            fake_vm.nginx.exe = os.path.join(td, "no-nginx")
            with mock.patch.object(site_service, "VhostManager",
                                   return_value=fake_vm):
                quota, _ = site_quotas.validate_quotas(FULL)
                res = site_service.apply_quota(
                    vhost, quota, "app.test", config=cfg, reload=False)
                self.assertTrue(res["ok"], res.get("message"))
                with io.open(vhost, encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("limit_rate 1m;", text)
                self.assertIn("fastcgi_pass 127.0.0.1:9000;", text)
                with io.open(main, encoding="utf-8") as f:
                    mtext = f.read()
                self.assertIn("limit_req_zone", mtext)
                res2 = site_service.apply_quota(
                    vhost, {}, "app.test", config=cfg, reload=False)
                self.assertTrue(res2["ok"])
                with io.open(vhost, encoding="utf-8") as f:
                    self.assertNotIn("limit_rate", f.read())


if __name__ == "__main__":
    unittest.main()
