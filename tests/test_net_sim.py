# -*- coding: utf-8 -*-
"""弱网模拟：参数校验、状态、站点中继，以及系统模式的确认与命令计划。"""
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from core import app_paths, net_sim, net_sim_system


class ProfileTest(unittest.TestCase):
    def test_cable_fault_preset(self):
        profile, err = net_sim.resolve_profile("cable-fault")
        self.assertEqual(err, "")
        self.assertEqual(profile["bandwidth_kbps"], 48)
        self.assertEqual(profile["latency_ms"], 600)
        self.assertEqual(profile["loss_percent"], 25)
        self.assertEqual(profile["duration"], 600)

    def test_overrides_and_bounds(self):
        profile, err = net_sim.resolve_profile(
            "3g", bandwidth_kbps=32, duration=120)
        self.assertEqual(err, "")
        self.assertEqual(profile["bandwidth_kbps"], 32)
        self.assertEqual(profile["duration"], 120)
        _p, err = net_sim.resolve_profile("cable-fault", bandwidth_kbps=0)
        self.assertTrue(err)
        _p, err = net_sim.resolve_profile("cable-fault", duration=3601)
        self.assertTrue(err)
        _p, err = net_sim.resolve_profile("no-such")
        self.assertTrue(err)
        _p, err = net_sim.resolve_profile("cable-fault", loss_percent=True)
        self.assertTrue(err)

    def test_presets_include_cable_fault(self):
        names = [item["name"] for item in net_sim.list_presets()]
        self.assertIn("cable-fault", names)
        self.assertIn("lossy", names)


class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(app_paths, "_data_dir", self._tmp.name)
        self._patch.start()

    def tearDown(self):
        net_sim.clear_state()
        self._patch.stop()
        self._tmp.cleanup()

    def test_state_round_trip_and_expiry(self):
        net_sim.save_state({"mode": "sites", "pid": 0, "expires_at": time.time() - 1})
        loaded = net_sim.load_state()
        self.assertEqual(loaded["mode"], "sites")
        result = net_sim.recover_if_needed(startup=False)
        self.assertTrue(result["changed"])
        self.assertEqual(net_sim.load_state(), {})

    def test_status_idle(self):
        data = net_sim.status()
        self.assertFalse(data["active"])


class RelayTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(app_paths, "_data_dir", self._tmp.name)
        self._patch.start()
        self._upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._upstream.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._upstream.bind(("127.0.0.1", 0))
        self._upstream.listen(8)
        self.up_port = self._upstream.getsockname()[1]
        self._stop = threading.Event()
        threading.Thread(target=self._serve_upstream, daemon=True).start()
        self.http_port = self._free_port()
        self.https_port = self._free_port()
        self._env = mock.patch.dict(os.environ, {
            "PHPVM_HOME": self._tmp.name,
            "PHPVM_NETSIM_HTTP_PORT": str(self.http_port),
            "PHPVM_NETSIM_HTTPS_PORT": str(self.https_port),
            "PHPVM_NETSIM_UPSTREAM_HTTP": str(self.up_port),
            "PHPVM_NETSIM_UPSTREAM_HTTPS": str(self.up_port),
        })
        self._env.start()

    def tearDown(self):
        try:
            net_sim.stop()
        except Exception:
            pass
        self._stop.set()
        try:
            self._upstream.close()
        except OSError:
            pass
        self._env.stop()
        self._patch.stop()
        self._tmp.cleanup()

    def _free_port(self) -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return port

    def _serve_upstream(self):
        self._upstream.settimeout(0.3)
        payload = b"N" * 4096
        while not self._stop.is_set():
            try:
                conn, _addr = self._upstream.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.recv(1024)
                conn.sendall(payload)
            except OSError:
                pass
            finally:
                conn.close()

    def _fetch(self, timeout=8.0) -> tuple[bytes, float]:
        started = time.monotonic()
        sock = socket.create_connection(("127.0.0.1", self.http_port), timeout=timeout)
        sock.settimeout(timeout)
        try:
            sock.sendall(b"GET / HTTP/1.0\r\nHost: demo.test\r\n\r\n")
            chunks = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        finally:
            sock.close()
        return b"".join(chunks), time.monotonic() - started

    def test_relay_forwards_and_slow_bandwidth_takes_longer(self):
        with mock.patch.object(net_sim, "site_domains", return_value=["demo.test"]):
            dry = net_sim.start(mode="sites", preset="cable-fault", dry_run=True,
                                duration=30)
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["dry_run"])
        self.assertIn("http://demo.test:%s/" % self.http_port, dry["urls"])
        self.assertFalse(net_sim.status()["active"])

        with mock.patch.object(net_sim, "site_domains", return_value=["demo.test"]):
            started = net_sim.start(
                mode="sites", preset="high-latency", duration=30,
                bandwidth_kbps=100000, latency_ms=0, jitter_ms=0, loss_percent=0)
        self.assertTrue(started.get("ok"), started)
        body, _elapsed = self._fetch()
        self.assertEqual(body, b"N" * 4096)
        net_sim.stop()
        self.assertFalse(net_sim._port_open(self.http_port))

        with mock.patch.object(net_sim, "site_domains", return_value=["demo.test"]):
            slow = net_sim.start(
                mode="sites", preset="cable-fault", duration=30,
                bandwidth_kbps=32, latency_ms=0, jitter_ms=0, loss_percent=0)
        self.assertTrue(slow.get("ok"), slow)
        body, elapsed = self._fetch(timeout=12)
        self.assertEqual(len(body), 4096)
        # 32 Kbit/s ≈ 4000 字节/秒，4 KiB 应明显慢于直连
        self.assertGreater(elapsed, 0.4)
        net_sim.stop()
        self.assertFalse(net_sim.status()["active"])
        self.assertFalse(net_sim._port_open(self.http_port))

    def test_unknown_domain_rejected(self):
        with mock.patch.object(net_sim, "site_domains", return_value=["demo.test"]):
            result = net_sim.start(mode="sites", domains=["other.test"], dry_run=True)
        self.assertFalse(result["ok"])


class SystemPlanTest(unittest.TestCase):
    def test_windows_unsupported(self):
        profile, err = net_sim.resolve_profile("cable-fault")
        self.assertEqual(err, "")
        plan = net_sim_system.plan_commands(profile, platform="win32")
        self.assertFalse(plan["ok"])

    def test_darwin_plan_uses_own_anchor_and_pipe(self):
        profile, _err = net_sim.resolve_profile("cable-fault", duration=60)
        plan = net_sim_system.plan_commands(profile, platform="darwin")
        self.assertTrue(plan["ok"])
        joined = "\n".join(plan["commands"])
        self.assertIn("dnctl pipe 47", joined)
        self.assertIn("phpvm_netsim", joined)
        self.assertIn("48Kbit/s", joined)

    def test_linux_plan_uses_netem(self):
        profile, _err = net_sim.resolve_profile("lossy")
        plan = net_sim_system.plan_commands(profile, platform="linux")
        self.assertTrue(plan["ok"])
        self.assertIn("netem", plan["commands"][0])

    def test_system_start_requires_confirm_and_dry_run_does_not_apply(self):
        profile, _err = net_sim.resolve_profile("cable-fault", duration=60)
        with mock.patch.object(net_sim_system, "apply_darwin") as apply_mac, \
                mock.patch.object(net_sim_system, "apply_linux") as apply_linux, \
                mock.patch.object(net_sim_system.sys, "platform", "darwin"):
            denied = net_sim_system.start(profile, confirm=False, dry_run=False)
            self.assertFalse(denied["ok"])
            self.assertTrue(denied.get("needs_confirm"))
            preview = net_sim_system.start(profile, confirm=False, dry_run=True)
            self.assertTrue(preview["ok"])
            self.assertTrue(preview["dry_run"])
            apply_mac.assert_not_called()
            apply_linux.assert_not_called()

    def test_saved_qdisc_kind(self):
        self.assertEqual(
            net_sim_system.saved_qdisc_kind("qdisc fq_codel 0: root refcnt 2"),
            "fq_codel")

    def test_pid_alive_sees_current_process(self):
        self.assertTrue(net_sim.pid_alive(os.getpid()))
        self.assertFalse(net_sim.pid_alive(0))

    def test_linux_restore_recreates_previous_qdisc(self):
        calls = []

        def fake_run(argv, timeout=15):
            calls.append(list(argv))
            return 0, ""

        with mock.patch.object(net_sim_system, "_run", side_effect=fake_run), \
                mock.patch.object(net_sim_system.os, "geteuid",
                                  return_value=0, create=True):
            result = net_sim_system.restore_linux(
                {"iface": "eth0", "previous_qdisc": "fq_codel"})
        self.assertTrue(result["ok"])
        self.assertEqual(calls[0][:4], ["tc", "qdisc", "del", "dev"])
        self.assertIn("fq_codel", calls[1])


if __name__ == "__main__":
    unittest.main()
