# -*- coding: utf-8 -*-
"""open_terminal 的 Linux 分支：此前忽略 command 参数，命令永远跑 php -v。"""
import unittest
from unittest import mock

from core import process_utils as pu


class OpenTerminalLinuxTest(unittest.TestCase):
    def _run(self, **kwargs):
        with mock.patch.object(pu, "IS_WIN", False), \
                mock.patch.object(pu.sys, "platform", "linux"), \
                mock.patch.object(pu.subprocess, "Popen") as popen:
            ok = pu.open_terminal(**kwargs)
        return ok, popen

    def test_command_is_used_instead_of_hardcoded_php_v(self):
        ok, popen = self._run(cwd="/tmp/app", path_prepend="/opt/php",
                              command="composer install")
        self.assertTrue(ok)
        args = popen.call_args[0][0]
        self.assertIn("bash", args)
        script = args[-1]
        self.assertIn("composer install", script)
        self.assertNotIn("php -v", script)
        self.assertIn("exec bash", script)

    def test_paths_are_quoted(self):
        ok, popen = self._run(cwd="/tmp/my dir", path_prepend="/opt/php dir",
                              command="php -v")
        self.assertTrue(ok)
        script = popen.call_args[0][0][-1]
        self.assertIn("'/tmp/my dir'", script)
        self.assertIn("'/opt/php dir'", script)

    def test_default_command_is_php_v(self):
        ok, popen = self._run(cwd="/tmp/app")
        self.assertTrue(ok)
        self.assertIn("php -v", popen.call_args[0][0][-1])


class OpenTerminalDarwinTest(unittest.TestCase):
    def _run(self, **kwargs):
        with mock.patch.object(pu, "IS_WIN", False), \
                mock.patch.object(pu.sys, "platform", "darwin"), \
                mock.patch.object(pu.subprocess, "Popen") as popen:
            ok = pu.open_terminal(**kwargs)
        return ok, popen

    def test_script_is_a_positional_arg_not_applescript_source(self):
        ok, popen = self._run(cwd='/tmp/a"b', path_prepend='/opt/php dir',
                              command="composer install")
        self.assertTrue(ok)
        args = popen.call_args[0][0]
        self.assertEqual(args[0], "osascript")
        # 源码固定：不含用户路径，也不含命令文本
        source = args[2]
        self.assertNotIn('a"b', source)
        self.assertNotIn("composer install", source)
        self.assertIn("do script (item 1 of argv)", source)
        # 用户数据只在最后一个位置参数里，路径按 shell 规则引用
        script = args[-1]
        self.assertIn("composer install", script)
        self.assertNotIn('cd /tmp/a"b;', script)
        self.assertIn("'/tmp/a\"b'", script)
        self.assertIn("'/opt/php dir'", script)

    def test_activate_is_in_same_applescript(self):
        _ok, popen = self._run()
        args = popen.call_args[0][0]
        self.assertIn("activate", args[2])
        self.assertEqual(args[-1], "echo Gearbox; php -v")


class OpenWindowsTerminalTest(unittest.TestCase):
    """SSH 在 Windows 上优先 wt.exe：argv 逐项传入（不经 cmd 二次解析），缺失时返回 False。"""

    def test_runs_argv_directly_in_new_window(self):
        argv = ["ssh", "-o", "UserKnownHostsFile=C:\\a b\\known", "user@host"]
        with mock.patch.object(pu, "IS_WIN", True), \
                mock.patch.object(pu.shutil, "which",
                                  return_value="C:\\wt.exe"), \
                mock.patch.object(pu.subprocess, "Popen") as popen:
            ok = pu.open_windows_terminal(argv)
        self.assertTrue(ok)
        args = popen.call_args[0][0]
        self.assertEqual(args, ["C:\\wt.exe", "-w", "new", "--", *argv])

    def test_missing_wt_returns_false_without_spawning(self):
        with mock.patch.object(pu, "IS_WIN", True), \
                mock.patch.object(pu.shutil, "which", return_value=None), \
                mock.patch.object(pu.subprocess, "Popen") as popen:
            self.assertFalse(pu.open_windows_terminal(["ssh", "user@host"]))
        popen.assert_not_called()

    def test_non_windows_is_noop(self):
        with mock.patch.object(pu, "IS_WIN", False), \
                mock.patch.object(pu.subprocess, "Popen") as popen:
            self.assertFalse(pu.open_windows_terminal(["ssh", "user@host"]))
        popen.assert_not_called()

    def test_spawn_failure_returns_false(self):
        with mock.patch.object(pu, "IS_WIN", True), \
                mock.patch.object(pu.shutil, "which",
                                  return_value="C:\\wt.exe"), \
                mock.patch.object(pu.subprocess, "Popen",
                                  side_effect=OSError("boom")):
            self.assertFalse(pu.open_windows_terminal(["ssh", "user@host"]))


class StartHiddenEnvTest(unittest.TestCase):
    """多 worker（ADR 40）：start_hidden 必须把附加 env 并进当前环境。"""

    def test_env_is_merged_into_child_environment(self):
        with mock.patch.object(pu, "IS_WIN", False), \
                mock.patch.dict(pu.os.environ, {"PHPVM_TEST_BASE": "1"}), \
                mock.patch.object(pu.subprocess, "Popen") as popen:
            rc, out, err = pu.start_hidden(
                "/bin/true", ["-b", "127.0.0.1:1"],
                env={"PHP_FCGI_CHILDREN": "4"})
        self.assertEqual((rc, out, err), (0, "", ""))
        child_env = popen.call_args.kwargs["env"]
        self.assertEqual(child_env["PHP_FCGI_CHILDREN"], "4")
        self.assertEqual(child_env["PHPVM_TEST_BASE"], "1",
                         "附加 env 必须与当前环境合并，而不是整体替换")

    def test_posix_ps_snapshot_accepts_padded_pid(self):
        sample = "      1 /sbin/init\n   4242 nginx: master process /usr/sbin/nginx\n"
        with mock.patch.object(pu, "IS_WIN", False), \
                mock.patch.object(pu, "run_cmd", return_value=(0, sample, "")):
            snap = pu.get_process_cmd_snapshot(force=True)
        self.assertEqual(snap[1], "/sbin/init")
        self.assertIn("nginx: master", snap[4242])

    def test_no_env_means_inherit(self):
        with mock.patch.object(pu, "IS_WIN", False), \
                mock.patch.object(pu.subprocess, "Popen") as popen:
            pu.start_hidden("/bin/true", [])
        self.assertIsNone(popen.call_args.kwargs["env"])


if __name__ == "__main__":
    unittest.main()
