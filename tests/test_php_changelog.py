# -*- coding: utf-8 -*-
"""core/php_changelog.py：官方 ChangeLog 解析 / 升级区间挑选 / 缓存 / CLI。

用离线夹具覆盖官方页面的真实结构（``<section class="version">`` → 组件 ``li`` →
条目 ``li``，含带链接条目、无组件标题的顶层条目、未发布的开发版条目），
联网一律 mock，保证 CI 无网络也稳定。
"""
import unittest
from unittest import mock

import cli
from core import php_changelog as pc

HTML = """
<a id="PHP_8_4"></a>
<section class="version" id="8.4.3"><!-- {{{ 8.4.3 -->
<h3>Version 8.4.3</h3>
<b><time class='releasedate' datetime='2025-01-16'>16 Jan 2025</time></b>
<ul><li>Core:
<ul>
  <li>Fixed bug <a href="https://github.com/php/php-src/issues/1">GH-1</a> (crash on exit).</li>
  <li>Fixed CVE-2024-11235 (UAF in __set).</li>
</ul></li>
<li>Standard:
<ul>
  <li>Fixed nested list:
    <ul><li>inner a</li><li>inner b</li></ul>
  </li>
</ul></li>
</ul>
<!-- }}} --></section>

<section class="version" id="8.4.2"><!-- {{{ 8.4.2 -->
<h3>Version 8.4.2</h3>
<b><time class='releasedate' datetime='2025-01-02'>2 Jan 2025</time></b>
<ul><li>Core:
<ul>
  <li>Fixed segfault in fibers.</li>
</ul></li>
<li>Top level note without nested component list.</li>
</ul>
<!-- }}} --></section>

<section class="version" id="8.4.1"><!-- {{{ 8.4.1 -->
<h3>Version 8.4.1</h3>
<b><time class='releasedate' datetime='2024-12-05'>5 Dec 2024</time></b>
<ul><li>Core:
<ul>
  <li>Old fix.</li>
</ul></li>
</ul>
<!-- }}} --></section>

<section class="version" id="8.5.0"><!-- {{{ 8.5.0 -->
<h3>Version 8.5.0</h3>
<b><time class='releasedate' datetime='2025-11-20'>20 Nov 2025</time></b>
<ul><li>Core:
<ul><li>Other series.</li></ul></li></ul>
</section>

<section class="version" id="8.4.0RC4"><h3>Version 8.4.0RC4</h3>
<ul><li>Core:<ul><li>RC only.</li></ul></li></ul></section>
"""


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.rel = pc.parse_changelog(HTML)

    def test_only_full_release_versions_collected(self):
        self.assertEqual(sorted(self.rel), ["8.4.1", "8.4.2", "8.4.3", "8.5.0"])

    def test_date_and_sections(self):
        n = self.rel["8.4.3"]
        self.assertEqual(n.date, "2025-01-16")
        self.assertEqual([c for c, _ in n.sections], ["Core", "Standard"])
        core_items = dict(n.sections)["Core"]
        self.assertEqual(len(core_items), 2)
        # 链接文字并入条目、空白折叠
        self.assertIn("GH-1", core_items[0])
        self.assertIn("(crash on exit).", core_items[0])

    def test_nested_list_folds_into_parent_item(self):
        std = dict(self.rel["8.4.3"].sections)["Standard"]
        self.assertEqual(len(std), 1)
        self.assertIn("inner a", std[0])
        self.assertIn("inner b", std[0])

    def test_top_level_item_without_component_goes_general(self):
        n = self.rel["8.4.2"]
        self.assertIn((pc.GENERAL, ["Top level note without nested component list."]),
                      n.sections)

    def test_security_counting(self):
        n = self.rel["8.4.3"]
        self.assertEqual(n.security_count, 1)
        self.assertEqual(n.item_count, 3)
        self.assertTrue(pc.is_security("Fixed cve-2024-11235"))
        self.assertTrue(pc.is_security("Fixed GHSA-w8hw-w9fx-j79w (bailout)."))
        self.assertFalse(pc.is_security("Fixed bug GH-1"))

    def test_garbage_html_returns_empty(self):
        self.assertEqual(pc.parse_changelog("<html><body>nope</body></html>"), {})
        self.assertEqual(pc.parse_changelog(""), {})


class SelectTest(unittest.TestCase):
    def setUp(self):
        self.rel = pc.parse_changelog(HTML)

    def versions(self, installed, latest, series="8.4", **kw):
        return [n.version for n in pc.select_notes(self.rel, series, installed, latest, **kw)]

    def test_upgrade_range_excludes_installed_includes_latest(self):
        self.assertEqual(self.versions("8.4.1", "8.4.3"), ["8.4.3", "8.4.2"])

    def test_no_installed_returns_latest_only(self):
        self.assertEqual(self.versions(None, "8.4.3"), ["8.4.3"])

    def test_already_latest_shows_current_notes(self):
        self.assertEqual(self.versions("8.4.3", "8.4.3"), ["8.4.3"])
        self.assertEqual(self.versions("8.4.9", "8.4.3"), ["8.4.3"])

    def test_other_series_and_unreleased_filtered(self):
        self.assertEqual(self.versions("8.4.1", "8.4.2"), ["8.4.2"])
        self.assertEqual(self.versions(None, "8.5.0", series="8.5"), ["8.5.0"])

    def test_limit_keeps_newest(self):
        self.assertEqual(self.versions("8.4.0", "8.4.3", max_versions=2), ["8.4.3", "8.4.2"])

    def test_uncomparable_installed_falls_back_to_latest(self):
        self.assertEqual(self.versions("8.4.x", "8.4.3"), ["8.4.3"])

    def test_packaging_suffix_is_ignored(self):
        """候选版本号可能带发行后缀（8.4.3-1），官方日志只有 8.4.3。"""
        self.assertEqual(self.versions("8.4.1", "8.4.3-1"), ["8.4.3", "8.4.2"])
        self.assertEqual(self.versions("8.4.3", "8.4.3-1"), ["8.4.3"])
        self.assertEqual(pc.core_version("8.4.3-1"), "8.4.3")
        self.assertIsNone(pc.core_version(""))
        self.assertTrue(pc.changelog_url("8.4.3-1").endswith("ChangeLog-8.php#8.4.3"))

    def test_latest_in_series(self):
        self.assertEqual(pc.latest_in_series(self.rel, "8.4"), "8.4.3")
        self.assertIsNone(pc.latest_in_series(self.rel, "7.4"))


class SummaryAndViewTest(unittest.TestCase):
    def setUp(self):
        rel = pc.parse_changelog(HTML)
        self.notes = pc.select_notes(rel, "8.4", "8.4.1", "8.4.3")

    def test_summarize(self):
        info = pc.summarize(self.notes)
        self.assertEqual(info["versions"], 2)
        self.assertEqual(info["items"], 5)
        self.assertEqual(info["security"], 1)
        self.assertEqual(info["components"][0], "Core")

    def test_view_lines_structure(self):
        lines = pc.view_lines(self.notes)
        self.assertEqual(lines[0][0], pc.LINE_VERSION)
        self.assertIn("PHP 8.4.3", lines[0][1])
        self.assertIn("2025-01-16", lines[0][1])
        kinds = [k for k, _ in lines]
        self.assertIn(pc.LINE_COMPONENT, kinds)
        self.assertEqual(kinds.count(pc.LINE_SECURITY), 1)

    def test_notes_to_dict_contract(self):
        d = pc.notes_to_dict(self.notes[0])
        self.assertEqual(set(d), {"version", "date", "items", "security", "sections", "url"})
        self.assertTrue(d["url"].endswith("ChangeLog-8.php#8.4.3"))


class FetchTest(unittest.TestCase):
    def setUp(self):
        pc.clear_cache()
        self.addCleanup(pc.clear_cache)

    def test_fetch_is_cached(self):
        with mock.patch.object(pc, "http_get", return_value=HTML.encode()) as get:
            a = pc.fetch_major(8)
            b = pc.fetch_major(8)
        self.assertIs(a, b)
        self.assertEqual(get.call_count, 1)

    def test_unparseable_page_raises_not_empty(self):
        """解析出 0 个版本必须报错：不能把「页面改版」误报成「没有更新」。"""
        with mock.patch.object(pc, "http_get", return_value=b"<html></html>"):
            with self.assertRaises(RuntimeError):
                pc.fetch_major(8)

    def test_network_error_propagates_and_is_not_cached(self):
        with mock.patch.object(pc, "http_get", side_effect=OSError("down")):
            with self.assertRaises(OSError):
                pc.fetch_major(8)
        with mock.patch.object(pc, "http_get", return_value=HTML.encode()):
            self.assertIn("8.4.3", pc.fetch_major(8))

    def test_notes_for_upgrade_rejects_bad_series(self):
        with self.assertRaises(ValueError):
            pc.notes_for_upgrade("abc", None, "1.0.0")


class CliTest(unittest.TestCase):
    def setUp(self):
        pc.clear_cache()
        self.addCleanup(pc.clear_cache)
        p = mock.patch.object(pc, "http_get", return_value=HTML.encode())
        p.start()
        self.addCleanup(p.stop)

    def run_cli(self, argv):
        ns = cli.build_parser().parse_args(argv)
        result = cli.Result()
        ns.func(ns, result)
        return ns, result

    def test_command_id(self):
        ns = cli.build_parser().parse_args(["php", "changelog", "--series", "8.4"])
        self.assertEqual(ns.command, "php.changelog")

    def test_upgrade_range(self):
        _, res = self.run_cli(["php", "changelog", "--series", "8.4", "--from", "8.4.1"])
        self.assertTrue(res.ok)
        self.assertEqual(res.data["to"], "8.4.3")
        self.assertEqual(res.data["versions"], 2)
        self.assertEqual([r["version"] for r in res.data["releases"]], ["8.4.3", "8.4.2"])

    def test_explicit_to_and_default_latest(self):
        _, res = self.run_cli(["php", "changelog", "--series", "8.4", "--to", "8.4.2"])
        self.assertEqual([r["version"] for r in res.data["releases"]], ["8.4.2"])

    def test_bad_series_and_unknown_version_fail(self):
        _, res = self.run_cli(["php", "changelog", "--series", "84"])
        self.assertFalse(res.ok)
        _, res = self.run_cli(["php", "changelog", "--series", "8.4", "--to", "8.4.99"])
        self.assertFalse(res.ok)
        self.assertIn("8.4.3", res.data["available"])

    def test_network_failure_reports_url(self):
        pc.clear_cache()
        with mock.patch.object(pc, "http_get", side_effect=OSError("down")):
            _, res = self.run_cli(["php", "changelog", "--series", "8.4"])
        self.assertFalse(res.ok)
        self.assertIn("ChangeLog-8.php", res.data["url"])


if __name__ == "__main__":
    unittest.main()
