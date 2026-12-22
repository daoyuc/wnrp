# -*- coding: utf-8 -*-
"""SPA 配对：静态前端、相邻 Laravel、vhost /api 反代。"""
import os
import tempfile
import unittest

from core.plugins.spa_pair import MANIFEST, scan
from core.vhost_manager import VhostEntry


class ManifestTest(unittest.TestCase):
    def test_manifest_shape(self):
        self.assertEqual(MANIFEST.key, "spa_pair")
        self.assertEqual(MANIFEST.panel[1], "SpaPairPanel")


class SpaPairScanTest(unittest.TestCase):
    def test_pairs_spa_with_sibling_laravel_and_detects_proxy(self):
        with tempfile.TemporaryDirectory() as tmp:
            spa = os.path.join(tmp, "web", "site-dist")
            api = os.path.join(tmp, "api")
            public = os.path.join(api, "public")
            os.makedirs(spa)
            os.makedirs(public)
            open(os.path.join(spa, "index.html"), "w").close()
            open(os.path.join(api, "artisan"), "w").close()
            conf = os.path.join(tmp, "spa.conf")
            with open(conf, "w", encoding="utf-8") as fh:
                fh.write("location /api/ {\n    proxy_pass http://127.0.0.1:8000;\n}\n")
            entries = [
                VhostEntry(server_name="www.app.test", file=conf, root=spa),
                VhostEntry(server_name="app.test", file="api.conf",
                           root=public, php_version="php82"),
            ]
            data = scan.report(entries=entries)
        self.assertEqual(data["total"], 1)
        row = data["sites"][0]
        self.assertEqual(row["domain"], "www.app.test")
        self.assertEqual(row["backend"], "app.test")
        self.assertTrue(row["api_proxy"])
        self.assertEqual(row["level"], "ok")

    def test_warns_when_api_is_not_proxied(self):
        with tempfile.TemporaryDirectory() as tmp:
            spa = os.path.join(tmp, "app", "dist")
            api = os.path.join(tmp, "app", "backend")
            os.makedirs(spa)
            os.makedirs(api)
            open(os.path.join(spa, "index.html"), "w").close()
            open(os.path.join(api, "artisan"), "w").close()
            conf = os.path.join(tmp, "spa.conf")
            open(conf, "w").close()
            entries = [
                VhostEntry(server_name="spa.test", file=conf, root=spa),
                VhostEntry(server_name="api.test", file="api.conf",
                           root=api, php_version="php82"),
            ]
            row = scan.report(entries=entries)["sites"][0]
        self.assertIn("no_api_proxy", row["issues"])
        self.assertEqual(row["level"], "warn")

    def test_unrelated_static_site_is_not_paired(self):
        with tempfile.TemporaryDirectory() as tmp:
            spa = os.path.join(tmp, "site-a")
            api = os.path.join(tmp, "site-b")
            os.makedirs(spa)
            os.makedirs(api)
            open(os.path.join(spa, "index.html"), "w").close()
            open(os.path.join(api, "artisan"), "w").close()
            entries = [
                VhostEntry(server_name="docs.test", file="a.conf", root=spa),
                VhostEntry(server_name="app.test", file="b.conf",
                           root=api, php_version="php82"),
            ]
            data = scan.report(entries=entries)
        self.assertEqual(data["total"], 0)
