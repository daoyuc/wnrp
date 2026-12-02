# -*- coding: utf-8 -*-
"""site quota CLI：参数解析 / dry-run / 配额持久化与回滚口径。"""
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

import cli
from cli_app import common as cli_common
from core import disk_quota, quota_hard, site_quotas, site_service
from tests.fakes import FakeConfig


class QuotaCliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.vhost = os.path.join(self.root, "app.test.conf")
        with io.open(self.vhost, "w", encoding="utf-8") as f:
            f.write("server {\n    listen 80;\n    root /www/app;\n"
                    "    fastcgi_pass 127.0.0.1:9000;\n}\n")
        self.cfg = FakeConfig()
        self.patcher = mock.patch.object(cli_common, "Config", return_value=self.cfg)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        entry = mock.Mock()
        entry.file = self.vhost
        entry.server_name = "app.test"
        self.vm = mock.Mock()
        self.vm.scan.return_value = [entry]
        self.vm.main_conf = os.path.join(self.root, "nginx.conf")
        self.vm.nginx.exe = os.path.join(self.root, "no-nginx")
        vm_patch = mock.patch.object(cli_common, "VhostManager", return_value=self.vm)
        vm_patch.start()
        self.addCleanup(vm_patch.stop)
        apply_patch = mock.patch.object(
            site_service, "apply_quota", return_value={"ok": True, "backup": "x.bak"})
        self.apply = apply_patch.start()
        self.addCleanup(apply_patch.stop)

    def run_cli(self, argv):
        ns = cli.build_parser().parse_args(argv)
        result = cli.Result()
        ns.func(ns, result)
        return result

    def test_parser_command_ids(self):
        mapping = {
            ("site", "quota-set", "app.test"): "site.quota-set",
            ("site", "quota-get", "app.test"): "site.quota-get",
            ("site", "quota-clear", "app.test"): "site.quota-clear",
            ("site", "quota-list"): "site.quota-list",
        }
        for argv, expected in mapping.items():
            with self.subTest(argv=argv):
                self.assertEqual(cli.build_parser().parse_args(argv).command,
                                 expected)

    def test_set_persists_quota_after_vhost_write(self):
        res = self.run_cli(["site", "quota-set", "app.test",
                            "--rate-limit", "1m", "--req-limit", "10r/s"])
        self.assertTrue(res.ok)
        self.assertEqual(self.cfg.get_setting("site_quotas")["app.test"]["rate_limit"],
                         "1m")
        self.assertEqual(self.apply.call_args.args[2], "app.test")
        self.assertEqual(self.apply.call_args.args[1]["req_limit"], "10r/s")

    def test_dry_run_does_not_persist_or_write(self):
        res = self.run_cli(["site", "quota-set", "app.test",
                            "--rate-limit", "1m", "--dry-run"])
        self.assertTrue(res.ok)
        self.assertTrue(res.data["dry_run"])
        self.assertEqual(self.cfg.get_setting("site_quotas", {}), {})
        self.apply.assert_not_called()

    def test_set_does_not_persist_if_vhost_fails(self):
        self.apply.return_value = {"ok": False, "message": "nginx -t 失败"}
        res = self.run_cli(["site", "quota-set", "app.test", "--rate-limit", "1m"])
        self.assertFalse(res.ok)
        self.assertEqual(self.cfg.get_setting("site_quotas", {}), {})

    def test_invalid_value_rejected_before_write(self):
        res = self.run_cli(["site", "quota-set", "app.test",
                            "--req-limit", "10r/hour"])
        self.assertFalse(res.ok)
        self.apply.assert_not_called()

    def test_get_and_clear(self):
        self.run_cli(["site", "quota-set", "app.test", "--rate-limit", "2m"])
        got = self.run_cli(["site", "quota-get", "app.test"])
        self.assertEqual(got.data["quota"]["rate_limit"], "2m")
        cleared = self.run_cli(["site", "quota-clear", "app.test"])
        self.assertTrue(cleared.ok)
        self.assertEqual(self.cfg.get_setting("site_quotas", {}), {})
        self.assertEqual(self.apply.call_args.args[1], {})

    def test_list(self):
        self.run_cli(["site", "quota-set", "app.test", "--rate-limit", "3m"])
        listed = self.run_cli(["site", "quota-list"])
        self.assertEqual(listed.data["count"], 1)
        self.assertEqual(listed.data["quotas"][0]["site_key"], "app.test")

    def test_hard_fields_persist_and_are_offered_when_hard_mode(self):
        with mock.patch.object(quota_hard, "backend", return_value="hard"), \
                mock.patch.object(quota_hard, "apply",
                                  return_value=(True, {"ok": True, "unit": "app.service"})) as apply:
            res = self.run_cli(["site", "quota-set", "app.test",
                                "--cpu-quota", "50%", "--memory-max", "512M"])
        self.assertTrue(res.ok)
        saved = self.cfg.get_setting("site_quotas")["app.test"]
        self.assertEqual(saved["cpu_quota"], "50%")
        self.assertEqual(saved["memory_max"], "512M")
        apply.assert_called_once()
        self.assertEqual(apply.call_args.args[2]["cpu_quota"], "50%")
        self.assertIn("hard_result", res.data)

    def test_hard_failure_is_reported_without_rolling_back_soft(self):
        with mock.patch.object(quota_hard, "backend", return_value="hard"), \
                mock.patch.object(quota_hard, "apply",
                                  return_value=(False, {"ok": False, "error": "Access denied"})):
            res = self.run_cli(["site", "quota-set", "app.test", "--cpu-quota", "50%"])
        self.assertTrue(res.ok)
        self.assertEqual(self.cfg.get_setting("site_quotas")["app.test"]["cpu_quota"],
                         "50%")
        self.assertFalse(res.data["hard_result"]["ok"])
        self.assertTrue(any("Access denied" in n for n in res.notes))

    def test_soft_mode_does_not_call_hard_backend(self):
        with mock.patch.object(quota_hard, "apply") as apply:
            res = self.run_cli(["site", "quota-set", "app.test",
                                "--rate-limit", "1m", "--cpu-quota", "50%"])
        self.assertTrue(res.ok)
        apply.assert_not_called()
        self.assertEqual(self.cfg.get_setting("site_quotas")["app.test"]["cpu_quota"],
                         "50%")

    def test_hard_status_command(self):
        with mock.patch.object(quota_hard, "report",
                               return_value={"backend": "hard", "available": False,
                                             "reason": "no cgroup v2", "helper": "/x",
                                             "units": {"app.test": "app.service"}}):
            res = self.run_cli(["site", "quota-hard-status"])
        self.assertTrue(res.ok)
        self.assertIn("no cgroup v2", "\n".join(res.lines))

    def test_disk_probe_command(self):
        report = {"backend": "project", "quota_root": "/www", "available": True,
                  "reason": "", "probe": {"fs_type": "xfs", "mount_point": "/www",
                                          "prjquota_enabled": True, "supported": True,
                                          "reason": ""}}
        with mock.patch.object(disk_quota, "report", return_value=report):
            res = self.run_cli(["site", "quota-disk-probe", "--docroot", "/www/app.test"])
        self.assertTrue(res.ok)
        self.assertIn("xfs", "\n".join(res.lines))
        self.assertIn("yes", "\n".join(res.lines))

    def test_disk_status_command(self):
        with mock.patch.object(disk_quota, "status",
                               return_value=(True, {"ok": True, "report": "10001 2G"})):
            res = self.run_cli(["site", "quota-disk-status", "--docroot", "/www/app.test"])
        self.assertTrue(res.ok)
        self.assertIn("10001", "\n".join(res.lines))

    def test_disk_probe_requires_docroot(self):
        res = self.run_cli(["site", "quota-disk-probe"])
        self.assertFalse(res.ok)

    def test_create_passes_quota_into_plan(self):
        """site create/render 的 --rate-limit 等参数应进入 SitePlan。"""
        with mock.patch.object(site_service, "create_site") as create:
            create.return_value = mock.Mock(
                fatal=False, path=self.vhost, steps=[], rollback=mock.Mock())
            root = os.path.join(self.root, "www")
            os.makedirs(root, exist_ok=True)
            res = self.run_cli(["site", "create", "--domain", "app.test",
                                "--root", root, "--template", "php", "--no-php",
                                "--rate-limit", "4m"])
            self.assertTrue(res.ok, res.data.get("error"))
            plan = create.call_args.args[0]
            self.assertEqual(plan.quotas["rate_limit"], "4m")
            self.assertEqual(plan.site_key, "app.test")


if __name__ == "__main__":
    unittest.main()
