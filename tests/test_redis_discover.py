# -*- coding: utf-8 -*-
"""Redis 实例发现：WNRP / Homebrew 之外，Linux 还要认出⬇发行版 redis-server。"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from core.config import IS_WIN
from core import redis_manager as rm


@unittest.skipIf(IS_WIN, "发行版 redis-server 发现仅 posix")
class SystemRedisDiscoverTest(unittest.TestCase):
    def test_discovers_path_redis_when_no_wnrp_instance(self):
        with tempfile.TemporaryDirectory() as root:
            mgr = rm.RedisManager(root=root)
            names = [i.name for i in mgr.instances]
            servers = [i.server for i in mgr.instances]
        if os.path.isfile("/usr/bin/redis-server") or os.path.isfile("/usr/sbin/redis-server"):
            self.assertIn("redis", names)
            self.assertTrue(any(s.endswith("redis-server") for s in servers))
            inst = next(i for i in mgr.instances if i.name == "redis")
            if os.path.isdir("/etc/redis"):
                self.assertEqual(inst.conf, "/etc/redis/redis.conf")
        else:
            # 空 WNRP 根仍可能发现 Homebrew redis keg；PATH 上的 redis-server
            # 也会被 _system_posix_instance 认出来。只有两边都没有时才应为空。
            which = shutil.which("redis-server")
            if mgr.instances:
                self.assertTrue(all(i.server for i in mgr.instances))
            else:
                self.assertFalse(which)
                self.assertEqual(mgr.instances, [])

    def test_skips_system_redis_when_binary_missing(self):
        real_isfile = os.path.isfile

        def no_redis_bin(path):
            if str(path).endswith("redis-server"):
                return False
            return real_isfile(path)

        with mock.patch.object(rm.shutil, "which", return_value=None), \
                mock.patch("os.path.isfile", side_effect=no_redis_bin), \
                mock.patch("os.access", return_value=False):
            mgr = rm.RedisManager.__new__(rm.RedisManager)
            self.assertIsNone(mgr._system_posix_instance(set()))

    def test_start_explains_unreadable_conf(self):
        from core import i18n as _i18n
        lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(lambda: _i18n.set_language(lang))
        inst = rm.RedisInstance(
            name="redis", dir="/usr/bin", server="/usr/bin/redis-server",
            cli="/usr/bin/redis-cli", conf="/etc/redis/redis.conf", port=6379)
        mgr = rm.RedisManager.__new__(rm.RedisManager)
        mgr.config = None
        with mock.patch.object(mgr, "_systemd_unit", return_value=None), \
                mock.patch("os.path.exists", return_value=True), \
                mock.patch("core.access_hint.file_readable", return_value=False):
            msg = mgr.start(inst)
        self.assertIn("/etc/redis/redis.conf", msg)
        self.assertIn("不能读取", msg)
