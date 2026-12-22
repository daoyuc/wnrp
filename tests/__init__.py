# -*- coding: utf-8 -*-
"""phpvm 单元测试（仅标准库 unittest，无第三方依赖）。

运行（仓库根目录）：

    python -m unittest discover -s tests -t . -v

覆盖重点：会「写用户文件 / 系统 hosts」的高风险路径 —— vhost 改写、
hosts 写入与移除、ini 写回、建站编排与回滚。全部用临时目录与假 nginx，
不触碰真实的 nginx 配置与系统 hosts。

数据目录同样隔离：本包的导入副作用把 PHPVM_HOME / PHPVM_CONFIG 指向一次性
临时目录（不覆盖显式设置的环境变量），否则 run_log / config.json / 崩溃自愈
状态会被测试直接写进开发者的真实数据目录。
"""
import atexit
import os
import shutil
import tempfile

_DATA_DIR = tempfile.mkdtemp(prefix="phpvm-tests-")
os.environ.setdefault("PHPVM_HOME", _DATA_DIR)
os.environ.setdefault("PHPVM_CONFIG", os.path.join(_DATA_DIR, "config.json"))
# GUI 测试会建主窗口，2600ms 后会 ensure_backgrounds；测试进程里禁止真拉守护进程，
# 否则 start_new_session 的 daemon 会在 unittest 退出后继续占着临时目录（真机泄漏过）。
os.environ.setdefault("PHPVM_FORBID_DAEMON_SPAWN", "1")


def _reap_test_keymouse_daemons() -> None:
    """只结束打开了本测试数据目录 stats.db 的键鼠守护进程，绝不碰生产库。"""
    home = os.path.abspath(os.environ.get("PHPVM_HOME") or _DATA_DIR)
    marker = os.path.join(home, "plugins", "keymouse", "stats.db")
    try:
        import subprocess
        out = subprocess.check_output(
            ["ps", "-axo", "pid=,command="], text=True, timeout=8)
    except Exception:  # noqa: BLE001
        return
    for raw in out.splitlines():
        line = raw.strip()
        if "keymouse/daemon.py" not in line.replace("\\", "/"):
            continue
        try:
            pid = int(line.split(None, 1)[0])
        except (TypeError, ValueError):
            continue
        try:
            lsof = subprocess.check_output(
                ["lsof", "-p", str(pid)], text=True, timeout=8,
                stderr=subprocess.DEVNULL)
        except Exception:  # noqa: BLE001
            continue
        if marker in lsof:
            try:
                os.kill(pid, 15)
            except OSError:
                pass


def _cleanup_test_home() -> None:
    _reap_test_keymouse_daemons()
    shutil.rmtree(_DATA_DIR, ignore_errors=True)


# 注册在 run_log 的 atexit 冲刷之后执行（atexit 为后进先出）
atexit.register(_cleanup_test_home)
