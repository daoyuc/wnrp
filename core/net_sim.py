# -*- coding: utf-8 -*-
"""弱网模拟：站点模式的本机 TCP 中继，以及模拟的启停与状态。

站点模式不改系统网络、不需要管理员权限。中继只监听 ``127.0.0.1``，把浏览器
发来的字节原样转到本机 nginx（HTTP 80 / HTTPS 443），因此 ``Host`` 与 TLS
都保持原样。访问地址形如 ``http://<域名>:<模拟端口>/``。

用户态不能丢弃单个 IP 包（那会破坏字节流）。丢包用「按概率把一段数据额外
延迟约一个重传间隔」近似；丢包率较高时，再按较小概率关闭连接以模拟超时。

系统模式的命令生成与恢复在 :mod:`core.net_sim_system`，由本模块在确认后调用。
"""
from __future__ import annotations

import json
import os
import random
import signal
import socket
import subprocess
import sys
import threading
import time

from . import app_paths
from .i18n import t

STATE_NAME = "net_sim.json"
STOP_NAME = "net_sim.stop"

DEFAULT_HTTP_PORT = 18080
DEFAULT_HTTPS_PORT = 18443
DEFAULT_DURATION = 600
MIN_DURATION = 10
MAX_DURATION = 3600

#: 预设。bandwidth_kbps 为千比特每秒；loss_percent 为 0–100。
PRESETS = {
    "cable-fault": {
        "label": "海底光缆故障",
        "bandwidth_kbps": 48,
        "latency_ms": 600,
        "jitter_ms": 200,
        "loss_percent": 25,
    },
    "3g": {
        "label": "3G",
        "bandwidth_kbps": 750,
        "latency_ms": 150,
        "jitter_ms": 40,
        "loss_percent": 2,
    },
    "high-latency": {
        "label": "高延迟",
        "bandwidth_kbps": 8000,
        "latency_ms": 400,
        "jitter_ms": 80,
        "loss_percent": 0,
    },
    "lossy": {
        "label": "高丢包",
        "bandwidth_kbps": 2000,
        "latency_ms": 80,
        "jitter_ms": 20,
        "loss_percent": 15,
    },
}

LOSS_NOTE = "站点模式的丢包是延迟近似，不是真实的 IP 丢包"
_CHILDREN: list = []


def state_path() -> str:
    return os.path.join(app_paths.data_dir(), STATE_NAME)


def stop_path() -> str:
    return os.path.join(app_paths.data_dir(), STOP_NAME)


def list_presets() -> list[dict]:
    out = []
    for key, spec in PRESETS.items():
        item = {"name": key}
        item.update(spec)
        out.append(item)
    return out


def _as_int(value, name: str, lo: int, hi: int) -> tuple[int, str]:
    try:
        if isinstance(value, bool):
            raise ValueError
        num = int(value)
    except (TypeError, ValueError):
        return 0, t("{name} 必须是整数", name=name)
    if num < lo or num > hi:
        return 0, t("{name} 超出范围（{lo}–{hi}）", name=name, lo=lo, hi=hi)
    return num, ""


def resolve_profile(preset: str = "cable-fault", *, bandwidth_kbps=None,
                    latency_ms=None, jitter_ms=None, loss_percent=None,
                    duration=None) -> tuple[dict, str]:
    """把预设与可选覆盖合成一份已校验的配置。失败时第二项是错误说明。"""
    name = (preset or "cable-fault").strip()
    if name != "custom" and name not in PRESETS:
        return {}, t("未知预设：{name}", name=name)
    base = dict(PRESETS.get(name) or PRESETS["cable-fault"])
    raw = {
        "bandwidth_kbps": base["bandwidth_kbps"] if bandwidth_kbps is None else bandwidth_kbps,
        "latency_ms": base["latency_ms"] if latency_ms is None else latency_ms,
        "jitter_ms": base["jitter_ms"] if jitter_ms is None else jitter_ms,
        "loss_percent": base["loss_percent"] if loss_percent is None else loss_percent,
        "duration": DEFAULT_DURATION if duration is None else duration,
    }
    bounds = {
        "bandwidth_kbps": (1, 100000),
        "latency_ms": (0, 5000),
        "jitter_ms": (0, 2000),
        "loss_percent": (0, 100),
        "duration": (MIN_DURATION, MAX_DURATION),
    }
    profile = {"preset": name, "label": base.get("label") or name}
    for key, (lo, hi) in bounds.items():
        num, err = _as_int(raw[key], key, lo, hi)
        if err:
            return {}, err
        profile[key] = num
    return profile, ""


def load_state() -> dict:
    path = state_path()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(data: dict) -> None:
    path = state_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def clear_state() -> None:
    for path in (state_path(), stop_path(), state_path() + ".tmp"):
        try:
            os.remove(path)
        except OSError:
            pass


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        # Windows 的 os.kill(pid, 0) 会 TerminateProcess，不能当存活探测。
        from . import process_utils
        return process_utils.is_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    except SystemError:
        return False
    return True


def _process_command(pid: int) -> str:
    if sys.platform == "win32":
        return ""
    try:
        out = subprocess.check_output(
            ["ps", "-p", str(int(pid)), "-o", "command="],
            stderr=subprocess.DEVNULL, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.decode("utf-8", "replace").strip()


def _owned_process(pid, marker: str) -> bool:
    if not pid_alive(pid):
        return False
    cmd = _process_command(int(pid))
    if cmd and marker not in cmd:
        return False
    return True


def site_domains(config=None) -> list[str]:
    """当前 vhost 的可访问域名（与站点巡检同一来源）。"""
    from .plugins.site_health.probe import sites
    try:
        rows = sites(config)
    except Exception:  # noqa: BLE001 - 扫描失败时仍允许启动中继
        return []
    return [str(row.get("domain") or "") for row in rows if row.get("domain")]


def site_urls(domains: list[str], http_port: int, https_port: int) -> list[str]:
    urls = []
    for domain in domains:
        urls.append(f"http://{domain}:{http_port}/")
        urls.append(f"https://{domain}:{https_port}/")
    return urls


def _ports() -> tuple[int, int, int, int]:
    def _port(name: str, default: int) -> int:
        raw = (os.environ.get(name) or "").strip()
        if not raw:
            return default
        try:
            num = int(raw)
        except ValueError:
            return default
        return num if 1 <= num <= 65535 else default

    return (
        _port("PHPVM_NETSIM_HTTP_PORT", DEFAULT_HTTP_PORT),
        _port("PHPVM_NETSIM_HTTPS_PORT", DEFAULT_HTTPS_PORT),
        _port("PHPVM_NETSIM_UPSTREAM_HTTP", 80),
        _port("PHPVM_NETSIM_UPSTREAM_HTTPS", 443),
    )


def status() -> dict:
    """当前模拟状态。顺带清理已退出的站点进程，并在到期时恢复。"""
    recover_if_needed(startup=False)
    state = load_state()
    if not state:
        return {"active": False, "mode": "", "remaining_sec": 0}
    now = time.time()
    remaining = max(0, int(float(state.get("expires_at") or 0) - now))
    profile = state.get("profile") or {}
    mode = str(state.get("mode") or "")
    active = remaining > 0
    if mode == "sites":
        active = active and _owned_process(state.get("pid"), "core.net_sim")
    domains = list(state.get("domains") or [])
    http_port = int(state.get("http_port") or DEFAULT_HTTP_PORT)
    https_port = int(state.get("https_port") or DEFAULT_HTTPS_PORT)
    return {
        "active": bool(active),
        "mode": mode,
        "preset": profile.get("preset") or "",
        "profile": profile,
        "remaining_sec": remaining if active else 0,
        "expires_at": state.get("expires_at") or 0,
        "pid": state.get("pid") or 0,
        "http_port": http_port,
        "https_port": https_port,
        "domains": domains,
        "urls": site_urls(domains, http_port, https_port) if mode == "sites" else [],
        "loss_note": LOSS_NOTE if mode == "sites" else "",
        "system": state.get("system") or {},
    }


def recover_if_needed(*, startup: bool = False) -> dict:
    """清理残留，或在到期 / 所属进程退出后恢复网络。"""
    state = load_state()
    if not state:
        return {"changed": False}
    mode = str(state.get("mode") or "")
    expired = time.time() >= float(state.get("expires_at") or 0)
    if mode == "sites":
        alive = _owned_process(state.get("pid"), "core.net_sim")
        if expired or not alive:
            if alive and expired:
                _terminate(int(state.get("pid") or 0))
            clear_state()
            return {"changed": True, "action": "cleared"}
        return {"changed": False}
    if mode == "system":
        watch_alive = pid_alive(state.get("watch_pid") or 0)
        if expired or (startup and not watch_alive) or not watch_alive:
            if expired or startup or not watch_alive:
                from . import net_sim_system
                net_sim_system.restore(state)
                clear_state()
                return {"changed": True, "action": "restored"}
    return {"changed": False}


def recover_on_startup() -> None:
    """Gearbox 启动时调用。失败不影响启动。"""
    try:
        recover_if_needed(startup=True)
    except Exception:  # noqa: BLE001
        pass


def _reap(pid: int) -> None:
    """posix 上回收已退出的子进程；Windows 没有 waitpid / WNOHANG。"""
    waitpid = getattr(os, "waitpid", None)
    flag = getattr(os, "WNOHANG", None)
    if waitpid is None or flag is None:
        return
    try:
        waitpid(pid, flag)
    except (OSError, ChildProcessError):
        pass


def _terminate(pid: int) -> None:
    if pid <= 0:
        return
    if sys.platform == "win32":
        from . import process_utils
        process_utils.kill_pid(pid)
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(30):
        if not pid_alive(pid):
            break
        _reap(pid)
        time.sleep(0.1)
    try:
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except OSError:
        pass
    _reap(pid)


def _spawn(module_args: list[str]) -> subprocess.Popen:
    pkg = app_paths.package_dir()
    env = os.environ.copy()
    env["PYTHONPATH"] = pkg + os.pathsep + env.get("PYTHONPATH", "")
    kwargs: dict = {
        "cwd": pkg,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name != "nt":
        kwargs["start_new_session"] = True
    try:
        from .process_utils import no_window_flags
        flags = no_window_flags()
        if flags:
            kwargs["creationflags"] = flags
    except Exception:  # noqa: BLE001
        pass
    proc = subprocess.Popen([sys.executable, "-m", "core.net_sim", *module_args], **kwargs)
    _CHILDREN.append(proc)
    return proc


def _reap_children() -> None:
    for proc in list(_CHILDREN):
        proc.poll()
        if proc.returncode is not None:
            _CHILDREN.remove(proc)


def start(*, mode: str = "sites", preset: str = "cable-fault", duration=None,
          bandwidth_kbps=None, latency_ms=None, jitter_ms=None, loss_percent=None,
          domains=None, dry_run: bool = False, confirm: bool = False,
          config=None) -> dict:
    """启动模拟。返回 ``{"ok": bool, ...}``，失败时带 ``error``。"""
    mode = (mode or "sites").strip().lower()
    if mode not in ("sites", "system"):
        return {"ok": False, "error": t("模式只能是 sites 或 system")}
    profile, err = resolve_profile(
        preset, bandwidth_kbps=bandwidth_kbps, latency_ms=latency_ms,
        jitter_ms=jitter_ms, loss_percent=loss_percent, duration=duration)
    if err:
        return {"ok": False, "error": err}

    recover_if_needed(startup=False)
    current = load_state()
    if current and status().get("active"):
        return {"ok": False, "error": t("已有弱网模拟在运行，请先停止")}

    if mode == "system":
        from . import net_sim_system
        result = net_sim_system.start(profile, dry_run=dry_run, confirm=confirm)
        if not result.get("ok") or result.get("dry_run"):
            return result
        try:
            os.remove(stop_path())
        except OSError:
            pass
        now = time.time()
        state = {
            "mode": "system",
            "pid": os.getpid(),
            "watch_pid": 0,
            "started_at": now,
            "expires_at": now + int(profile["duration"]),
            "profile": profile,
            "system": result.get("applied") or {},
        }
        save_state(state)
        proc = _spawn(["watch"])
        state["watch_pid"] = proc.pid
        save_state(state)
        result["expires_at"] = state["expires_at"]
        result["watch_pid"] = proc.pid
        return result

    known = site_domains(config)
    chosen = known
    if domains:
        wanted = [str(d).strip().lower() for d in domains if str(d).strip()]
        unknown = [d for d in wanted if d not in known]
        if unknown:
            return {"ok": False, "error": t("域名不在当前站点列表中：{name}", name=unknown[0]),
                    "available": known}
        chosen = wanted

    http_port, https_port, up_http, up_https = _ports()
    plan = {
        "ok": True,
        "mode": "sites",
        "profile": profile,
        "domains": chosen,
        "http_port": http_port,
        "https_port": https_port,
        "urls": site_urls(chosen, http_port, https_port),
        "loss_note": LOSS_NOTE,
        "dry_run": bool(dry_run),
    }
    if dry_run:
        return plan

    try:
        os.remove(stop_path())
    except OSError:
        pass
    now = time.time()
    state = {
        "mode": "sites",
        "pid": 0,
        "started_at": now,
        "expires_at": now + int(profile["duration"]),
        "profile": profile,
        "domains": chosen,
        "http_port": http_port,
        "https_port": https_port,
        "upstream_http": up_http,
        "upstream_https": up_https,
    }
    save_state(state)
    proc = _spawn(["serve"])
    state["pid"] = proc.pid
    save_state(state)
    ready = False
    for _ in range(40):
        if proc.poll() is not None:
            break
        if _port_open(http_port):
            ready = True
            break
        time.sleep(0.05)
    if not ready:
        _terminate(proc.pid)
        clear_state()
        return {"ok": False, "error": t("弱网中继启动失败，端口可能已被占用")}
    plan["pid"] = proc.pid
    plan["expires_at"] = state["expires_at"]
    return plan


def _port_open(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.2)
    try:
        return sock.connect_ex(("127.0.0.1", int(port))) == 0
    finally:
        sock.close()


def stop(*, dry_run: bool = False) -> dict:
    state = load_state()
    if not state:
        return {"ok": True, "active": False, "message": t("当前没有弱网模拟")}
    if dry_run:
        return {"ok": True, "dry_run": True, "mode": state.get("mode"),
                "message": t("将停止弱网模拟并恢复网络")}
    mode = str(state.get("mode") or "")
    if mode == "system":
        from . import net_sim_system
        result = net_sim_system.restore(state)
        if state.get("watch_pid"):
            _terminate(int(state.get("watch_pid") or 0))
        clear_state()
        result.setdefault("ok", True)
        result["mode"] = "system"
        return result
    try:
        with open(stop_path(), "w", encoding="ascii") as fh:
            fh.write("1")
    except OSError:
        pass
    pid = int(state.get("pid") or 0)
    if _owned_process(pid, "core.net_sim"):
        _terminate(pid)
    clear_state()
    _reap_children()
    return {"ok": True, "mode": "sites", "active": False}


def restore(*, dry_run: bool = False) -> dict:
    """撤销系统模式写入的规则，并停止站点模式中继。"""
    if dry_run:
        return {"ok": True, "dry_run": True, "message": t("将恢复网络并停止弱网模拟")}
    state = load_state()
    from . import net_sim_system
    result = net_sim_system.restore(state)
    if state.get("mode") == "sites" and state.get("pid"):
        try:
            with open(stop_path(), "w", encoding="ascii") as fh:
                fh.write("1")
        except OSError:
            pass
        pid = int(state.get("pid") or 0)
        if _owned_process(pid, "core.net_sim"):
            _terminate(pid)
    if state.get("watch_pid"):
        _terminate(int(state.get("watch_pid") or 0))
    clear_state()
    result.setdefault("ok", True)
    result["active"] = False
    return result


# --------------------------------------------------------------------------- #
# 中继进程
# --------------------------------------------------------------------------- #
class _Bucket:
    def __init__(self, bytes_per_sec: float):
        self.rate = max(1.0, float(bytes_per_sec))
        # 从 0 开始，避免启动瞬间按一秒配额突发，低带宽时看不出限速
        self.tokens = 0.0
        self.updated = time.monotonic()
        self.lock = threading.Lock()

    def take(self, amount: int) -> None:
        left = max(0, int(amount))
        while left > 0:
            with self.lock:
                now = time.monotonic()
                elapsed = now - self.updated
                self.tokens = min(self.rate, self.tokens + elapsed * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    used = min(left, max(1, int(self.tokens)))
                    self.tokens -= used
                    left -= used
                    if left <= 0:
                        return
            time.sleep(0.005)


def _delay_for(profile: dict, rng: random.Random) -> float:
    latency = int(profile.get("latency_ms") or 0) / 1000.0
    jitter = int(profile.get("jitter_ms") or 0) / 1000.0
    if jitter:
        latency += rng.uniform(-jitter, jitter)
    return max(0.0, latency)


def _pump(src: socket.socket, dst: socket.socket, profile: dict,
          bucket: _Bucket, rng: random.Random, first: bool) -> bool:
    """转发一个方向。返回 False 表示应关闭连接。"""
    if first:
        time.sleep(_delay_for(profile, rng))
    loss = int(profile.get("loss_percent") or 0) / 100.0
    try:
        chunk = src.recv(1024)
    except OSError:
        return False
    if not chunk:
        return False
    if loss and rng.random() < loss:
        time.sleep(0.2)
        if loss >= 0.20 and rng.random() < loss * 0.08:
            return False
    bucket.take(len(chunk))
    try:
        dst.sendall(chunk)
    except OSError:
        return False
    return True


def _handle(client: socket.socket, upstream_port: int, profile: dict,
            down: _Bucket, up: _Bucket) -> None:
    remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    remote.settimeout(30)
    client.settimeout(30)
    try:
        remote.connect(("127.0.0.1", int(upstream_port)))
    except OSError:
        client.close()
        remote.close()
        return
    rng = random.Random()
    stop = threading.Event()

    def loop(src, dst, bucket):
        first = True
        while not stop.is_set():
            if not _pump(src, dst, profile, bucket, rng, first):
                break
            first = False
        stop.set()
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    t1 = threading.Thread(target=loop, args=(client, remote, up), daemon=True)
    t2 = threading.Thread(target=loop, args=(remote, client, down), daemon=True)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    client.close()
    remote.close()


def _serve_one(bind_port: int, upstream_port: int, profile: dict,
               down: _Bucket, up: _Bucket, stop: threading.Event) -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", int(bind_port)))
    server.listen(64)
    server.settimeout(0.4)
    try:
        while not stop.is_set():
            try:
                client, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=_handle, args=(client, upstream_port, profile, down, up),
                daemon=True).start()
    finally:
        server.close()


def serve() -> int:
    state = load_state()
    if not state or state.get("mode") != "sites":
        return 2
    profile = state.get("profile") or {}
    # 千比特每秒 → 字节每秒
    rate = max(1.0, int(profile.get("bandwidth_kbps") or 1) * 1000 / 8)
    down = _Bucket(rate)
    up = _Bucket(rate)
    stop = threading.Event()
    threads = []
    for bind_port, upstream in (
        (int(state.get("http_port") or DEFAULT_HTTP_PORT),
         int(state.get("upstream_http") or 80)),
        (int(state.get("https_port") or DEFAULT_HTTPS_PORT),
         int(state.get("upstream_https") or 443)),
    ):
        th = threading.Thread(
            target=_serve_one,
            args=(bind_port, upstream, profile, down, up, stop),
            daemon=True)
        th.start()
        threads.append(th)
    expires = float(state.get("expires_at") or 0)
    while time.time() < expires:
        if os.path.exists(stop_path()):
            break
        time.sleep(0.2)
    stop.set()
    return 0


def watch_system() -> int:
    """系统模式看护：到期后恢复网络。"""
    state = load_state()
    if not state or state.get("mode") != "system":
        return 2
    expires = float(state.get("expires_at") or 0)
    while time.time() < expires:
        if os.path.exists(stop_path()):
            return 0
        time.sleep(0.4)
    from . import net_sim_system
    net_sim_system.restore(load_state() or state)
    clear_state()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["serve"]:
        return serve()
    if args[:1] == ["watch"]:
        return watch_system()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
