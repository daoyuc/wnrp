# -*- coding: utf-8 -*-
"""core/file_backup：备份、还原、备份清理与「源不存在」语义。"""
import json
import os
import tempfile
import unittest
from unittest import mock

from core import file_backup


class FileBackupTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "nginx.conf")
        self._write("v1")

    def tearDown(self):
        self.dir.cleanup()

    def _write(self, text: str) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def _read(self) -> str:
        with open(self.path, "r", encoding="utf-8") as f:
            return f.read()

    def test_backup_and_restore_removes_backup(self):
        bak = file_backup.backup(self.path)
        self.assertEqual(bak, self.path + ".bak")
        self.assertTrue(os.path.exists(bak))
        self._write("v2")
        self.assertTrue(file_backup.restore(bak, self.path))
        self.assertEqual(self._read(), "v1")
        self.assertFalse(os.path.exists(bak), "默认还原后应删除备份（保持历史行为）")

    def test_restore_keeps_backup_when_asked(self):
        bak = file_backup.backup(self.path)
        self._write("v2")
        self.assertTrue(file_backup.restore(bak, self.path, remove_backup=False))
        self.assertEqual(self._read(), "v1")
        self.assertTrue(os.path.exists(bak))

    def test_restore_derives_target_from_backup_name(self):
        bak = file_backup.backup(self.path)
        self._write("v2")
        self.assertTrue(file_backup.restore(bak))  # 不传 path，按后缀反推
        self.assertEqual(self._read(), "v1")

    def test_backup_missing_source_returns_empty(self):
        self.assertEqual(file_backup.backup(os.path.join(self.dir.name, "nope")), "")
        self.assertFalse(file_backup.has_backup(os.path.join(self.dir.name, "nope")))

    def test_custom_suffix_like_hosts(self):
        bak = file_backup.backup(self.path, ".phpvm.bak")
        self.assertTrue(bak.endswith(".phpvm.bak"))
        self.assertTrue(file_backup.has_backup(self.path, ".phpvm.bak"))
        self._write("v2")
        self.assertTrue(file_backup.restore(bak))  # 反推原路径
        self.assertEqual(self._read(), "v1")

    def test_restore_without_backup_is_false_and_silent(self):
        self.assertFalse(file_backup.restore(os.path.join(self.dir.name, "x.bak"), self.path))
        self.assertEqual(self._read(), "v1")

    def test_backup_secret_tightens_backup_permissions(self):
        with mock.patch.object(file_backup, "set_secret_permissions", return_value=True) as perm:
            bak = file_backup.backup(self.path, secret=True)
        self.assertTrue(bak.endswith(".bak"))
        perm.assert_called_once_with(bak)


class SecretPermissionsTest(unittest.TestCase):
    """权限收紧的两种平台实现（单一权威入口 core.file_backup）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "secret.json")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{}")

    def test_posix_uses_0600(self):
        with mock.patch.object(file_backup, "IS_WIN", False), \
                mock.patch.object(file_backup.os, "chmod") as chmod:
            self.assertTrue(file_backup.set_secret_permissions(self.path))
        chmod.assert_called_once_with(self.path, 0o600)

    def test_windows_uses_icacls(self):
        with mock.patch.object(file_backup, "IS_WIN", True), \
                mock.patch.dict(os.environ, {"USERNAME": "bob"}), \
                mock.patch.object(file_backup.subprocess, "run") as run:
            self.assertTrue(file_backup.set_secret_permissions(self.path))
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "icacls")
        self.assertIn("bob:F", cmd)
        self.assertIn("/inheritance:r", cmd)

    def test_missing_file_or_user_is_false(self):
        self.assertFalse(file_backup.set_secret_permissions(""))
        self.assertFalse(file_backup.set_secret_permissions(
            os.path.join(self._tmp.name, "nope")))
        with mock.patch.object(file_backup, "IS_WIN", True), \
                mock.patch.dict(os.environ, {"USERNAME": ""}):
            self.assertFalse(file_backup.set_secret_permissions(self.path))

    def test_chmod_failure_is_silent(self):
        with mock.patch.object(file_backup, "IS_WIN", False), \
                mock.patch.object(file_backup.os, "chmod", side_effect=OSError("denied")):
            self.assertFalse(file_backup.set_secret_permissions(self.path))


class AtomicWriteJsonTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "nested", "data.json")

    def test_roundtrip_and_no_tmp_left(self):
        with mock.patch.object(file_backup, "set_secret_permissions", return_value=True) as perm:
            file_backup.atomic_write_json(self.path, {"a": 1}, secret=True)
        with open(self.path, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 1})
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["data.json"])
        self.assertEqual(perm.call_count, 2)


if __name__ == "__main__":
    unittest.main()
