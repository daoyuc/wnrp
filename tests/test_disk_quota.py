# -*- coding: utf-8 -*-
"""磁盘配额 P2a：只读探测 / 白名单 / 不写任何东西（ADR 32）。"""
import json
import unittest
from unittest import mock

from core import disk_quota
from tests.fakes import FakeConfig


class DiskQuotaTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch("sys.platform", "linux")
        p.start()
        self.addCleanup(p.stop)

    def _cfg(self, enabled=True):
        return FakeConfig(settings={
            "disk_quota_backend": "project" if enabled else "off",
            "disk_quota_root": "/www",
            "quota_backend": "hard",
            "quota_helper": "/usr/local/bin/phpvm-quota-helper",
        })

    def test_default_backend_off(self):
        self.assertEqual(disk_quota.backend(FakeConfig()), "off")
        self.assertEqual(disk_quota.backend(None), "off")
        self.assertEqual(disk_quota.quota_root(None), "/www")

    def test_probe_requires_backend_enabled(self):
        ok, data = disk_quota.probe(self._cfg(enabled=False), "/www/app.test")
        self.assertFalse(ok)
        self.assertIn("disk_quota_backend", data["error"])

    def test_probe_calls_helper_with_whitelisted_docroot(self):
        cfg = self._cfg()
        payload = json.dumps({"ok": True, "supported": True, "fs_type": "xfs"})
        with mock.patch.object(disk_quota.quota_hard, "helper_available",
                               return_value=(True, "")), \
                mock.patch.object(disk_quota.quota_hard.pu, "run_cmd",
                                  return_value=(0, payload, "")) as run:
            ok, data = disk_quota.probe(cfg, "/www/app.test")
        self.assertTrue(ok)
        self.assertTrue(data["supported"])
        args = run.call_args.args[0]
        self.assertEqual(args[:3], ["sudo", "-n", "/usr/local/bin/phpvm-quota-helper"])
        self.assertEqual(args[3:], ["disk-probe", "/www/app.test", "/www"])

    def test_probe_reports_helper_unavailable(self):
        cfg = self._cfg()
        with mock.patch.object(disk_quota.quota_hard, "helper_available",
                               return_value=(False, "no cgroup v2")):
            ok, data = disk_quota.probe(cfg, "/www/app.test")
        self.assertFalse(ok)
        self.assertIn("no cgroup v2", data["error"])

    def test_status_reads_report(self):
        cfg = self._cfg()
        payload = json.dumps({"ok": True, "report": "Project Used\n10001 2G"})
        with mock.patch.object(disk_quota.quota_hard, "helper_available",
                               return_value=(True, "")), \
                mock.patch.object(disk_quota.quota_hard.pu, "run_cmd",
                                  return_value=(0, payload, "")) as run:
            ok, data = disk_quota.status(cfg, "/www/app.test")
        self.assertTrue(ok)
        self.assertIn("10001", data["report"])
        self.assertEqual(run.call_args.args[0][3], "disk-show")

    def test_report_includes_probe_when_docroot_given(self):
        cfg = self._cfg()
        payload = json.dumps({"ok": True, "supported": False,
                              "reason": "需 prjquota"})
        with mock.patch.object(disk_quota.quota_hard, "helper_available",
                               return_value=(True, "")), \
                mock.patch.object(disk_quota.quota_hard.pu, "run_cmd",
                                  return_value=(0, payload, "")):
            data = disk_quota.report(cfg, "/www/app.test")
        self.assertEqual(data["backend"], "project")
        self.assertTrue(data["available"])
        self.assertFalse(data["probe"]["supported"])

    def test_no_write_commands_in_core(self):
        """核心模块只调用 disk-probe / disk-show，绝不disk-set。"""
        cfg = self._cfg()
        payload = json.dumps({"ok": True})
        with mock.patch.object(disk_quota.quota_hard, "helper_available",
                               return_value=(True, "")), \
                mock.patch.object(disk_quota.quota_hard.pu, "run_cmd",
                                  return_value=(0, payload, "")) as run:
            disk_quota.probe(cfg, "/www/app.test")
            disk_quota.status(cfg, "/www/app.test")
        for call in run.call_args_list:
            self.assertNotIn("disk-set", call.args[0])


class DiskQuotaAvailabilityTest(unittest.TestCase):
    """磁盘 project quota 只看 helper，不要求 cgroup v2（ADR 51）。"""

    HELPER = "/usr/local/bin/phpvm-quota-helper"

    def _cfg(self):
        return FakeConfig(settings={"disk_quota_backend": "project",
                                    "disk_quota_root": "/www",
                                    "quota_helper": self.HELPER})

    def test_available_without_cgroup_v2(self):
        with mock.patch("sys.platform", "linux"), \
                mock.patch.object(disk_quota.quota_hard.os.path, "exists",
                                  side_effect=lambda p: p == self.HELPER), \
                mock.patch.object(disk_quota.quota_hard.os, "access",
                                  return_value=True):
            ok, reason = disk_quota.available(self._cfg())
        self.assertTrue(ok, reason)

    def test_available_requires_helper(self):
        with mock.patch("sys.platform", "linux"), \
                mock.patch.object(disk_quota.quota_hard.os.path, "exists",
                                  return_value=False):
            ok, reason = disk_quota.available(self._cfg())
        self.assertFalse(ok)
        self.assertIn(self.HELPER, reason)

    def test_available_rejects_non_linux(self):
        with mock.patch("sys.platform", "darwin"):
            ok, reason = disk_quota.available(self._cfg())
        self.assertFalse(ok)
        self.assertIn("Linux", reason)


if __name__ == "__main__":
    unittest.main()
