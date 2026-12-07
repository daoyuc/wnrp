# -*- coding: utf-8 -*-
"""systemd 服务后端：探测 / 单元解析 / 生命周期 / 不提权（ADR 30）。"""
import unittest
from unittest import mock

from core import systemd_service as ss
from tests.fakes import FakeConfig


def _run_factory(table):
    """按 argv 首两个元素匹配返回 (code, out, err)。"""
    def run(args, timeout=15):
        for prefix, value in table.items():
            if tuple(args[:len(prefix)]) == prefix:
                return value
        return 1, "", "unmocked: " + " ".join(args)
    return run


class BackendTest(unittest.TestCase):
    def setUp(self):
        ss.invalidate_cache()

    def tearDown(self):
        ss.invalidate_cache()

    def test_not_available_without_systemctl(self):
        with mock.patch.object(ss.shutil, "which", return_value=None):
            self.assertFalse(ss.available())

    def test_available_when_systemd_running(self):
        run = _run_factory({
            ("systemctl", "is-system-running"): (0, "running\n", ""),
        })
        with mock.patch.object(ss, "_IS_LINUX", True), \
                mock.patch.object(ss.shutil, "which", return_value="/usr/bin/systemctl"), \
                mock.patch.object(ss.pu, "run_cmd", side_effect=run):
            self.assertTrue(ss.available())

    def test_degraded_counts_as_available(self):
        run = _run_factory({
            ("systemctl", "is-system-running"): (0, "degraded\n", ""),
        })
        with mock.patch.object(ss, "_IS_LINUX", True), \
                mock.patch.object(ss.shutil, "which", return_value="/usr/bin/systemctl"), \
                mock.patch.object(ss.pu, "run_cmd", side_effect=run):
            self.assertTrue(ss.available())

    def test_backend_native_on_windows_even_if_setting_says_systemd(self):
        cfg = FakeConfig(settings={"service_backend": "systemd"})
        with mock.patch.object(ss, "_IS_LINUX", False), \
                mock.patch.object(ss, "available", return_value=False):
            self.assertEqual(ss.backend(cfg), "native")

    def test_backend_systemd_requires_available(self):
        cfg = FakeConfig(settings={"service_backend": "systemd"})
        with mock.patch.object(ss, "available", return_value=False):
            self.assertEqual(ss.backend(cfg), "native")
        with mock.patch.object(ss, "available", return_value=True):
            self.assertEqual(ss.backend(cfg), "systemd")

    def test_backend_native_explicit_overrides_auto(self):
        cfg = FakeConfig(settings={"service_backend": "native"})
        with mock.patch.object(ss, "available", return_value=True):
            self.assertEqual(ss.backend(cfg), "native")


class UnitResolutionTest(unittest.TestCase):
    def setUp(self):
        ss.invalidate_cache()

    def tearDown(self):
        ss.invalidate_cache()

    def test_config_override_wins(self):
        cfg = FakeConfig(settings={
            "service_backend": "systemd",
            "service_units": {"mysql": "mariadb.service", "php82": "php8.2-fpm.service"},
        })
        run = _run_factory({
            ("systemctl", "show"): (0, "loaded", ""),
        })
        with mock.patch.object(ss, "available", return_value=True), \
                mock.patch.object(ss.pu, "run_cmd", side_effect=run):
            self.assertEqual(ss.unit_name("mysql", cfg), "mariadb.service")
            self.assertEqual(ss.unit_name("php", cfg, "php82"), "php8.2-fpm.service")

    def test_derives_php_fpm_unit_from_version_name(self):
        cfg = FakeConfig(settings={"service_backend": "systemd"})
        def run(args, timeout=15):
            if args[0] == "systemctl" and args[1] == "show":
                if args[2] == "php8.2-fpm.service":
                    return 0, "loaded", ""
                return 0, "not-found", ""
            return 1, "", ""
        with mock.patch.object(ss, "available", return_value=True), \
                mock.patch.object(ss.pu, "run_cmd", side_effect=run):
            self.assertEqual(ss.unit_name("php", cfg, "php82"), "php8.2-fpm.service")

    def test_default_name_when_unit_exists(self):
        cfg = FakeConfig(settings={"service_backend": "systemd"})
        def run(args, timeout=15):
            if args[0] == "systemctl" and args[1] == "show":
                if args[2] == "nginx.service":
                    return 0, "loaded", ""
                return 1, "", "not-found"
            return 1, "", ""
        with mock.patch.object(ss, "available", return_value=True), \
                mock.patch.object(ss.pu, "run_cmd", side_effect=run):
            self.assertEqual(ss.unit_name("nginx", cfg), "nginx.service")

    def test_no_unit_returns_empty_and_unit_for_none(self):
        cfg = FakeConfig(settings={"service_backend": "systemd"})
        with mock.patch.object(ss, "available", return_value=True), \
                mock.patch.object(ss.pu, "run_cmd", return_value=(1, "", "not found")):
            self.assertEqual(ss.unit_name("nginx", cfg), "")
            self.assertIsNone(ss.unit_for("nginx", cfg))

    def test_cache_invalidation(self):
        cfg = FakeConfig(settings={"service_backend": "systemd"})
        with mock.patch.object(ss, "available", return_value=True), \
                mock.patch.object(ss.pu, "run_cmd", return_value=(0, "loaded", "")) as m:
            self.assertEqual(ss.unit_name("nginx", cfg), "nginx.service")
            self.assertEqual(ss.unit_name("nginx", cfg), "nginx.service")
            self.assertEqual(m.call_count, 1)
            ss.invalidate_cache()
            ss.unit_name("nginx", cfg)
            self.assertEqual(m.call_count, 2)


class SystemdUnitTest(unittest.TestCase):
    def test_status_active_with_main_pid(self):
        def run(args, timeout=15):
            if args[1] == "is-active":
                return 0, "active\n", ""
            if args[1] == "show":
                return 0, "1234\n", ""
            return 1, "", ""
        with mock.patch.object(ss.pu, "run_cmd", side_effect=run):
            unit = ss.SystemdUnit("nginx.service")
            active, pids = unit.status()
        self.assertTrue(active)
        self.assertEqual(pids, [1234])

    def test_status_inactive_has_no_pids(self):
        with mock.patch.object(ss.pu, "run_cmd", return_value=(3, "inactive\n", "")):
            unit = ss.SystemdUnit("nginx.service")
            self.assertEqual(unit.status(), (False, []))

    def test_start_stops_and_reload_use_systemctl_without_sudo(self):
        calls = []
        def run(args, timeout=15):
            calls.append(args)
            return 0, "job done", ""
        with mock.patch.object(ss.pu, "run_cmd", side_effect=run):
            unit = ss.SystemdUnit("nginx.service")
            unit.start(); unit.stop(); unit.reload(); unit.restart()
        self.assertEqual(len(calls), 4)
        for args in calls:
            self.assertEqual(args[0], "systemctl")
            self.assertNotIn("sudo", args)
            self.assertEqual(args[-1], "nginx.service")

    def test_failed_action_raises_with_authorization_hint(self):
        with mock.patch.object(ss.pu, "run_cmd",
                               return_value=(4, "", "Access denied")):
            unit = ss.SystemdUnit("nginx.service")
            with self.assertRaises(RuntimeError) as ctx:
                unit.start()
        self.assertIn("Access denied", str(ctx.exception))
        self.assertIn("root", str(ctx.exception))

    def test_describe(self):
        with mock.patch.object(ss.SystemdUnit, "status",
                               return_value=(True, [42])):
            self.assertEqual(ss.SystemdUnit("redis.service").describe(),
                             {"unit": "redis.service", "active": True, "pids": [42]})


if __name__ == "__main__":
    unittest.main()
