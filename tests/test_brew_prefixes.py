# -*- coding: utf-8 -*-
"""Homebrew 前缀探测在同一进程内复用结果。"""
import os
import unittest
from unittest import mock

from core import config


class BrewPrefixCacheTest(unittest.TestCase):
    def setUp(self):
        config.clear_brew_prefix_cache()
        self.addCleanup(config.clear_brew_prefix_cache)

    def test_second_call_does_not_restat(self):
        if config.IS_WIN:
            self.skipTest("Windows 没有 Homebrew 前缀")
        with mock.patch("core.config.os.path.isdir", return_value=True) as isdir:
            first = config.brew_prefixes()
            calls = isdir.call_count
            second = config.brew_prefixes()
        self.assertEqual(first, second)
        self.assertGreater(calls, 0)
        self.assertEqual(isdir.call_count, calls)
        self.assertTrue(first)
