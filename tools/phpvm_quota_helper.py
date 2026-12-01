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


def main(argv: list[str]) -> None:
    if not argv:
        _fail("缺少子命令：set / clear / show")
    action, rest = argv[0], argv[1:]
    allowed = {"set", "clear", "show"}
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
