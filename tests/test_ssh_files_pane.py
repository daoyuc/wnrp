# -*- coding: utf-8 -*-
"""SSH 远端文件 GUI：路径工具、worker 分发、面板契约（有显示才真建窗）。"""
from __future__ import annotations

import inspect
import os
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n
from tests import tk_support

load_tests = tk_support.load_module_in_fresh_interpreter("tests.test_ssh_files_pane")


class _Lang(unittest.TestCase):
    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")

    def tearDown(self):
        _i18n.set_language(self._lang)


class ParentPathTest(_Lang):
    def test_parent_remote_path(self):
        from ui.ssh_files_pane import parent_remote_path
        self.assertEqual(parent_remote_path("/var/www"), "/var")
        self.assertEqual(parent_remote_path("/var"), "/")
        self.assertEqual(parent_remote_path("/"), "/")
        self.assertEqual(parent_remote_path("."), ".")
        self.assertEqual(parent_remote_path("a/b"), "a")


class RunFileJobDispatchTest(_Lang):
    def test_dispatch_calls_ssh_files(self):
        from ui import ssh_files_pane
        host = {"name": "d", "host": "1.2.3.4", "user": "u", "port": 22,
                "auth": "password", "password": "x"}
        with mock.patch.object(ssh_files_pane.ssh_files, "list_dir",
                               return_value={"ok": True, "path": "/"}) as ls:
            res = ssh_files_pane.run_file_job(host, {"op": "ls", "path": "/"},
                                             trust=True)
            self.assertTrue(res["ok"])
            ls.assert_called_once()
            self.assertTrue(ls.call_args.kwargs.get("trust"))
        with mock.patch.object(ssh_files_pane.ssh_files, "remove",
                               return_value={"ok": True}) as rm:
            ssh_files_pane.run_file_job(
                host, {"op": "rm", "path": "/tmp/x", "yes": True})
            self.assertTrue(rm.call_args.kwargs.get("yes"))


class SshPanelFileWiringTest(_Lang):
    def test_panel_embeds_files_pane_and_no_auto_sftp_on_refresh(self):
        from ui import ssh_panel
        build = inspect.getsource(ssh_panel.SshPanel._build)
        self.assertIn("SshFilesPane", build)
        self.assertIn("远端文件", build)
        auto = inspect.getsource(ssh_panel.SshPanel.auto_refresh)
        self.assertIn("reload", auto)
        # auto_refresh 不得直接发起文件 job
        self.assertNotIn("_start_file_job", auto)
        pick = inspect.getsource(ssh_panel.SshPanel._on_pick)
        self.assertIn("reset_listing", pick)
        start = inspect.getsource(ssh_panel.SshPanel._start_bg)
        self.assertIn("run_file_job", start)
        result = inspect.getsource(ssh_panel.SshPanel._on_result)
        self.assertIn('kind == "file"', result)


class SshFilesPaneSmokeTest(_Lang):
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        env = mock.patch.dict(os.environ, {
            "PHPVM_SSH_HOSTS": os.path.join(self._tmp.name, "hosts.json"),
            "PHPVM_SSH_KNOWN_HOSTS": os.path.join(self._tmp.name, "known"),
            "PHPVM_SSH_KEY_DIR": os.path.join(self._tmp.name, "keys"),
        })
        env.start()
        self.addCleanup(env.stop)

    def test_pane_and_panel_build(self):
        if not tk_support.has_display():
            self.skipTest("no display")
        try:
            root = tk_support.new_root()
        except Exception:  # noqa: BLE001
            self.skipTest("no display")
        try:
            from tests.fakes import FakeConfig
            from ui.ssh_files_pane import SshFilesPane
            from ui.ssh_panel import SshPanel

            jobs = []
            notes = []
            status = []
            host = {"id": "h1", "name": "demo", "host": "10.0.0.8",
                    "port": 22, "user": "deploy", "auth": "password",
                    "password": "x", "tags": []}

            pane = SshFilesPane(
                root,
                get_host=lambda: host,
                start_job=lambda op, **kw: jobs.append((op, kw)),
                notify=lambda msg, level="info": notes.append((msg, level)),
                set_status=lambda s: status.append(s),
            )
            self.assertTrue(hasattr(pane, "refresh_theme"))
            pane.sync_actions()
            pane.refresh_listing()
            self.assertEqual(jobs[-1][0], "ls")
            pane.apply_list_result({
                "ok": True, "path": "/home", "count": 1, "truncated": False,
                "entries": [{"name": "a.txt", "path": "/home/a.txt",
                             "type": "file", "size": 3, "mtime": 0,
                             "mode": "-rw-r--r--"}],
            })
            self.assertEqual(len(pane._tree.get_children()), 1)
            pane.refresh_theme()
            pane.destroy()

            cfg = FakeConfig(settings={"ssh_snippets_builtin": 1,
                                       "disabled_modules": []})
            panel = SshPanel(root, cfg, lambda msg, level="info": None)
            self.assertIsNotNone(panel._files_pane)
            self.assertTrue(hasattr(panel, "auto_refresh"))
            panel.auto_refresh()
            panel.refresh_theme()
            panel.destroy()
        finally:
            tk_support.destroy_root(root)


if __name__ == "__main__":
    unittest.main()
