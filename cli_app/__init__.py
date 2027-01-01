# -*- coding: utf-8 -*-
"""Gearbox CLI 应用包：按领域装配全部子命令并渲染输出。"""
import argparse
import json
import os
import sys
import time

from . import cmd_ai, cmd_core, cmd_data, cmd_langpack, cmd_php, cmd_plugins, cmd_rss, cmd_ssh, cmd_web
from . import common as c
from .common import COMMON, Result, _describe_parser, _flag


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phpvm",
        description="Gearbox 命令行入口（无 GUI，供脚本 / AI 工具非交互调用）",
        epilog="提示：先执行 `phpvm schema --json` 读取全部命令的自描述契约。",
        parents=[COMMON],
    )
    parser.add_argument("--version", action="store_true", dest="app_version",
                        help="输出版本信息后退出")
    sub = parser.add_subparsers(dest="group", metavar="<group>")

    # 保持严格的注册顺序以维持 schema --json 与 docs/CLI.md 字节级稳定
    cmd_core.register_entry(sub)
    cmd_php.register_php(sub)
    cmd_web.register_nginx_logs(sub)
    cmd_plugins.register_observe(sub)
    cmd_core.register_status(sub)
    cmd_ssh.register(sub)
    cmd_web.register_project(sub)
    cmd_data.register_mail_adminer(sub)
    cmd_web.register_sites(sub)
    cmd_data.register_stores(sub)
    cmd_plugins.register_manage(sub)
    cmd_rss.register(sub)
    cmd_data.register_databases(sub)
    cmd_core.register_services(sub)
    cmd_php.register_tune(sub)
    cmd_core.register_module(sub)
    cmd_ai.register(sub)
    cmd_langpack.register(sub)
    return parser


# 输出与入口
# --------------------------------------------------------------------------- #
#: 步骤标记 → 终端编码放不下时的 ASCII 降级（Windows GBK 控制台下 print 会抛
#: UnicodeEncodeError，例如 `site create` 输出的 ✓ / ✗）
_MARK_FALLBACK = {"✓": "[OK]  ", "✗": "[FAIL]", "●": "*", "○": "o"}


def _stdout_can_encode(text: str) -> bool:
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def _out(text: str) -> None:
    """打印一行；终端编码不支持其中的符号时降级为 ASCII，绝不因编码崩溃。"""
    if _stdout_can_encode(text):
        print(text)
        return
    safe = text
    for mark, fallback in _MARK_FALLBACK.items():
        safe = safe.replace(mark, fallback)
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(safe.encode(enc, "replace").decode(enc, "replace"))


def _render(res: Result, command: str, as_json: bool, quiet: bool) -> None:
    if as_json:
        payload = {"ok": res.ok, "command": command, "data": res.data}
        if res.notes:
            payload["warnings"] = res.notes
        _out(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return
    if quiet:
        if not res.ok:
            for line in res.lines:
                _out(line)
        return
    for note in res.notes:
        _out("提示：" + note)
    for line in res.lines:
        _out(line)
    if not res.lines and res.data:
        _out(json.dumps(res.data, ensure_ascii=False, indent=2, default=str))
    if not res.lines and not res.data:
        _out("完成。")


def main(argv: list | None = None) -> int:
    parser = build_parser()
    c.set_root_parser(parser)
    args = parser.parse_args(argv)

    from core.i18n import set_language

    lang = _flag(args, "lang", None)
    if lang:
        set_language(lang)
    else:
        try:
            set_language(c.new_config().get_lang())
        except Exception:  # noqa: BLE001 —— 语言探测失败不影响 CLI
            set_language("zh_CN")

    as_json = _flag(args, "json", False)
    quiet = _flag(args, "quiet", False)
    debug = _flag(args, "debug", False)

    if getattr(args, "app_version", False):
        res = Result()
        cmd_core.cmd_version(args, res)
        _render(res, "version", as_json, quiet)
        return 0 if res.ok else 1

    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 2

    try:
        from core.net_sim import recover_on_startup
        recover_on_startup()
    except Exception:  # noqa: BLE001 - 恢复失败不影响本次命令
        pass

    res = Result()
    command = getattr(args, "command", args.group or "")
    started = time.time()
    try:
        func(args, res)
    except KeyboardInterrupt:
        res.ok = False
        res.code = 130
        res.data["error"] = "已中断"
        res.say("已中断")
    except Exception as e:  # noqa: BLE001 —— CLI 兜底：转成 ok=false 而非抛栈
        res.ok = False
        res.data["error"] = f"{type(e).__name__}: {e}"
        res.say(f"失败：{type(e).__name__}: {e}")
        if debug:
            import traceback
            traceback.print_exc()
    res.data.setdefault("elapsed_ms", int((time.time() - started) * 1000))
    try:
        _render(res, command, as_json, quiet)
    except BrokenPipeError:
        # 输出被 `| head` 之类的下游截断：静默收尾，不把栈抛给调用方
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 0 if res.ok else 1
    return res.code or (0 if res.ok else 1)

