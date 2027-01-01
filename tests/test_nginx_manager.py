"""core/nginx_manager：reload 前的 pid 文件修正 + 失败兜底重启。

修复背景：nginx -s reload 依赖 pid 文件定位 master；该文件在 nginx 多次启停后可能滞后
于真实 master（指向已退出的进程），导致打开过期的 Global\ngx_reload_<旧pid> 事件失败。
本测试验证 pid 路径解析、写回真实 PID、以及 reload 失败时退化为 stop+start。
"""
import os
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n
from core.config import IS_WIN
from core.nginx_manager import (
    NginxManager,
    _nonroot_permission_test_ok,
    _syntax_ok_success_text,
)


class _Lang(unittest.TestCase):
    """断言中文文案：显式切 zh_CN，避免英文 locale 下环境性失败。

    reload 的返回文案中「重启」目前缺译文靠回落才偶发通过，「平滑重载」有译文
    （"Nginx reloaded gracefully"），在英文环境下会直接失配。
    """

    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")

    def tearDown(self):
        _i18n.set_language(self._lang)


class NginxManagerPidFileTest(_Lang):

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, "logs"))
        self.conf_dir = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf_dir)
        self.conf = os.path.join(self.conf_dir, "nginx.conf")

    def _mgr(self, conf_text):
        with open(self.conf, "w", encoding="utf-8") as fh:
            fh.write(conf_text)
        m = NginxManager()
        m.prefix = self.tmp
        m.exe = "nginx"
        m.mode = "root"
        return m

    def test_pid_path_default(self):
        m = self._mgr("worker_processes 1;\n")
        self.assertEqual(m._pid_path(),
                         os.path.normpath(os.path.join(self.tmp, "logs", "nginx.pid")))

    def test_pid_path_from_conf_directive(self):
        m = self._mgr("pid     /custom/path/nginx.pid;\n")
        self.assertEqual(m._pid_path(), os.path.normpath("/custom/path/nginx.pid"))

    def test_pid_path_relative_directive(self):
        m = self._mgr("pid logs/my.pid;\n")
        self.assertEqual(m._pid_path(),
                         os.path.normpath(os.path.join(self.tmp, "logs", "my.pid")))

    def test_sync_pid_file_writes_live_master(self):
        m = self._mgr("worker_processes 1;\n")
        m._sync_pid_file(4242)
        with open(m._pid_path(), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "4242")

    def test_reload_writes_pid_then_falls_back_to_restart(self):
        m = self._mgr("worker_processes 1;\n")
        m.get_status = mock.Mock(return_value=(True, [9999]))  # 单进程即 master

        calls = []

        def fake_run_cmd(args, timeout=10):
            calls.append(args)
            # 第一次 reload 失败（模拟 pid 文件滞后），其余当作成功
            if len(calls) == 1:
                return (1, "", "OpenEvent ngx_reload_9999 failed")
            return (0, "", "")

        with mock.patch.object(m, "stop") as stop, \
                mock.patch.object(m, "start") as start, \
                mock.patch("core.nginx_manager.pu.run_cmd",
                           side_effect=fake_run_cmd):
            msg = m.reload()
        # 单进程 → 已把真实 master PID 写回 pid 文件
        with open(m._pid_path(), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "9999")
        # reload 失败 → 兜底 stop + start，配置得以应用
        stop.assert_called_once()
        start.assert_called_once()
        self.assertIn("重启", msg)

    def test_reload_graceful_when_ok(self):
        m = self._mgr("worker_processes 1;\n")
        m.get_status = mock.Mock(return_value=(True, [9999]))
        with mock.patch.object(m, "stop") as stop, \
                mock.patch.object(m, "start") as start, \
                mock.patch("core.nginx_manager.pu.run_cmd",
                           return_value=(0, "", "")):
            msg = m.reload()
        stop.assert_not_called()
        start.assert_not_called()
        self.assertIn("平滑重载", msg)

    @unittest.skipIf(IS_WIN, "Windows 的 site_base 固定走 prefix/conf")
    def test_pid_path_reads_system_layout_main_conf(self):
        """发行版布局主配置在 prefix/nginx.conf，不在 prefix/conf/nginx.conf。"""
        with open(os.path.join(self.tmp, "nginx.conf"), "w", encoding="utf-8") as fh:
            fh.write("pid /run/nginx.pid;\n")
        m = NginxManager()
        m.prefix = self.tmp
        m.exe = "nginx"
        m.mode = "system"
        self.assertEqual(m.main_conf, os.path.join(self.tmp, "nginx.conf"))
        self.assertEqual(m._pid_path(), os.path.normpath("/run/nginx.pid"))


class NginxNonrootTestOutputTest(unittest.TestCase):
    PERM_FAIL = (
        '2026/12/21 15:33:01 [warn] 1#1: the "user" directive makes sense only '
        "if the master process runs with super-user privileges, ignored\n"
        "nginx: the configuration file /etc/nginx/nginx.conf syntax is ok\n"
        '2026/12/21 15:33:01 [emerg] 1#1: open() "/run/nginx.pid" failed '
        "(13: Permission denied)\n"
        "nginx: configuration file /etc/nginx/nginx.conf test failed"
    )

    def test_permission_denied_after_syntax_ok_is_accepted(self):
        self.assertTrue(_nonroot_permission_test_ok(1, self.PERM_FAIL))
        text = _syntax_ok_success_text("/etc/nginx/nginx.conf")
        self.assertIn("successful", text)
        self.assertNotIn("failed", text)

    def test_real_syntax_error_is_not_accepted(self):
        bad = (
            'nginx: [emerg] unexpected "}" in /etc/nginx/nginx.conf:12\n'
            "nginx: configuration file /etc/nginx/nginx.conf test failed"
        )
        self.assertFalse(_nonroot_permission_test_ok(1, bad))

    def test_bind_in_use_is_not_accepted(self):
        busy = (
            "nginx: the configuration file /etc/nginx/nginx.conf syntax is ok\n"
            "nginx: [emerg] bind() to 0.0.0.0:80 failed (98: Address already in use)\n"
            "nginx: configuration file /etc/nginx/nginx.conf test failed"
        )
        self.assertFalse(_nonroot_permission_test_ok(1, busy))

    def test_manager_rewrites_permission_only_failure(self):
        m = NginxManager()
        m.exe = "nginx"
        m.prefix = "/etc/nginx"
        m.mode = "system"
        with mock.patch("core.nginx_manager.pu.run_cmd",
                        return_value=(1, "", self.PERM_FAIL)):
            out = m.test_config()
            code, verified = m.verify_config()
        self.assertIn("successful", out.lower())
        self.assertNotIn("failed", out.lower())
        self.assertEqual(code, 0)
        self.assertIn("successful", verified.lower())

    def test_system_start_explains_permission_denied(self):
        lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(lambda: _i18n.set_language(lang))
        m = NginxManager()
        m.exe = "/usr/sbin/nginx"
        m.prefix = "/etc/nginx"
        m.mode = "system"
        with mock.patch.object(m, "_systemd_unit", return_value=None), \
                mock.patch.object(m, "_ensure_exe", return_value=None), \
                mock.patch.object(m, "get_status", return_value=(False, [])), \
                mock.patch("core.nginx_manager.pu.run_cmd",
                           return_value=(1, "", 'open() "/var/log/nginx/error.log" failed (13: Permission denied)')), \
                mock.patch("core.nginx_manager.time.sleep"), \
                mock.patch("core.nginx_manager.pu.invalidate_process_cache"):
            msg = m.start()
        self.assertIn("Permission denied", msg)
        self.assertIn("不会提权", msg)


if __name__ == "__main__":
    unittest.main()
