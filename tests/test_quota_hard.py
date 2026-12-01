# -*- coding: utf-8 -*-
"""cgroup 硬限制后端：默认关闭 / 不提权 / unit 必须显式配置（ADR 31）。"""
import json
import unittest
from unittest import mock

from core import quota_hard
from tests.fakes import FakeConfig


class BackendTest(unittest.TestCase):
    def test_default_is_soft(self):
        self.assertEqual(quota_hard.backend(FakeConfig()), "soft")
        self.assertEqual(quota_hard.backend(None), "soft")

    def test_hard_requires_explicit_setting(self):
        cfg = FakeConfig(settings={"quota_backend": "hard"})
        self.assertEqual(quota_hard.backend(cfg), "hard")

    def test_helper_path_override(self):
        self.assertEqual(quota_hard.helper_path(None), quota_hard.DEFAULT_HELPER)
        cfg = FakeConfig(settings={"quota_helper": "/opt/bin/helper"})
        self.assertEqual(quota_hard.helper_path(cfg), "/opt/bin/helper")

    def test_unit_for_requires_explicit_mapping(self):
        cfg = FakeConfig(settings={"quota_units": {"app.test": "app-php.service"}})
        self.assertEqual(quota_hard.unit_for(cfg, "app.test"), "app-php.service")
        self.assertEqual(quota_hard.unit_for(cfg, "other.test"), "")

    def test_available_requires_linux_cgroup_v2_and_helper(self):
        with mock.patch.object(quota_hard, "_IS_LINUX", False):
            ok, reason = quota_hard.available(FakeConfig())
            self.assertFalse(ok)
            self.assertIn("Linux", reason)
        with mock.patch.object(quota_hard, "_IS_LINUX", True), \
                mock.patch.object(quota_hard.os, "access", return_value=True), \
                mock.patch("os.path.exists",
                           side_effect=lambda p: p != "/sys/fs/cgroup/cgroup.controllers"):
            ok, _reason = quota_hard.available(FakeConfig())
            self.assertFalse(ok)


class ApplyTest(unittest.TestCase):
    def _cfg(self):
        return FakeConfig(settings={
            "quota_backend": "hard",
            "quota_helper": "/usr/local/bin/phpvm-quota-helper",
            "quota_units": {"app.test": "app-php.service"},
        })

    def _available(self):
        return (mock.patch.object(quota_hard, "_IS_LINUX", True),
                mock.patch("os.path.exists", return_value=True),
                mock.patch.object(quota_hard.os, "access", return_value=True))

    def test_apply_uses_sudo_n_with_whitelisted_args(self):
        cfg = self._cfg()
        a, b, c = self._available()
        with a, b, c, mock.patch.object(quota_hard.pu, "run_cmd",
                                        return_value=(0, '{"ok": true}', "")) as run:
            ok, data = quota_hard.apply(cfg, "app.test",
                                        {"cpu_quota": "50%", "memory_max": "512M"})
        self.assertTrue(ok)
        self.assertTrue(data["ok"])
        args = run.call_args.args[0]
        self.assertEqual(args[:3], ["sudo", "-n", "/usr/local/bin/phpvm-quota-helper"])
        self.assertEqual(args[3:], ["set", "app-php.service",
                                    "--cpu", "50%", "--mem", "512M"])

    def test_apply_refuses_without_unit(self):
        cfg = self._cfg()
        a, b, c = self._available()
        with a, b, c, mock.patch.object(quota_hard.pu, "run_cmd") as run:
            ok, data = quota_hard.apply(cfg, "missing.test", {"cpu_quota": "50%"})
        self.assertFalse(ok)
        self.assertIn("quota_units", data["error"])
        run.assert_not_called()

    def test_apply_skips_when_no_hard_fields(self):
        cfg = self._cfg()
        ok, data = quota_hard.apply(cfg, "app.test", {"rate_limit": "1m"})
        self.assertTrue(ok)
        self.assertTrue(data.get("skipped"))

    def test_failure_surfaces_helper_error(self):
        cfg = self._cfg()
        a, b, c = self._available()
        payload = json.dumps({"ok": False, "error": "Access denied"})
        with a, b, c, mock.patch.object(quota_hard.pu, "run_cmd",
                                        return_value=(1, payload, "")):
            ok, data = quota_hard.apply(cfg, "app.test", {"cpu_quota": "50%"})
        self.assertFalse(ok)
        self.assertIn("Access denied", data["error"])

    def test_never_uses_password_flags(self):
        cfg = self._cfg()
        a, b, c = self._available()
        with a, b, c, mock.patch.object(quota_hard.pu, "run_cmd",
                                        return_value=(0, '{"ok": true}', "")) as run:
            quota_hard.apply(cfg, "app.test", {"cpu_quota": "50%"})
        args = " ".join(run.call_args.args[0])
        for forbidden in ("-S", "--stdin", "sudo -n -", "password"):
            self.assertNotIn(forbidden, args)

    def test_clear_and_status_use_fixed_commands(self):
        cfg = self._cfg()
        a, b, c = self._available()
        with a, b, c, mock.patch.object(quota_hard.pu, "run_cmd",
                                        return_value=(0, '{"ok": true, "cpu_quota": "50%"}', "")) as run:
            ok, _data = quota_hard.clear(cfg, "app.test")
            self.assertTrue(ok)
            self.assertEqual(run.call_args.args[0][3:], ["clear", "app-php.service"])
            state = quota_hard.status(cfg, "app.test")
            self.assertEqual(state["cpu_quota"], "50%")
            self.assertEqual(run.call_args.args[0][3:], ["show", "app-php.service"])

    def test_report(self):
        cfg = self._cfg()
        a, b, c = self._available()
        with a, b, c:
            data = quota_hard.report(cfg)
        self.assertEqual(data["backend"], "hard")
        self.assertTrue(data["available"])
        self.assertEqual(data["units"], {"app.test": "app-php.service"})


if __name__ == "__main__":
    unittest.main()
