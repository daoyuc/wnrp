# -*- coding: utf-8 -*-
"""PWA 就绪：只认文档根里的白名单文件，探测可注入。"""
import json
import os
import tempfile
import unittest
from unittest import mock

from core.plugins.pwa_ready import MANIFEST, scan
from core.vhost_manager import VhostEntry


class ManifestTest(unittest.TestCase):
    def test_manifest_shape(self):
        self.assertEqual(MANIFEST.key, "pwa_ready")
        self.assertEqual(MANIFEST.panel[1], "PwaReadyPanel")


class PwaReadyScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _entry(self, domain="app.test"):
        return VhostEntry(server_name=domain, file="a.conf", root=self.root)

    def test_skips_sites_without_pwa_files(self):
        data = scan.report(entries=[self._entry()])
        self.assertEqual(data["total"], 0)

    def test_ready_when_manifest_and_worker_ok(self):
        with open(os.path.join(self.root, "manifest.webmanifest"), "w",
                  encoding="utf-8") as fh:
            json.dump({"start_url": "/", "scope": "/"}, fh)
        open(os.path.join(self.root, "sw.js"), "w").close()

        def fake_get(domain, path, scheme, timeout):
            return {"status": 200, "cache_control": "no-cache", "error": ""}

        with mock.patch.object(scan, "_get", side_effect=fake_get):
            data = scan.report(entries=[self._entry("localhost")])
        row = data["sites"][0]
        self.assertEqual(row["level"], "ok")
        self.assertEqual(row["manifest"], "manifest.webmanifest")
        self.assertEqual(row["workers"], ["sw.js"])

    def test_warns_when_worker_is_immutable(self):
        with open(os.path.join(self.root, "manifest.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"start_url": "/"}, fh)
        open(os.path.join(self.root, "sw-mobile.js"), "w").close()

        def fake_get(domain, path, scheme, timeout):
            cache = "public, max-age=2592000, immutable" if path.endswith(".js") else "no-cache"
            return {"status": 200, "cache_control": cache, "error": ""}

        with mock.patch.object(scan, "_get", side_effect=fake_get):
            row = scan.report(entries=[self._entry("localhost")])["sites"][0]
        self.assertIn("worker_cached", row["issues"])
        self.assertEqual(row["level"], "warn")

    def test_http_non_local_is_insecure_context(self):
        open(os.path.join(self.root, "sw.js"), "w").close()
        with mock.patch.object(scan, "_get", return_value={
                "status": 200, "cache_control": "no-cache", "error": ""}):
            row = scan.report(entries=[self._entry("app.test")])["sites"][0]
        self.assertIn("insecure_context", row["issues"])
        self.assertIn("no_manifest", row["issues"])

    def test_get_rejects_non_whitelist_path(self):
        bad = scan._get("app.test", "/../secret", "http", 1)
        self.assertEqual(bad["error"], "bad_path")
