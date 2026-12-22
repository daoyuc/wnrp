# -*- coding: utf-8 -*-
"""前端开发态：hot / 构建清单 / 端口判定。不读真实 nginx，不启动 Vite。"""
import os
import tempfile
import unittest
from unittest import mock

from core.plugins.front_dev import MANIFEST, scan
from core.plugins.vhost_sites import project_root
from core.vhost_manager import VhostEntry


def _entry(domain, root, php="php82"):
    return VhostEntry(server_name=domain, file="a.conf", root=root,
                      php_version=php)


class ManifestTest(unittest.TestCase):
    def test_manifest_shape(self):
        self.assertEqual(MANIFEST.key, "front_dev")
        self.assertEqual(MANIFEST.panel[1], "FrontDevPanel")


class ProjectRootTest(unittest.TestCase):
    def test_public_docroot_uses_parent_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            public = os.path.join(tmp, "public")
            os.makedirs(public)
            open(os.path.join(tmp, "artisan"), "w").close()
            self.assertEqual(project_root(public), os.path.abspath(tmp))


class FrontDevScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = self.tmp.name
        self.public = os.path.join(self.project, "public")
        os.makedirs(self.public)
        open(os.path.join(self.project, "artisan"), "w").close()
        open(os.path.join(self.project, "vite.config.js"), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def _report(self):
        return scan.report(entries=[_entry("app.test", self.public)])

    def test_built_when_manifest_exists(self):
        build = os.path.join(self.public, "build")
        os.makedirs(build)
        open(os.path.join(build, "manifest.json"), "w").close()
        row = self._report()["sites"][0]
        self.assertEqual(row["mode"], "built")
        self.assertEqual(row["level"], "ok")

    def test_stale_hot_when_port_closed(self):
        with open(os.path.join(self.public, "hot"), "w", encoding="utf-8") as fh:
            fh.write("http://127.0.0.1:5173\n")
        with mock.patch.object(scan, "_port_open", return_value=False):
            row = self._report()["sites"][0]
        self.assertEqual(row["mode"], "vite_stale")
        self.assertEqual(row["level"], "warn")

    def test_vite_dev_when_hot_port_listens(self):
        with open(os.path.join(self.public, "hot"), "w", encoding="utf-8") as fh:
            fh.write("http://127.0.0.1:5173\n")
        with mock.patch.object(scan, "_port_open", return_value=True):
            row = self._report()["sites"][0]
        self.assertEqual(row["mode"], "vite_dev")
        self.assertTrue(row["listening"])

    def test_hot_url_off_loopback_is_ignored(self):
        self.assertIsNone(scan._hot_port("http://example.com:5173"))
        self.assertEqual(scan._hot_port("http://localhost:5174"), 5174)

    def test_spa_dist_counts_as_built(self):
        dist = os.path.join(self.project, "site-dist")
        os.makedirs(dist)
        open(os.path.join(dist, "index.html"), "w").close()
        data = scan.report(entries=[_entry("www.app.test", dist, php="")])
        self.assertEqual(data["sites"][0]["mode"], "built")

    def test_package_json_without_vite_is_not_missing_assets(self):
        os.remove(os.path.join(self.project, "vite.config.js"))
        with open(os.path.join(self.project, "package.json"), "w",
                  encoding="utf-8") as fh:
            fh.write("{}")
        row = self._report()["sites"][0]
        self.assertEqual(row["mode"], "no_vite")

    def test_livewire_from_composer(self):
        with open(os.path.join(self.project, "composer.json"), "w",
                  encoding="utf-8") as fh:
            fh.write('{"require": {"livewire/livewire": "^3.0"}}')
        build = os.path.join(self.public, "build")
        os.makedirs(build)
        open(os.path.join(build, "manifest.json"), "w").close()
        self.assertTrue(self._report()["sites"][0]["livewire"])
