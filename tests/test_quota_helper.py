# -*- coding: utf-8 -*-
"""极窄 helper：参数白名单 / 只调 systemctl set-property（ADR 31）。"""
import importlib.util
import json
import os
import unittest
from unittest import mock

HELPER_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "tools", "phpvm_quota_helper.py")

_spec = importlib.util.spec_from_file_location("phpvm_quota_helper", HELPER_PATH)
helper = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(helper)


class ValidateTest(unittest.TestCase):
    def test_unit_whitelist(self):
        self.assertEqual(helper._validate_unit("app-php82.service"),
                         "app-php82.service")
        self.assertEqual(helper._validate_unit("app.scope"), "app.scope")
        import io
        for bad in ("../etc/passwd", "app;rm -rf /", "nginx", "/etc/x.service",
                    "app.service\nshutdown"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit), \
                    mock.patch("sys.stdout", io.StringIO()):
                helper._validate_unit(bad)

    def test_cpu_range(self):
        self.assertEqual(helper._validate_cpu("50%"), "50%")
        self.assertEqual(helper._validate_cpu("150.5%"), "150.5%")
        import io
        for bad in ("0%", "1001%", "50", "-1%", "abc%"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit), \
                    mock.patch("sys.stdout", io.StringIO()):
                helper._validate_cpu(bad)

    def test_memory_format(self):
        self.assertEqual(helper._validate_mem("512M"), "512M")
        self.assertEqual(helper._validate_mem("2G"), "2G")
        import io
        for bad in ("512", "1P", "0M", "-1G"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit), \
                    mock.patch("sys.stdout", io.StringIO()):
                helper._validate_mem(bad)

    def test_flag_rejects_duplicate_and_missing_value(self):
        import io
        with self.assertRaises(SystemExit), mock.patch("sys.stdout", io.StringIO()):
            helper._flag("cpu", ["--cpu", "50%", "--cpu", "60%"])
        with self.assertRaises(SystemExit), mock.patch("sys.stdout", io.StringIO()):
            helper._flag("cpu", ["--cpu"])


class CommandTest(unittest.TestCase):
    def _run(self, argv, code=0, text=""):
        """捕获 stdout / SystemExit，返回 (退出码, JSON, 被调的 systemctl 参数)。"""
        import io
        buf = io.StringIO()
        calls = []
        def fake_run(args, **kw):
            calls.append(args)
            return mock.Mock(returncode=code, stdout=text, stderr="")
        with mock.patch.object(helper.subprocess, "run", side_effect=fake_run), \
                mock.patch("sys.stdout", buf), self.assertRaises(SystemExit) as ctx:
            helper.main(argv)
        return ctx.exception.code, json.loads(buf.getvalue()), calls

    def test_set_builds_only_set_property(self):
        code, data, calls = self._run(["set", "app.service", "--cpu", "50%",
                                       "--mem", "512M"])
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertEqual(data["props"], ["CPUQuota=50%", "MemoryMax=512M"])
        self.assertEqual(calls[0], ["systemctl", "set-property", "app.service",
                                    "CPUQuota=50%", "MemoryMax=512M"])

    def test_clear_uses_reset_property(self):
        code, data, calls = self._run(["clear", "app.scope"])
        self.assertEqual(code, 0)
        self.assertEqual(calls[0], ["systemctl", "reset-property", "app.scope",
                                    "CPUQuota", "MemoryMax"])

    def test_show_parses_properties(self):
        code, data, _calls = self._run(["show", "app.service"], code=0,
                                       text="50%\n512M\n")
        self.assertEqual(code, 0)
        self.assertEqual(data["cpu_quota"], "50%")
        self.assertEqual(data["memory_max"], "512M")

    def test_failed_systemctl_reports_error(self):
        code, data, _calls = self._run(["set", "app.service", "--cpu", "50%"],
                                       code=4, text="Access denied")
        self.assertEqual(code, 1)
        self.assertFalse(data["ok"])
        self.assertIn("Access denied", data["output"])

    def test_invalid_action_refused(self):
        code, data, calls = self._run(["bash", "-c", "id"])
        self.assertEqual(code, 2)
        self.assertFalse(data["ok"])
        self.assertEqual(calls, [])


class DiskReadOnlyTest(unittest.TestCase):
    def _run(self, argv, outputs=None):
        """按命令首元素返回 (code, text)，捕获 stdout / SystemExit。"""
        import io
        outputs = outputs or {}
        buf = io.StringIO()
        calls = []
        def fake_run(args, **kw):
            calls.append(args)
            return mock.Mock(returncode=outputs.get(args[0], (0, ""))[0],
                             stdout=outputs.get(args[0], (0, ""))[1], stderr="")
        with mock.patch.object(helper.subprocess, "run", side_effect=fake_run), \
                mock.patch("sys.stdout", buf), self.assertRaises(SystemExit) as ctx:
            helper.main(argv)
        return ctx.exception.code, json.loads(buf.getvalue()), calls

    def test_docroot_must_be_inside_allowed_root(self):
        import io
        with self.assertRaises(SystemExit), mock.patch("sys.stdout", io.StringIO()):
            helper._validate_docroot("/etc/passwd", "/www")

    def test_disk_probe_is_read_only_and_detects_xfs(self):
        code, data, calls = self._run(
            ["disk-probe", "/www/app.test", "/www"],
            {"findmnt": (0, "xfs /www prjquota,relatime")})
        self.assertEqual(code, 0)
        self.assertEqual(data["fs_type"], "xfs")
        self.assertTrue(data["prjquota_enabled"])
        self.assertTrue(data["supported"])
        self.assertTrue(all("set-property" not in " ".join(c) for c in calls))
        self.assertTrue(all("chattr" not in " ".join(c) for c in calls))

    def test_disk_probe_reports_missing_prjquota(self):
        _code, data, _calls = self._run(
            ["disk-probe", "/www/app.test", "/www"],
            {"findmnt": (0, "ext4 /www relatime")})
        self.assertFalse(data["supported"])
        self.assertIn("prjquota", data["reason"])

    def test_disk_show_uses_xfs_quota_report(self):
        code, data, calls = self._run(
            ["disk-show", "/www/app.test", "/www"],
            {"findmnt": (0, "xfs /www prjquota"),
             "xfs_quota": (0, "Project  Used\n10001  2.1G\n")})
        self.assertEqual(code, 0)
        self.assertIn("10001", data["report"])
        self.assertTrue(any(c[0] == "xfs_quota" for c in calls))


if __name__ == "__main__":
    unittest.main()
