#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""phpvm 命令行入口（无 GUI，供脚本 / AI 工具非交互调用）。

设计约定（面向 AI 调用）
------------------------
1. **无界面依赖**：只 import ``core/*`` 与 ``cli_app/*``，绝不 import ``ui/*``（含 tkinter），
   因此可在 SSH / CI / 无桌面环境的机器上运行。
2. **完全非交互**：任何命令都不弹窗、不等待输入。需要提权的操作（写 hosts）
   只有显式 ``--hosts`` 才会触发，且会弹出系统授权框（macOS osascript / Win UAC）。
3. **机器可读**：加 ``--json`` 时 stdout **只**输出一个 JSON 文档：
   ``{"ok": bool, "command": "<group>.<action>", "data": {...}, "warnings": [...]}``
   字段名与枚举值一律英文（稳定契约），说明性文本按当前语言输出。
4. **退出码**：0 成功 / 1 业务失败（``ok=false``）/ 2 参数用法错误 / 130 被中断。
5. **安全默认**：写操作支持 ``--dry-run``（只报告将做什么）；删除类需 ``--yes``，
   Redis 高危命令需 ``--force``；所有改动前自动备份 ``.bak``。
6. **自描述**：``python3 cli.py schema`` 输出全部命令 / 参数 / 示例的机器可读契约，
   AI 可先读 schema 再决定调用（推荐 ``schema --json``）。
7. **第三方依赖可选**：SSH 连接和 RSS 解析分别延迟导入 ``paramiko`` 和 ``feedparser``，
   未安装不影响其他功能。密码 / 私钥口令只从 stdin 读（``--password-stdin`` /
   ``--passphrase-stdin``），绝不进命令行。

命令实现按领域拆分在 ``cli_app/`` 中，本文件仅作为薄入口与对外门面。
"""
import os
import platform
import sys

# 保证无论从哪个目录启动都能正确导入 core / cli_app 包
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)


def _vendor_dir(here: str) -> str:
    if sys.platform == "darwin":
        machine = platform.machine().lower()
        arch = ("arm64" if machine in ("arm64", "aarch64")
                else "x86_64" if machine in ("x86_64", "amd64") else "")
        if arch:
            specific = os.path.join(here, "vendor-" + arch)
            if os.path.isdir(os.path.join(specific, "paramiko")):
                return specific
    generic = os.path.join(here, "vendor")
    return generic if os.path.isdir(generic) else ""


_VENDOR = _vendor_dir(_HERE)
if _VENDOR:
    sys.path.insert(0, _VENDOR)

from cli_app import Result, _describe_parser, build_parser, main  # noqa: E402

__all__ = ["Result", "_describe_parser", "build_parser", "main"]


if __name__ == "__main__":
    sys.exit(main())
