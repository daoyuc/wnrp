#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""phpvm-quota-helper — 极窄的提权助手（ADR 31）。

**只**做一件事：给白名单 systemd unit 设置 / 清除 / 查看 ``CPUQuota`` 与
``MemoryMax`` 两项属性。不读写文件、不执行任意命令、不接受路径参数，
因此可以被 sudoers 安全放行。

安装（运维在 Linux 服务器上自行操作，phpvm 不自动化这一步）::

    install -m 0755 tools/phpvm_quota_helper.py /usr/local/bin/phpvm-quota-helper

    # /etc/sudoers.d/phpvm-quota （用 visudo -cf 检查后再生效）
    Cmnd_Alias PHPVM_QUOTA = /usr/local/bin/phpvm-quota-helper set *, \\
                             /usr/local/bin/phpvm-quota-helper clear *, \\
                             /usr/local/bin/phpvm-quota-helper show *
    deploy ALL=(root) NOPASSWD: PHPVM_QUOTA

phpvm 侧固定用 ``sudo -n`` 调用（非交互，绝不等待密码输入）。
"""
import json
import re
import subprocess
import sys

UNIT_RE = re.compile(r"^[A-Za-z0-9@._-]{1,128}\.(service|scope)$")
CPU_RE = re.compile(r"^(\d{1,4})(?:\.(\d+))?%$")
MEM_RE = re.compile(r"^(\d{1,6})([KMGT])$")


def _fail(message: str) -> None:
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.exit(2)


def _validate_unit(unit: str) -> str:
    if not UNIT_RE.fullmatch(unit or ""):
        _fail("unit 名不合法（只允许字母数字 @ . _ - 加 .service/.scope 后缀）")
    return unit


def _validate_cpu(value: str) -> str:
    m = CPU_RE.fullmatch(value or "")
    if not m:
        _fail("CPU 配额格式不合法（如 50%、150%）")
    number = int(m.group(1))
    if not 1 <= number <= 1000:
        _fail("CPU 配额超出范围（1–1000%）")
    return value


def _validate_mem(value: str) -> str:
    m = MEM_RE.fullmatch(value or "")
    if not m:
        _fail("内存上限格式不合法（如 512M、1G、8T）")
    number = int(m.group(1))
    if number < 1:
        _fail("内存上限必须大于 0")
    return value


def _systemctl(args: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(["systemctl"] + args, capture_output=True, text=True,
                           timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)
    return p.returncode, (p.stdout or p.stderr).strip()


def _flag(name: str, argv: list[str]) -> str:
    """只接受 --name VALUE，未知参数一律拒绝（防止参数注入）。"""
    found = ""
    for i, token in enumerate(argv):
        if token == f"--{name}":
            if found or i + 1 >= len(argv):
                _fail(f"--{name} 只能给一次且必须有值")
            found = argv[i + 1]
    return found


def _validate_docroot(path: str, allowed_root: str) -> str:
    """docroot 必须是 allowed_root 之下的绝对路径，防止探测任意位置。"""
    import os
    if not path or not os.path.isabs(path):
        _fail("docroot 必须是绝对路径")
    real = os.path.realpath(path)
    root = os.path.realpath(allowed_root) if allowed_root else real
    if real != root and not real.startswith(root + os.sep):
        _fail("docroot 不在允许的站点根目录之下")
    return real


def _disk_command(action: str, rest: list[str]) -> None:
    """P2a 只读探测：文件系统类型 / 挂载选项 / 项目配额工具 / 当前用量。

    **不写任何东西**：不 chattr、不 setquota、不改 /etc/projid、不碰 fstab。
    """
    import shutil
    if len(rest) != 2:
        _fail(f"用法：{action} <docroot> <allowed-root>")
    docroot = _validate_docroot(rest[0], rest[1])

    def run(cmd: list[str]) -> tuple[int, str]:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            return p.returncode, (p.stdout or p.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            return -1, str(e)

    # 一次调用取三列（FSTYPE TARGET OPTIONS），避免三次 findmnt 各自的解析歧义
    code, raw = run(["findmnt", "-no", "FSTYPE,TARGET,OPTIONS", docroot])
    cols = raw.split() if code == 0 and raw else []
    fs_type = cols[0] if len(cols) > 0 else ""
    mount_point = cols[1] if len(cols) > 1 else ""
    options = cols[2] if len(cols) > 2 else ""
    xfs = shutil.which("xfs_quota") or ""
    setquota = shutil.which("setquota") or ""

    opts = set(options.split(",")) if options else set()
    prj_on = "prjquota" in opts or "pquota" in opts
    supported = code == 0 and fs_type in ("xfs", "ext4") and prj_on

    if action == "disk-probe":
        result = {
            "ok": True, "docroot": docroot,
            "fs_type": fs_type,
            "mount_point": mount_point,
            "prjquota_enabled": prj_on,
            "xfs_quota": xfs, "setquota": setquota,
            "supported": supported,
            "reason": "" if supported else (
                "未启用 prjquota 挂载选项（需运维改 /etc/fstab 并 remount）"
                if code == 0 else "findmnt 不可用或路径不存在"),
        }
        print(json.dumps(result, ensure_ascii=False))
        sys.exit(0)

    # disk-show：只读用量报表
    if not supported:
        print(json.dumps({"ok": False, "error": "该文件系统不支持 project quota"},
                         ensure_ascii=False))
        sys.exit(1)
    if fs_type == "xfs":
        code, text = run(["xfs_quota", "-x", "-c", "report -p -h", mount_point])
    else:
        code, text = run(["repquota", "-P", "-s", mount_point])
    print(json.dumps({"ok": code == 0, "docroot": docroot,
                      "report": text, "output": "" if code == 0 else text},
                     ensure_ascii=False))
    sys.exit(0 if code == 0 else 1)


def main(argv: list[str]) -> None:
    if not argv:
        _fail("缺少子命令：set / clear / show")
    action, rest = argv[0], argv[1:]
    allowed = {"set", "clear", "show", "disk-probe", "disk-show"}
    if action not in allowed:
        _fail(f"未知子命令：{action}")

    if action == "set":
        if len(rest) < 1:
            _fail("用法：set <unit> [--cpu 50%] [--mem 512M]")
        unit = _validate_unit(rest[0])
        cpu = _validate_cpu(_flag("cpu", rest[1:])) if "--cpu" in rest else ""
        mem = _validate_mem(_flag("mem", rest[1:])) if "--mem" in rest else ""
        if not cpu and not mem:
            _fail("set 至少要给 --cpu 或 --mem 之一")
        props = []
        if cpu:
            props.append(f"CPUQuota={cpu}")
        if mem:
            props.append(f"MemoryMax={mem}")
        code, text = _systemctl(["set-property", unit] + props)
        print(json.dumps({"ok": code == 0, "unit": unit, "props": props,
                          "output": text}, ensure_ascii=False))
        sys.exit(0 if code == 0 else 1)

    if action == "clear":
        if len(rest) != 1:
            _fail("用法：clear <unit>")
        unit = _validate_unit(rest[0])
        code, text = _systemctl(["reset-property", unit, "CPUQuota", "MemoryMax"])
        print(json.dumps({"ok": code == 0, "unit": unit,
                          "output": text}, ensure_ascii=False))
        sys.exit(0 if code == 0 else 1)

    if action in ("disk-probe", "disk-show"):
        _disk_command(action, rest)

    if len(rest) != 1:
        _fail("用法：show <unit>")
    unit = _validate_unit(rest[0])
    code, text = _systemctl(["show", unit, "-p", "CPUQuota", "-p", "MemoryMax",
                             "--value"])
    if code != 0:
        print(json.dumps({"ok": False, "unit": unit, "error": text},
                         ensure_ascii=False))
        sys.exit(1)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    print(json.dumps({"ok": True, "unit": unit,
                      "cpu_quota": lines[0] if lines else "",
                      "memory_max": lines[1] if len(lines) > 1 else "",
                      "output": ""}, ensure_ascii=False))
    sys.exit(0 if code == 0 else 1)


if __name__ == "__main__":
    main(sys.argv[1:])
