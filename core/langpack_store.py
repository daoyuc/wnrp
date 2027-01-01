# -*- coding: utf-8 -*-
"""已安装语言包的本地存储与只读加载（不依赖 i18n / 网络，供两侧共用）。

依赖方向：``core.i18n -> core.langpack_store`` 与 ``core.langpacks ->
core.langpack_store``；本模块不 import ``core.i18n`` 或 ``core.langpacks``，
避免架构上的循环依赖。
"""
from __future__ import annotations

import json
import os
import re

from . import app_paths
from . import version as app_version

PACK_SCHEMA = 1
#: 语言代码白名单：两/三个字母加可选地区码（如 es / pt_BR）
PACK_CODE_RE = re.compile(r"^[a-z]{2,3}(?:_[A-Z]{2})?$")
#: 内置语言 code（与 core.i18n.BUILTIN_LANGS 保持一致；不反向 import 形成环）
BUILTIN_LANG_CODES = frozenset(("en", "zh_CN", "zh_TW", "ja", "ko"))
MAX_MESSAGES = 20000
MAX_VALUE_CHARS = 4000


def installed_dir() -> str:
    """已安装语言包目录（数据目录下，安装态位于 ~/.phpvm 等可写路径）。"""
    return os.path.join(app_paths.data_dir(), "langpacks", "installed")


def installed_path(code: str) -> str:
    """某语言包的本地文件路径（调用方应先校验代码）。"""
    return os.path.join(installed_dir(), code + ".json")


def validate_data(data, *, expect_code: str | None = None) -> dict | None:
    """校验已安装语言包 JSON；无效返回 None（加载路径静默跳过损坏文件）。"""
    if not isinstance(data, dict) or data.get("schema") != PACK_SCHEMA:
        return None
    code = data.get("code")
    if (not isinstance(code, str) or not PACK_CODE_RE.match(code)
            or code in BUILTIN_LANG_CODES):
        return None
    if expect_code and code != expect_code:
        return None
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        return None
    version = data.get("version")
    if not isinstance(version, str) or not version.strip() or len(version) > 40:
        return None
    min_app = data.get("min_app", "")
    if min_app is None or min_app == "":
        min_app = ""
    elif not isinstance(min_app, str) or len(min_app) > 40:
        return None
    if min_app and app_version.is_newer(min_app, app_version.version()):
        return None
    messages = data.get("messages")
    if (not isinstance(messages, dict) or not messages
            or len(messages) > MAX_MESSAGES):
        return None
    clean: dict[str, str] = {}
    for k, v in messages.items():
        if (not isinstance(k, str) or not isinstance(v, str)
                or len(v) > MAX_VALUE_CHARS):
            return None
        clean[k] = v
    out = {
        "schema": PACK_SCHEMA,
        "code": code,
        "name": name.strip(),
        "version": version.strip(),
        "min_app": min_app,
        "messages": clean,
    }
    if isinstance(data.get("msgid_hash"), str):
        out["msgid_hash"] = data["msgid_hash"]
    return out


def _read_installed_file(path: str, *, expect_code: str | None = None) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    return validate_data(data, expect_code=expect_code)


def installed_meta() -> list[dict]:
    """列出本地已安装的有效语言包元数据（不触发任何写入/联网）。"""
    d = installed_dir()
    if not os.path.isdir(d):
        return []
    out: list[dict] = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    for name in names:
        if not name.endswith(".json"):
            continue
        code = name[:-5]
        if not PACK_CODE_RE.match(code) or code in BUILTIN_LANG_CODES:
            continue
        path = os.path.join(d, name)
        data = _read_installed_file(path, expect_code=code)
        if not data:
            continue
        out.append({
            "code": code,
            "name": data["name"],
            "version": data["version"],
            "min_app": data.get("min_app", ""),
            "path": path,
            "messages": len(data["messages"]),
            "builtin": False,
        })
    return out


def load_installed_table(code: str) -> dict[str, str]:
    """读取已安装语言包的词条表；无效/不存在返回空表（不抛错）。"""
    if not isinstance(code, str) or not PACK_CODE_RE.match(code):
        return {}
    path = installed_path(code)
    data = _read_installed_file(path, expect_code=code)
    if not data:
        return {}
    return dict(data["messages"])
