# -*- coding: utf-8 -*-
"""PhpManager 版本探测：``php -v`` 失败时给出可读原因（如 Homebrew 升级 icu 后老 keg 缺库）。

替代方案是只显示「未知」，用户无法区分「版本解析不出」与「二进制跑不起来」。
"""
import os
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n
from core import php_manager
from core.php_manager import PhpManager, PhpVersion, error_hint
from tests.fakes import FakeConfig

DYLD = ("dyld[60651]: Library not loaded: @loader_path/../../../../opt/icu4c/lib/"
        "libicui18n.74.dylib\n"
        "  Referenced from: /opt/homebrew/Cellar/php@5.6/5.6.40_10/bin/php\n"
        "  Reason: tried: '...' (no such file)\n")


class _LangFixture(unittest.TestCase):
    """断言中文文案：显式切到 zh_CN，避免英文 locale 下环境性失败。"""

    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")

    def tearDown(self):
        _i18n.set_language(self._lang)


class ErrorHintTest(_LangFixture):
    def test_dyld_missing_library_is_summarized(self):
        self.assertEqual(error_hint(DYLD), "缺少动态库：libicui18n.74.dylib")

    def test_generic_output_falls_back_to_first_line(self):
        self.assertEqual(error_hint("\n\nkaboom: bad things\nmore"), "kaboom: bad things")

    def test_empty_output(self):
        self.assertEqual(error_hint(""), "")
        self.assertEqual(error_hint(None), "")


class ProbeVersionTest(_LangFixture):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.exe = os.path.join(self.dir.name, php_manager.CLI_NAME)
        with open(self.exe, "wb") as f:
            f.write(b"")
        self.v = PhpVersion(name="php56", display="", dir=self.dir.name,
                            cgi=self.exe, ini="", port=9056)
        php_manager.PhpManager._VERSION_CACHE.clear()

    def _patch(self, out, err):
        p = mock.patch.object(php_manager.pu, "run_cmd", return_value=(0, out, err))
        p.start()
        self.addCleanup(p.stop)

    def _resolve(self):
        pm = PhpManager(FakeConfig())
        pm.versions = [self.v]
        pm.resolve(refresh_status=False)
        return pm

    def test_failure_records_reason_and_unknown_display(self):
        self._patch("", DYLD)
        self._resolve()
        self.assertEqual(self.v.display, php_manager.t("未知"))
        self.assertEqual(self.v.error, "缺少动态库：libicui18n.74.dylib")

    def test_success_clears_reason(self):
        self._patch("PHP 5.6.40 (cli) (built: Sep 27 2024)\n", "")
        self._resolve()
        self.assertEqual(self.v.display, "5.6.40")
        self.assertEqual(self.v.error, "")

    def test_parse_version_still_returns_string(self):
        self._patch("PHP 7.4.33 (cli)\n", "")
        pm = PhpManager(FakeConfig())
        self.assertEqual(pm.parse_version(self.v), "7.4.33")


class WorkerEnvTest(unittest.TestCase):
    """多 worker 环境变量（ADR 40）：Windows 恒关闭，posix 按设置钳制。"""

    def _pm(self, **settings):
        return PhpManager(FakeConfig(settings=settings))

    def test_posix_workers_fork_children(self):
        with mock.patch.object(php_manager, "IS_WIN", False):
            pm = self._pm(php_workers=4)
            self.assertEqual(pm.worker_count(), 4)
            self.assertEqual(pm._worker_env(), {
                "PHP_FCGI_CHILDREN": "4",
                "PHP_FCGI_MAX_REQUESTS": "1000",
            })

    def test_posix_single_worker_keeps_legacy_env(self):
        with mock.patch.object(php_manager, "IS_WIN", False):
            for n in (0, 1):
                self.assertIsNone(self._pm(php_workers=n)._worker_env(), n)

    def test_windows_ignores_setting(self):
        """Windows 版 php-cgi 不能 fork，PHP_FCGI_CHILDREN 无意义。"""
        with mock.patch.object(php_manager, "IS_WIN", True):
            pm = self._pm(php_workers=8)
            self.assertEqual(pm.worker_count(), 0)
            self.assertIsNone(pm._worker_env())

    def test_invalid_and_out_of_range_values(self):
        with mock.patch.object(php_manager, "IS_WIN", False):
            self.assertEqual(self._pm(php_workers="oops").worker_count(), 0)
            self.assertEqual(self._pm(php_workers=99).worker_count(), 16)
            self.assertEqual(self._pm(php_workers=-3).worker_count(), 0)
            self.assertEqual(self._pm().worker_count(), 0)


class StopMultiWorkerTest(_LangFixture):
    """多 worker 停止：master 会在子进程退出后立刻 fork 新 worker，必须按轮清理。"""

    def _version(self) -> PhpVersion:
        return PhpVersion(name="php84", display="8.4.0", dir="/tmp",
                          cgi="/tmp/php-cgi", ini="", port=9084)

    def _enter(self, port_seq):
        kill = mock.Mock(return_value=True)
        patchers = [
            mock.patch.object(PhpManager, "_systemd_unit", return_value=None),
            mock.patch.object(php_manager.pu, "port_to_pid", side_effect=port_seq),
            mock.patch.object(php_manager.pu, "kill_pid", kill),
            mock.patch.object(php_manager.pu, "invalidate_process_cache"),
            mock.patch.object(php_manager.time, "sleep"),
            mock.patch.object(PhpManager, "get_status", return_value=(False, None)),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        return kill

    def test_kills_respawned_workers_until_port_is_free(self):
        pm = PhpManager(FakeConfig())
        kill = self._enter([[11, 12], [13], []])
        msg = pm.stop(self._version())
        self.assertIn("已停止", msg)
        self.assertIn("11, 12, 13", msg)
        self.assertEqual([c.args[0] for c in kill.call_args_list], [11, 12, 13])

    def test_stop_without_listener_is_noop(self):
        pm = PhpManager(FakeConfig())
        self._enter([[]])
        msg = pm.stop(self._version())
        self.assertIn("未在运行", msg)


class FpmNativeStatusTest(_LangFixture):
    def test_fpm_running_follows_process_name_not_tcp_port(self):
        pm = PhpManager(FakeConfig())
        v = PhpVersion(name="php83", display="8.3.6", dir="/usr/sbin",
                       cgi="/usr/sbin/php-fpm8.3", ini="", port=9083,
                       backend="fpm", socket="/run/php/php8.3-fpm.sock")
        with mock.patch.object(pm, "_systemd_unit", return_value=None), \
                mock.patch.object(php_manager.pu, "get_process_cmd_snapshot",
                                  return_value={42: "php-fpm: master process (/etc/php/8.3/fpm/php-fpm.conf)"}), \
                mock.patch.object(php_manager.pu, "is_pid_alive_fast", return_value=True), \
                mock.patch.object(php_manager.pu, "port_to_pid_fast", return_value=[]):
            running, pid = pm.get_status(v)
        self.assertTrue(running)
        self.assertEqual(pid, 42)

    def test_fpm_start_explains_missing_systemd(self):
        pm = PhpManager(FakeConfig())
        v = PhpVersion(name="php83", display="8.3.6", dir="/usr/sbin",
                       cgi="/usr/sbin/php-fpm8.3", ini="", port=9083,
                       backend="fpm", socket="/run/php/php8.3-fpm.sock")
        with mock.patch.object(pm, "_systemd_unit", return_value=None), \
                mock.patch("core.systemd_service.available", return_value=False), \
                mock.patch("core.systemd_service.system_state", return_value="offline"):
            with self.assertRaises(RuntimeError) as cm:
                pm.start(v)
        self.assertIn("offline", str(cm.exception))
        self.assertIn("systemd", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
