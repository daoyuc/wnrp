# -*- coding: utf-8 -*-
"""macOS 启动器与双架构 vendor 契约。

不真跑 build_macos（需要 macOS + dmg 工具），只校验 launcher / 入口选择逻辑，
以及 build.py 里「构建时注入小版本、并补齐另一 CPU 的 wheel」是否仍然存在。
"""
import importlib.util
import os
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_build():
    path = os.path.join(ROOT, "packaging", "build.py")
    spec = importlib.util.spec_from_file_location("wnrp_build", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_main():
    path = os.path.join(ROOT, "main.py")
    spec = importlib.util.spec_from_file_location("wnrp_main_vendor", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.mod = _load_build()

    def test_pytag_is_injected_at_build_time(self):
        script = self.mod.LAUNCHER.format(py="3.13")
        self.assertIn('PYTAG="3.13"', script)

    def test_first_round_requires_matching_abi(self):
        script = self.mod.LAUNCHER.format(py="3.13")
        self.assertIn('[ "$ver" = "$PYTAG" ] || continue', script)
        self.assertIn('import sys;print("%d.%d" % sys.version_info[:2])', script)

    def test_first_round_requires_host_cpu(self):
        script = self.mod.LAUNCHER.format(py="3.13")
        self.assertIn('HOSTARCH="$(uname -m', script)
        self.assertIn('[ "$pyarch" = "$HOSTARCH" ] || continue', script)

    def test_launcher_finds_intel_and_apple_silicon_python(self):
        script = self.mod.LAUNCHER.format(py="3.13")
        self.assertIn("/opt/homebrew/opt/python@3.12/bin/python3.12", script)
        self.assertIn("/usr/local/opt/python@3.12/bin/python3.12", script)
        self.assertIn("/usr/local/opt/python@3.13/bin/python3.13", script)

    def test_vendor_dirs_cover_both_mac_cpus(self):
        script = self.mod.LAUNCHER.format(py="3.13")
        self.assertIn("vendor-$HOSTARCH", script)
        self.assertIn("vendor-arm64", script)
        self.assertIn("vendor-x86_64", script)

    def test_second_round_still_starts_app_with_warning(self):
        script = self.mod.LAUNCHER.format(py="3.13")
        self.assertIn("SSH 功能可能不可用", script)
        self.assertEqual(script.count('exec "$cand" "$HERE/main.py" "$@"'), 2)

    def test_build_injects_current_python_tag(self):
        with open(os.path.join(ROOT, "packaging", "build.py"),
                  encoding="utf-8") as f:
            source = f.read()
        self.assertIn("LAUNCHER.format(py=pytag)", source)
        self.assertIn('pytag = f"{sys.version_info.major}.{sys.version_info.minor}"',
                      source)
        self.assertIn("_install_macos_arch_vendors(res_pkg)", source)

    def test_normalize_mac_arch(self):
        self.assertEqual(self.mod.normalize_mac_arch("arm64"), "arm64")
        self.assertEqual(self.mod.normalize_mac_arch("aarch64"), "arm64")
        self.assertEqual(self.mod.normalize_mac_arch("x86_64"), "x86_64")
        self.assertEqual(self.mod.normalize_mac_arch("AMD64"), "x86_64")
        self.assertEqual(self.mod.normalize_mac_arch("ppc"), "")


class SourceLauncherTest(unittest.TestCase):
    def test_phpvm_command_finds_intel_homebrew_python(self):
        with open(os.path.join(ROOT, "phpvm.command"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn("/opt/homebrew/opt/python@3.13/bin/python3.13", script)
        self.assertIn("/usr/local/opt/python@3.13/bin/python3.13", script)
        self.assertIn("/usr/local/bin/python3", script)


class VendorSelectTest(unittest.TestCase):
    def setUp(self):
        self.main = _load_main()

    def _tree(self, *names):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in names:
            os.makedirs(os.path.join(tmp.name, name, "paramiko"))
        return tmp.name

    def test_darwin_prefers_matching_cpu_vendor(self):
        here = self._tree("vendor", "vendor-arm64", "vendor-x86_64")
        with mock.patch.object(self.main.sys, "platform", "darwin"), \
                mock.patch.object(self.main.platform, "machine", return_value="arm64"):
            chosen = self.main._vendor_dir(here)
        self.assertEqual(chosen, os.path.join(here, "vendor-arm64"))

    def test_intel_python_selects_x86_vendor(self):
        here = self._tree("vendor", "vendor-arm64", "vendor-x86_64")
        with mock.patch.object(self.main.sys, "platform", "darwin"), \
                mock.patch.object(self.main.platform, "machine", return_value="x86_64"):
            chosen = self.main._vendor_dir(here)
        self.assertEqual(chosen, os.path.join(here, "vendor-x86_64"))

    def test_falls_back_to_legacy_vendor(self):
        here = self._tree("vendor")
        with mock.patch.object(self.main.sys, "platform", "darwin"), \
                mock.patch.object(self.main.platform, "machine", return_value="x86_64"):
            chosen = self.main._vendor_dir(here)
        self.assertEqual(chosen, os.path.join(here, "vendor"))

    def test_source_tree_without_vendor_returns_empty(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertEqual(self.main._vendor_dir(tmp.name), "")


if __name__ == "__main__":
    unittest.main()
