# -*- coding: utf-8 -*-
"""CLI 公共基础设施：Result、公共参数、schema 自描述、通用查找与格式化。"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field

from core import modules
from core.config import Config

# schema 只装配 argparse，不必在 import 时拉起全部 manager。
# 名字仍挂在本模块上，测试可以 patch.object(cli_app.common, "VhostManager", ...)。
_LAZY_ATTRS = {
    "MysqlManager": ("core.mysql_manager", "MysqlManager"),
    "NginxManager": ("core.nginx_manager", "NginxManager"),
    "PhpManager": ("core.php_manager", "PhpManager"),
    "RedisManager": ("core.redis_manager", "RedisManager"),
    "ServiceGroup": ("core.service_group", "ServiceGroup"),
    "VhostManager": ("core.vhost_manager", "VhostManager"),
}


def _lazy(name: str):
    cached = globals().get(name)
    if cached is not None:
        return cached
    spec = _LAZY_ATTRS.get(name)
    if spec is None:
        raise AttributeError(name)
    import importlib
    obj = getattr(importlib.import_module(spec[0]), spec[1])
    globals()[name] = obj
    return obj


def __getattr__(name: str):
    if name in _LAZY_ATTRS:
        return _lazy(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

COMMON = argparse.ArgumentParser(add_help=False)
COMMON.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                    help="以 JSON 输出（stdout 只有一个 JSON 文档，供程序解析）")
COMMON.add_argument("--lang", metavar="CODE", default=argparse.SUPPRESS,
                    help="输出语言（内置 en / zh_CN / zh_TW / ja / ko 或已安装语言包），默认取配置")
COMMON.add_argument("--quiet", "-q", action="store_true", default=argparse.SUPPRESS,
                    help="安静模式（仅输出错误）")
COMMON.add_argument("--debug", action="store_true", default=argparse.SUPPRESS,
                    help="出错时打印完整堆栈")

_ROOT_PARSER: argparse.ArgumentParser | None = None


def set_root_parser(parser: argparse.ArgumentParser | None) -> None:
    global _ROOT_PARSER
    _ROOT_PARSER = parser


def get_root_parser() -> argparse.ArgumentParser | None:
    return _ROOT_PARSER


def _leaf(parent, name, func, command, help_text, **kwargs):
    p = parent.add_parser(name, help=help_text, parents=[COMMON], **kwargs)
    p.set_defaults(func=func, command=command)
    return p


def new_config() -> Config:
    return Config()


def new_vhost_manager(cfg: Config) -> VhostManager:
    return _lazy("VhostManager")(cfg)


def human_size(size: int) -> str:
    """文件体积的可读形式（列表展示用）。"""
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def read_stdin_secret(enabled: bool) -> str:
    """开启 ``--*-stdin`` 时从 stdin 读取一行敏感值（去末尾换行，保留内部字符）。"""
    if not enabled:
        return ""
    return sys.stdin.readline().rstrip("\r\n")


@dataclass
class Result:
    """命令结果：统一的 JSON / 文本输出与退出码来源。"""

    ok: bool = True
    data: dict = field(default_factory=dict)
    lines: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    code: int = 0

    def say(self, text="") -> "Result":
        self.lines.append(str(text))
        return self

    def note(self, text: str) -> "Result":
        self.notes.append(str(text))
        return self

    def fail(self, message: str, **data) -> "Result":
        self.ok = False
        if data:
            self.data.update(data)
        self.data["error"] = message
        self.say("失败：" + message)
        return self


def _flag(args, name: str, default=False):
    """读取全局开关（父解析器用 SUPPRESS 默认值，故需 getattr）。"""
    return getattr(args, name, default)


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def _php_manager(cfg, refresh: bool = True, fast: bool = True) -> PhpManager:
    pm = _lazy("PhpManager")(cfg)
    pm.scan_versions()
    if refresh:
        pm.resolve(refresh_status=True, fast=fast)
    return pm


def _php_dict(v) -> dict:
    return {
        "name": v.name,
        "display": v.display,
        "port": v.port,
        "running": bool(v.running),
        "pid": v.pid,
        "dir": v.dir,
        "cgi": v.cgi,
        "ini": v.ini,
        "error": v.error,
        "backend": getattr(v, "backend", "cgi") or "cgi",
        "socket": getattr(v, "socket", "") or "",
    }


def _pick_php(pm: PhpManager, name: str, r: Result):
    """按版本名（php82 / 8.2 / 82）挑选版本；不唯一或未找到时写入失败信息并返回 None。"""
    key = (name or "").strip().lower()
    if not key:
        r.fail("请指定 PHP 版本名", available=[v.name for v in pm.versions])
        return None
    exact = [v for v in pm.versions if v.name.lower() == key]
    if len(exact) == 1:
        return exact[0]
    short = key.lstrip("php").replace(".", "")
    loose = [v for v in pm.versions
             if key in v.name.lower()
             or v.display.lower().startswith(key.lstrip("php"))
             or (short and v.name.lower().lstrip("php") == short)]
    if len(loose) == 1:
        return loose[0]
    if not loose:
        r.fail("未找到 PHP 版本：" + name, available=[v.name for v in pm.versions])
        return None
    r.fail("PHP 版本名不唯一：" + name, matched=[v.name for v in loose])
    return None


def _nginx(cfg=None) -> NginxManager:
    return _lazy("NginxManager")(cfg)


def _nginx_dict(ng: NginxManager, with_version: bool = True) -> dict:
    running, pids = ng.get_status()
    layout = ng.layout.as_dict() if hasattr(ng, "layout") else {}
    return {
        "running": running,
        "pids": pids,
        "exe": ng.exe,
        "exists": os.path.exists(ng.exe),
        "prefix": ng.prefix,
        "mode": ng.mode,
        "conf_dir": ng.conf_dir,
        "main_conf": ng.main_conf,
        "vhost_dir": ng.vhost_dir,
        "enabled_dir": getattr(ng, "enabled_dir", "") or "",
        "layout": layout,
        "logs_dir": ng.logs_dir,
        "version": ng.get_version() if (with_version and os.path.exists(ng.exe)) else "",
    }


def _redis_dict(inst, mgr: RedisManager | None = None) -> dict:
    mgr = mgr or _lazy("RedisManager")()
    running, pids = mgr.get_status(inst)
    return {
        "name": inst.name,
        "dir": inst.dir,
        "port": inst.port,
        "running": running,
        "pids": pids,
        "conf": inst.conf,
        "cli": inst.cli,
        "version": mgr.get_version(inst),
    }


def _mysql_dict(inst, mgr: MysqlManager | None = None) -> dict:
    """实例 → JSON 契约；复用已构造的 manager 可避免重复探测实例列表。"""
    mgr = mgr or _lazy("MysqlManager")()
    running, pids = mgr.get_status(inst)
    return {
        "name": inst.name,
        "dir": inst.dir,
        "port": inst.port,
        "running": running,
        "pids": pids,
        "conf": inst.conf,
        "datadir": inst.datadir,
        "version": mgr.detect_version(inst),
        "mode": inst.mode,
        "service": inst.service,
        "service_state": inst.service_state,
        "start_type": inst.start_type,
    }


def _pick(instances, name: str, r: Result, kind: str):
    if not instances:
        r.fail(f"未发现任何 {kind} 实例")
        return None
    if not name:
        return instances[0]
    key = name.strip().lower()
    exact = [i for i in instances if i.name.lower() == key]
    if len(exact) == 1:
        return exact[0]
    loose = [i for i in instances if key in i.name.lower()]
    if len(loose) == 1:
        return loose[0]
    if not loose:
        r.fail(f"未找到 {kind} 实例：" + name,
               available=[i.name for i in instances])
        return None
    r.fail(f"{kind} 实例名不唯一：" + name, matched=[i.name for i in loose])
    return None


def _site_dict(e) -> dict:
    return {
        "server_name": e.server_name,
        "file": e.file,
        "file_rel": e.file_rel,
        "root": e.root,
        "port": e.port,
        "php_version": e.php_version,
        "disabled": bool(e.disabled),
        "note": e.note,
        "url": _lazy("VhostManager").site_url(e),
    }


def _pick_site(vm: VhostManager, target: str, r: Result):
    """按配置文件名 / 路径 / 域名定位站点。"""
    entries = vm.scan(include_disabled=True)
    key = (target or "").strip()
    if not key:
        r.fail("请指定站点（配置文件名 / 路径 / 域名）")
        return None
    if os.path.isabs(key) or key.endswith(".conf") or key.endswith(".disabled"):
        for e in entries:
            if os.path.normcase(os.path.abspath(e.file)) == os.path.normcase(os.path.abspath(key)):
                return e
        for e in entries:
            if os.path.basename(e.file) == os.path.basename(key):
                return e
        r.fail("未找到该配置文件：" + key, vhost_dir=vm.vhost_dir)
        return None
    hits = [e for e in entries if key.lower() in e.server_name.lower().split()]
    if not hits:
        hits = [e for e in entries if key.lower() in e.server_name.lower()]
    if not hits:
        hits = [e for e in entries
                if os.path.splitext(os.path.basename(e.file))[0].lower() == key.lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        r.fail("未找到匹配站点：" + key)
        return None
    r.fail("匹配到多个站点，请用配置文件名精确指定", matched=[e.file for e in hits])
    return None


def _tail(path: str, lines: int) -> str:
    """读取文件尾部 N 行（最多回溯 256KB，避免大日志卡死）。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            chunk = min(size, 256 * 1024)
            f.seek(size - chunk)
            data = f.read().decode("utf-8", "replace")
    except OSError as e:
        return f"（读取失败：{e}）"
    rows = data.splitlines()
    return "\n".join(rows[-lines:]) if lines > 0 else "\n".join(rows)


def _test_output_ok(output: str) -> bool:
    low = (output or "").lower()
    return "successful" in low and "failed" not in low


def _service_group(cfg: Config) -> ServiceGroup:
    """按模块开关实例化服务编排（与 main.py 的开机自启逻辑一致）。"""
    redis_mgr = (_lazy("RedisManager")(config=cfg)
                 if modules.is_enabled("redis", cfg) else None)
    mysql_mgr = (_lazy("MysqlManager")(config=cfg)
                 if modules.is_enabled("mysql", cfg) else None)
    return _lazy("ServiceGroup")(
        _lazy("PhpManager")(cfg), _lazy("NginxManager")(cfg), redis_mgr, mysql_mgr)


def _php_target(a, r: Result):
    cfg = Config()
    pm = _php_manager(cfg, refresh=True, fast=True)
    v = _pick_php(pm, a.name, r)
    return pm, v


def _describe_parser(parser: argparse.ArgumentParser) -> dict:
    """把 argparse 结构转成自描述字典（供 AI 读取命令契约）。"""
    desc = {"help": (parser.description or "").strip(), "options": [], "subcommands": {}}
    for act in parser._actions:  # noqa: SLF001 —— 仅读取结构
        if act.dest == "help":
            continue
        if isinstance(act, argparse._SubParsersAction):  # noqa: SLF001
            for name, sub in act.choices.items():
                desc["subcommands"][name] = _describe_parser(sub)
            continue
        item = {
            "dest": act.dest,
            "positional": not act.option_strings,
            "flags": list(act.option_strings),
            "required": bool(act.required),
            "help": (act.help or "").strip(),
        }
        if act.choices:
            item["choices"] = sorted(str(c) for c in act.choices)
        if act.default not in (None, argparse.SUPPRESS, True, False, ""):
            item["default"] = act.default
        desc["options"].append(item)
    return desc

