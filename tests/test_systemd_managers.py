# -*- coding: utf-8 -*-
"""四个 manager 在 systemd 后端下委托生命周期，调用方无需改动（ADR 30）。"""
import unittest
from unittest import mock

from core import mysql_manager, nginx_manager, php_manager, redis_manager
from tests.fakes import FakeConfig


class FakeUnit:
    def __init__(self, name="nginx.service"):
        self.name = name
        self.calls = []

    def _record(self, action):
        self.calls.append(action)
        return f"systemd {action} {self.name}"

    def status(self):
        self.calls.append("status")
        return True, [4321]

    def start(self): return self._record("start")
    def stop(self): return self._record("stop")
    def reload(self): return self._record("reload")


class DelegationTest(unittest.TestCase):
    def setUp(self):
        self.cfg = FakeConfig()
        self.unit = FakeUnit()
        # 用非 Windows 分支（systemd 只在 Linux 生效）
        self.patchers = [mock.patch.object(mod, "IS_WIN", False)
                         for mod in (nginx_manager,)]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)

    def test_nginx_manager_delegates_all_lifecycle(self):
        with mock.patch.object(nginx_manager.NginxManager, "_systemd_unit",
                               return_value=self.unit):
            mgr = nginx_manager.NginxManager(self.cfg)
            self.assertEqual(mgr.get_status(), (True, [4321]))
            self.assertIn("systemd start", mgr.start())
            self.assertIn("systemd stop", mgr.stop())
            self.assertIn("systemd reload", mgr.reload())
        self.assertEqual(self.unit.calls, ["status", "start", "stop", "reload"])

    def test_php_manager_delegates_get_status_start_stop(self):
        v = php_manager.PhpVersion(name="php82", display="8.2.4",
                                   dir="/opt/php82", cgi="/opt/php82/bin/php-cgi",
                                   ini="", port=9082)
        with mock.patch.object(php_manager.PhpManager, "_systemd_unit",
                               return_value=self.unit):
            mgr = php_manager.PhpManager(self.cfg)
            self.assertEqual(mgr.get_status(v), (True, 4321))
            self.assertTrue(v.running)
            self.assertIn("systemd start", mgr.start(v))
            self.assertIn("systemd stop", mgr.stop(v))
        self.assertEqual(self.unit.calls, ["status", "start", "stop"])

    def test_redis_manager_delegates_status_start_stop(self):
        inst = redis_manager.RedisInstance(
            name="redis", dir="/var/lib/redis", server="/usr/bin/redis-server",
            cli="/usr/bin/redis-cli", conf="/etc/redis/redis.conf", port=6379)
        with mock.patch.object(redis_manager.RedisManager, "_systemd_unit",
                               return_value=self.unit):
            mgr = redis_manager.RedisManager(config=self.cfg)
            self.assertEqual(mgr.get_status(inst), (True, [4321]))
            self.assertIn("systemd start", mgr.start(inst))
            self.assertIn("systemd stop", mgr.stop(inst))

    def test_mysql_manager_delegates_status_start_stop(self):
        inst = mysql_manager.MysqlInstance(
            name="mysql", dir="/var/lib/mysql", server="/usr/sbin/mysqld",
            cli="/usr/bin/mysql", admin="/usr/bin/mysqladmin",
            conf="/etc/mysql/my.cnf", port=3306)
        with mock.patch.object(mysql_manager.MysqlManager, "_systemd_unit",
                               return_value=self.unit):
            mgr = mysql_manager.MysqlManager(config=self.cfg)
            self.assertEqual(mgr.get_status(inst), (True, [4321]))
            self.assertIn("systemd start", mgr.start(inst))
            self.assertIn("systemd stop", mgr.stop(inst))

    def test_no_unit_keeps_native_path(self):
        """没有 systemd 单元时不得改变原来的进程直管路径。"""
        mgr = nginx_manager.NginxManager(self.cfg)
        with mock.patch.object(mgr, "_systemd_unit", return_value=None) as unit, \
                mock.patch.object(nginx_manager.pu, "cmdline_matches_pids",
                                  return_value={}), \
                mock.patch.object(nginx_manager.pu, "get_process_snapshot",
                                  return_value=set()):
            mgr.get_status()
            unit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
