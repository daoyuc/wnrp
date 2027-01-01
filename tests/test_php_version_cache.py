# -*- coding: utf-8 -*-
"""PHP 版本探测的落盘缓存：mtime 未变时不再重复执行 php -v。"""
import json
import os
import tempfile
import unittest
from unittest import mock

from core import app_paths
from core.php_manager import PhpManager, PhpVersion


class PhpVersionDiskCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._old_home = os.environ.get("PHPVM_HOME")
        os.environ["PHPVM_HOME"] = self.tmp.name
        app_paths._data_dir = None
        PhpManager._VERSION_CACHE.clear()
        PhpManager._VERSION_CACHE_LOADED = False
        PhpManager._VERSION_CACHE_DIRTY = False
        self.addCleanup(self._restore)

    def _restore(self):
        if self._old_home is None:
            os.environ.pop("PHPVM_HOME", None)
        else:
            os.environ["PHPVM_HOME"] = self._old_home
        app_paths._data_dir = None
        PhpManager._VERSION_CACHE.clear()
        PhpManager._VERSION_CACHE_LOADED = False
        PhpManager._VERSION_CACHE_DIRTY = False

    def _version(self, exe: str) -> PhpVersion:
        return PhpVersion(
            name="php", display="", dir=os.path.dirname(exe),
            cgi=exe, ini="", port=9000,
        )

    def test_second_process_reuses_disk_cache(self):
        exe = os.path.join(self.tmp.name, "php")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(exe, 0o755)
        mgr = PhpManager.__new__(PhpManager)
        version = self._version(exe)
        with mock.patch("core.php_manager.pu.run_cmd",
                        return_value=(0, "PHP 8.5.10 (cli)", "")) as run:
            self.assertEqual(mgr._probe_version(version), ("8.5.10", ""))
            self.assertEqual(run.call_count, 1)
        cache_path = os.path.join(self.tmp.name, "php_version_cache.json")
        self.assertTrue(os.path.isfile(cache_path))
        with open(cache_path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertIn(exe, saved)

        PhpManager._VERSION_CACHE.clear()
        PhpManager._VERSION_CACHE_LOADED = False
        with mock.patch("core.php_manager.pu.run_cmd",
                        return_value=(0, "PHP 8.5.10 (cli)", "")) as run:
            self.assertEqual(mgr._probe_version(version), ("8.5.10", ""))
            run.assert_not_called()
