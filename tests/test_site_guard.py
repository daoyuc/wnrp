# -*- coding: utf-8 -*-
"""入侵检测：扫描规则、隔离恢复、日志汇总与封禁门禁。"""
import os
import tempfile
import unittest
from unittest import mock

from core import app_paths, site_guard


def _roots(root: str) -> list[dict]:
    return [{"site": "demo.test", "root": root, "file": "", "server_name": "demo.test"}]


class ScanTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self._patch = mock.patch.object(app_paths, "_data_dir", self.root)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def _write(self, rel: str, text: str) -> str:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_detects_eval_and_skips_vendor(self):
        bad = self._write("shell.php", "<?php eval($_POST['x']);")
        self._write("ok.php", "<?php echo 'hello';")
        self._write("vendor/hidden.php", "<?php eval($_POST['x']);")
        self._write("upload.php.jpg", "<?php system($_GET['c']);")
        result = site_guard.scan(roots=_roots(self.root))
        paths = {item["path"] for item in result["findings"]}
        self.assertIn(bad, paths)
        self.assertTrue(any(item["rel"].endswith("upload.php.jpg") for item in result["findings"]))
        self.assertFalse(any("vendor" in item["rel"] for item in result["findings"]))
        self.assertFalse(any(item["rel"] == "ok.php" for item in result["findings"]))

    def test_symlink_escape_is_ignored(self):
        outside = tempfile.NamedTemporaryFile("w", suffix=".php", delete=False)
        outside.write("<?php eval($_POST['x']);")
        outside.close()
        self.addCleanup(lambda: os.path.exists(outside.name) and os.remove(outside.name))
        link = os.path.join(self.root, "link.php")
        os.symlink(outside.name, link)
        result = site_guard.scan(roots=_roots(self.root))
        self.assertFalse(any(item["path"] == os.path.realpath(link) for item in result["findings"]))
        self.assertFalse(any(item["rel"] == "link.php" for item in result["findings"]))

    def test_quarantine_requires_same_hash_and_restore_refuses_overwrite(self):
        path = self._write("shell.php", "<?php eval($_POST['x']);")
        digest = site_guard.file_digest(path)
        denied = site_guard.quarantine(path, digest, roots=_roots(self.root))
        self.assertFalse(denied["ok"])
        self.assertTrue(os.path.isfile(path))

        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n// changed")
        changed = site_guard.quarantine(path, digest, confirm=True, roots=_roots(self.root))
        self.assertFalse(changed["ok"])
        self.assertTrue(os.path.isfile(path))

        digest = site_guard.file_digest(path)
        moved = site_guard.quarantine(path, digest, confirm=True, roots=_roots(self.root))
        self.assertTrue(moved["ok"], moved)
        self.assertFalse(os.path.exists(path))
        item_id = moved["item"]["id"]

        with open(path, "w", encoding="utf-8") as fh:
            fh.write("<?php echo 1;")
        blocked = site_guard.restore(item_id, confirm=True)
        self.assertFalse(blocked["ok"])
        os.remove(path)
        restored = site_guard.restore(item_id, confirm=True)
        self.assertTrue(restored["ok"], restored)
        self.assertTrue(os.path.isfile(path))

    def test_purge_only_quarantined_and_needs_confirm(self):
        path = self._write("shell.php", "<?php assert($_REQUEST['x']);")
        digest = site_guard.file_digest(path)
        moved = site_guard.quarantine(path, digest, confirm=True, roots=_roots(self.root))
        item_id = moved["item"]["id"]
        denied = site_guard.purge(item_id)
        self.assertFalse(denied["ok"])
        self.assertEqual(len(site_guard.list_quarantine()), 1)
        done = site_guard.purge(item_id, confirm=True)
        self.assertTrue(done["ok"])
        self.assertEqual(site_guard.list_quarantine(), [])


class LogTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(app_paths, "_data_dir", self._tmp.name)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_groups_traversal_and_scanner_by_source(self):
        lines = [
            '203.0.113.9 - - [13/Dec/2026:01:00:00 +0800] "GET /../../etc/passwd HTTP/1.1" 404 12 "-" "Mozilla"',
            '203.0.113.9 - - [13/Dec/2026:01:00:01 +0800] "GET /index.php HTTP/1.1" 200 12 "-" "sqlmap/1.0"',
            '198.51.100.4 - - [13/Dec/2026:01:00:02 +0800] "GET /index.php HTTP/1.1" 200 12 "-" "Mozilla"',
            "not a log line",
        ]
        result = site_guard.inspect_logs(lines=lines)
        self.assertTrue(result["ok"])
        self.assertEqual(result["skipped"], 1)
        by_ip = {row["ip"]: row for row in result["hits"]}
        self.assertIn("203.0.113.9", by_ip)
        self.assertIn("traversal", by_ip["203.0.113.9"]["kinds"])
        self.assertIn("scanner", by_ip["203.0.113.9"]["kinds"])
        self.assertNotIn("198.51.100.4", by_ip)


class BlockTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(app_paths, "_data_dir", self._tmp.name)
        self._patch.start()
        self.conf = os.path.join(self._tmp.name, "demo.conf")
        with open(self.conf, "w", encoding="utf-8") as fh:
            fh.write("server {\n    listen 80;\n    server_name demo.test;\n}\n")
        site_guard.inspect_logs(lines=[
            '203.0.113.9 - - [13/Dec/2026:01:00:00 +0800] "GET /../../x HTTP/1.1" 404 12 "-" "Mozilla"',
            '127.0.0.1 - - [13/Dec/2026:01:00:00 +0800] "GET /../../x HTTP/1.1" 404 12 "-" "Mozilla"',
        ])

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_block_requires_confirm_and_known_address(self):
        denied = site_guard.block_ip("203.0.113.9", files=[self.conf], checker=lambda: True,
                                     reload=False)
        self.assertFalse(denied["ok"])
        with open(self.conf, encoding="utf-8") as fh:
            self.assertNotIn("phpvm-guard", fh.read())

        unknown = site_guard.block_ip("198.51.100.8", confirm=True, files=[self.conf],
                                      checker=lambda: True, reload=False)
        self.assertFalse(unknown["ok"])

        loop = site_guard.block_ip("127.0.0.1", confirm=True, files=[self.conf],
                                   checker=lambda: True, reload=False)
        self.assertFalse(loop["ok"])

    def test_failed_nginx_check_rolls_back(self):
        before = open(self.conf, encoding="utf-8").read()
        result = site_guard.block_ip(
            "203.0.113.9", confirm=True, files=[self.conf],
            checker=lambda: "test failed", reload=False)
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("rolled_back"))
        with open(self.conf, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(site_guard.list_blocks(), [])

    def test_successful_block_writes_managed_include(self):
        result = site_guard.block_ip(
            "203.0.113.9", confirm=True, files=[self.conf],
            checker=lambda: True, reload=False)
        self.assertTrue(result["ok"], result)
        with open(self.conf, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("phpvm-guard", text)
        with open(site_guard.deny_path(), encoding="utf-8") as fh:
            self.assertIn("deny 203.0.113.9;", fh.read())
        self.assertEqual(site_guard.list_blocks(), ["203.0.113.9"])


if __name__ == "__main__":
    unittest.main()
