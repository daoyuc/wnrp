# -*- coding: utf-8 -*-
"""Laravel 队列进程：注入快照与 cwd，不扫真实进程表。"""
import os
import tempfile
import unittest

from core.plugins.laravel_workers import MANIFEST, scan
from core.vhost_manager import VhostEntry


class ManifestTest(unittest.TestCase):
    def test_manifest_shape(self):
        self.assertEqual(MANIFEST.key, "laravel_workers")
        self.assertIsNone(MANIFEST.daemon_script)


class ClassifyTest(unittest.TestCase):
    def test_classifies_queue_and_schedule(self):
        self.assertEqual(scan.classify("php artisan queue:work"), "queue")
        self.assertEqual(scan.classify("php artisan schedule:work"), "schedule")
        self.assertEqual(scan.classify("php artisan horizon"), "queue")
        self.assertEqual(scan.classify("php artisan serve"), "")
        self.assertEqual(scan.classify("nginx"), "")


class WorkersReportTest(unittest.TestCase):
    def test_maps_worker_cwd_to_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "artisan"), "w").close()
            public = os.path.join(tmp, "public")
            os.makedirs(public)
            entry = VhostEntry(server_name="app.test", file="a.conf",
                               root=public, php_version="php82")
            snapshot = {
                11: "php artisan queue:work --sleep=1",
                12: "php artisan serve",
            }
            data = scan.report(
                entries=[entry], snapshot=snapshot,
                cwd_of=lambda pid: tmp if pid == 11 else "/tmp")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["running"], 1)
        self.assertEqual(data["sites"][0]["queue"], 1)
        self.assertEqual(data["sites"][0]["workers"][0]["pid"], 11)

    def test_unmatched_worker_is_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "artisan"), "w").close()
            entry = VhostEntry(server_name="app.test", file="a.conf", root=tmp)
            data = scan.report(
                entries=[entry],
                snapshot={9: "php artisan queue:listen"},
                cwd_of=lambda pid: "/elsewhere")
        self.assertEqual(data["running"], 0)
        self.assertEqual(data["unmatched"][0]["pid"], 9)
