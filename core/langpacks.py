# -*- coding: utf-8 -*-
"""语言包管理：发现已安装包、读取目录、下载校验并安装 / 更新 / 卸载。

架构约定
--------
- 内置语言仍在 ``i18n/<lang>/*.json``，随安装包分发、离线可用；
- 可下载语言包是**纯数据** JSON（不含任何可执行脚本），安装到
  ``<数据目录>/langpacks/installed/<code>.json``；
- 目录清单默认取仓库 ``langpacks/index.json``（HTTPS），可用环境变量
  ``PHPVM_LANGPACK_INDEX`` 指向镜像目录的 URL / file:// / 本地路径；
- 所有写入先下载到内存并校验 SHA-256 / schema / 代码 / 占位符结构，
  再原子写入；校验失败不会留下半成品。

本模块不依赖 tkinter；错误消息通过 ``core.i18n.t`` 本地化，且 ``i18n``
只在调用期惰性导入，避免与 ``core/i18n.py`` 的可用语言发现形成导入环。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from . import file_backup, net_ssl
from . import version as app_version
from .langpack_store import (
    MAX_MESSAGES,
    MAX_VALUE_CHARS,
    PACK_CODE_RE,
    PACK_SCHEMA,
    installed_dir,
    installed_meta,
    installed_path,
    load_installed_table,
)

CATALOG_SCHEMA = 1
CATALOG_URL_TEMPLATE = (
    "https://raw.githubusercontent.com/{repo}/master/langpacks/index.json"
)
CATALOG_ENV = "PHPVM_LANGPACK_INDEX"
INDEX_TIMEOUT = 8
MAX_CATALOG_BYTES = 256 * 1024
MAX_PACK_BYTES = 4 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class LangpackError(Exception):
    """可展示的语言包错误（消息已本地化）。"""

    def __init__(self, message: str, *, available: list | None = None):
        super().__init__(message)
        self.available = available or []


def _t(msgid: str, **kwargs) -> str:
    """延迟导入翻译函数，避免模块导入期循环。"""
    from .i18n import t

    return t(msgid, **kwargs)


def _builtin_langs() -> dict:
    from .i18n import BUILTIN_LANGS

    return BUILTIN_LANGS


def validate_pack_code(code: str, *, allow_builtin: bool = False) -> str:
    """校验语言包代码：格式合法且不是内置语言（除非显式允许）。"""
    if not isinstance(code, str) or not PACK_CODE_RE.match(code):
        raise LangpackError(_t("语言代码不合法：{code}", code=code))
    if not allow_builtin and code in _builtin_langs():
        raise LangpackError(_t("内置语言无需下载：{code}", code=code))
    return code


def catalog_url() -> str:
    """语言包目录地址：优先环境变量覆盖，默认仓库内 langpacks/index.json。"""
    env = (os.environ.get(CATALOG_ENV) or "").strip()
    if env:
        return env
    return CATALOG_URL_TEMPLATE.format(repo=app_version.GITHUB_REPO)


def _read_bytes(source: str, *, max_bytes: int, timeout: float) -> bytes:
    """从 https / file / 本地路径读取字节；统一大小上限与错误转换。"""
    parsed = urllib.parse.urlparse(source)
    try:
        if parsed.scheme in ("http", "https"):
            req = urllib.request.Request(source)
            req.add_header("User-Agent",
                           f"{app_version.APP_NAME}/{app_version.version()}")
            with urllib.request.urlopen(
                req, timeout=timeout, context=net_ssl.ssl_context()
            ) as resp:
                data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise LangpackError(
                    _t("语言包文件过大：超过 {mb} MB 上限",
                       mb=round(max_bytes / (1024 * 1024)))
                )
            return data
        is_drive_path = bool(re.match(r"^[A-Za-z]:[\\/]", source))
        if parsed.scheme in ("file", "") or is_drive_path:
            path = (urllib.request.url2pathname(parsed.path)
                    if parsed.scheme == "file" else source)
            with open(os.path.expanduser(path), "rb") as fh:
                data = fh.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise LangpackError(
                    _t("语言包文件过大：超过 {mb} MB 上限",
                       mb=round(max_bytes / (1024 * 1024)))
                )
            return data
        raise LangpackError(_t("不支持的地址协议：{scheme}", scheme=parsed.scheme))
    except LangpackError:
        raise
    except urllib.error.HTTPError as e:
        raise LangpackError(
            _t("下载语言包失败（HTTP {code}）：{url}", code=e.code, url=source)
        ) from e
    except urllib.error.URLError as e:
        raise LangpackError(
            _t("无法连接语言包源：{err}", err=e.reason)) from e
    except OSError as e:
        raise LangpackError(_t("读取语言包失败：{err}", err=e)) from e


def _resolve_child(index_url: str, rel: str) -> str:
    """把目录里的相对文件名解析成可读取地址；只允许当前目录下的文件名。"""
    if (not isinstance(rel, str) or not rel or rel in (".", "..")
            or not _FILE_RE.match(rel)):
        raise LangpackError(_t("语言包目录条目文件名不合法：{name}", name=rel))
    parsed = urllib.parse.urlparse(index_url)
    if parsed.scheme in ("http", "https", "file"):
        return urllib.parse.urljoin(index_url, rel)
    return os.path.join(os.path.dirname(os.path.abspath(os.path.expanduser(index_url))),
                        rel)


def _load_json_bytes(data: bytes, *, kind: str):
    try:
        text = data.decode("utf-8-sig")
        return json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        if kind == "catalog":
            raise LangpackError(
                _t("语言包目录不是有效的 UTF-8 JSON：{err}", err=e)) from e
        raise LangpackError(
            _t("语言包文件不是有效的 UTF-8 JSON：{err}", err=e)) from e


def load_catalog(index_url: str | None = None, *,
                 timeout: float = INDEX_TIMEOUT) -> list[dict]:
    """读取并校验远程/本地语言包目录，返回规范化条目列表。"""
    source = index_url or catalog_url()
    raw = _read_bytes(source, max_bytes=MAX_CATALOG_BYTES, timeout=timeout)
    data = _load_json_bytes(raw, kind="catalog")
    if not isinstance(data, dict):
        raise LangpackError(_t("语言包目录格式无效：根节点必须是 JSON 对象"))
    if data.get("schema") != CATALOG_SCHEMA:
        raise LangpackError(
            _t("不支持的语言包目录版本：{schema}", schema=data.get("schema"))
        )
    packs = data.get("packs")
    if not isinstance(packs, list):
        raise LangpackError(_t("语言包目录缺少 packs 列表"))
    out: list[dict] = []
    seen: set[str] = set()
    builtin = _builtin_langs()
    for item in packs:
        if not isinstance(item, dict):
            raise LangpackError(_t("语言包目录条目格式无效"))
        code = item.get("code")
        if not isinstance(code, str) or not PACK_CODE_RE.match(code) or code in builtin:
            raise LangpackError(
                _t("语言包目录中的语言代码无效：{code}", code=code)
            )
        if code in seen:
            raise LangpackError(_t("语言包目录存在重复语言代码：{code}", code=code))
        seen.add(code)
        name = item.get("name")
        version = item.get("version")
        filename = item.get("file")
        sha = item.get("sha256")
        if not isinstance(name, str) or not name.strip():
            raise LangpackError(_t("语言包 {code} 缺少名称", code=code))
        if not isinstance(version, str) or not version.strip():
            raise LangpackError(_t("语言包 {code} 缺少版本号", code=code))
        if not isinstance(filename, str) or not _FILE_RE.match(filename):
            raise LangpackError(
                _t("语言包 {code} 的文件名不合法：{name}", code=code, name=filename)
            )
        if not isinstance(sha, str) or not _SHA256_RE.match(sha):
            raise LangpackError(
                _t("语言包 {code} 缺少有效的 SHA-256 校验和", code=code)
            )
        size = item.get("size", 0)
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise LangpackError(_t("语言包 {code} 的文件大小无效", code=code))
        desc = item.get("description", "")
        out.append({
            "code": code,
            "name": name.strip(),
            "version": version.strip(),
            "file": filename,
            "sha256": sha.lower(),
            "size": size,
            "description": desc if isinstance(desc, str) else "",
        })
    return out


def validate_pack(data, *, expect_code: str | None = None) -> dict:
    """校验语言包 JSON 的 schema / 代码 / 文案词条，返回规范化副本。"""
    if not isinstance(data, dict):
        raise LangpackError(_t("语言包格式无效：根节点必须是 JSON 对象"))
    if data.get("schema") != PACK_SCHEMA:
        raise LangpackError(
            _t("不支持的语言包版本：{schema}", schema=data.get("schema"))
        )
    code = data.get("code")
    if not isinstance(code, str) or not PACK_CODE_RE.match(code):
        raise LangpackError(_t("语言代码不合法：{code}", code=code))
    if code in _builtin_langs():
        raise LangpackError(_t("语言包不能覆盖内置语言：{code}", code=code))
    if expect_code and code != expect_code:
        raise LangpackError(
            _t("语言包代码不匹配：期望 {expected}，实际 {code}",
               expected=expect_code, code=code)
        )
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise LangpackError(_t("语言包 {code} 缺少有效的名称", code=code))
    version = data.get("version")
    if not isinstance(version, str) or not version.strip() or len(version) > 40:
        raise LangpackError(_t("语言包 {code} 缺少有效的版本号", code=code))
    min_app = data.get("min_app", "")
    if min_app is None:
        min_app = ""
    if not isinstance(min_app, str) or len(min_app) > 40:
        raise LangpackError(_t("语言包 {code} 的 min_app 字段无效", code=code))
    if min_app:
        cur = app_version.version()
        if app_version.is_newer(min_app, cur):
            raise LangpackError(
                _t("该语言包需要更新 Gearbox：要求 {need}，当前 {cur}",
                   need=min_app, cur=cur)
            )
    messages = data.get("messages")
    if not isinstance(messages, dict) or not messages:
        raise LangpackError(_t("语言包 {code} 缺少词条 messages", code=code))
    if len(messages) > MAX_MESSAGES:
        raise LangpackError(
            _t("语言包 {code} 词条数量超过上限 {limit}",
               code=code, limit=MAX_MESSAGES)
        )
    clean: dict[str, str] = {}
    for k, v in messages.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise LangpackError(_t("语言包 {code} 的词条必须都是字符串", code=code))
        if len(v) > MAX_VALUE_CHARS:
            raise LangpackError(
                _t("语言包 {code} 存在超长词条（超过 {limit} 字符）",
                   code=code, limit=MAX_VALUE_CHARS)
            )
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


def _invalidate_i18n(code: str) -> None:
    try:
        from . import i18n

        i18n.invalidate_language(code)
    except Exception:  # noqa: BLE001 —— 缓存失效失败不影响安装结果
        pass


def _install_entry(entry: dict, *, index_url: str, timeout: float,
                   dry_run: bool) -> dict:
    """下载并安装单个目录条目；返回结果描述。"""
    code = entry["code"]
    prev = {m["code"]: m for m in installed_meta()}.get(code)
    if dry_run:
        return {
            "dry_run": True,
            "code": code,
            "name": entry["name"],
            "version": entry["version"],
            "size": entry.get("size", 0),
            "installed_version": prev["version"] if prev else "",
            "will_install": True,
        }
    url = _resolve_child(index_url, entry["file"])
    raw = _read_bytes(url, max_bytes=MAX_PACK_BYTES, timeout=timeout)
    if entry.get("size") and len(raw) != entry["size"]:
        raise LangpackError(
            _t("语言包大小不匹配：收到 {got} 字节，期望 {want} 字节",
               got=len(raw), want=entry["size"])
        )
    digest = hashlib.sha256(raw).hexdigest()
    if digest.lower() != entry["sha256"].lower():
        raise LangpackError(
            _t("语言包 SHA-256 校验失败：{code}", code=code)
        )
    data = validate_pack(_load_json_bytes(raw, kind="pack"),
                         expect_code=code)
    if entry.get("version") and data["version"] != entry["version"]:
        raise LangpackError(
            _t("语言包版本与目录不一致：目录 {want}，实际 {got}",
               want=entry["version"], got=data["version"])
        )
    path = installed_path(code)
    file_backup.atomic_write_json(path, data, indent=1, fsync=True)
    _invalidate_i18n(code)
    return {
        "dry_run": False,
        "code": code,
        "name": data["name"],
        "version": data["version"],
        "path": path,
        "messages": len(data["messages"]),
        "previous_version": prev["version"] if prev else "",
        "updated": bool(prev and prev["version"] != data["version"]),
        "installed": True,
    }


def install_pack(code: str, *, catalog: list[dict] | None = None,
                 index_url: str | None = None,
                 timeout: float = INDEX_TIMEOUT, dry_run: bool = False) -> dict:
    """下载安装/覆盖某个语言包；dry_run 只查目录并报告将做什么。"""
    validate_pack_code(code)
    source = index_url or catalog_url()
    entries = catalog if catalog is not None else load_catalog(source, timeout=timeout)
    entry = next((e for e in entries if e.get("code") == code), None)
    if entry is None:
        available = sorted(e.get("code", "") for e in entries if e.get("code"))
        raise LangpackError(
            _t("语言包目录中没有 {code}", code=code), available=available)
    return _install_entry(entry, index_url=source, timeout=timeout, dry_run=dry_run)


def update_packs(code: str | None = None, *, index_url: str | None = None,
                 timeout: float = INDEX_TIMEOUT, dry_run: bool = False) -> list[dict]:
    """更新已安装语言包（指定 code 或全部）；返回逐项结果。"""
    installed = {m["code"]: m for m in installed_meta()}
    if code is not None:
        validate_pack_code(code)
        if code not in installed:
            raise LangpackError(_t("语言包未安装：{code}", code=code))
        targets = [code]
    else:
        targets = sorted(installed)
    if not targets:
        return []
    source = index_url or catalog_url()
    entries = load_catalog(source, timeout=timeout)
    by_code = {e["code"]: e for e in entries}
    results: list[dict] = []
    for target in targets:
        entry = by_code.get(target)
        cur = installed[target]
        if entry is None:
            results.append({
                "code": target, "name": cur["name"], "status": "missing",
                "installed_version": cur["version"],
            })
            continue
        if entry["version"] == cur["version"]:
            results.append({
                "code": target, "name": cur["name"], "status": "up_to_date",
                "version": cur["version"],
            })
            continue
        if dry_run:
            results.append({
                "dry_run": True, "code": target, "name": entry["name"],
                "status": "will_update",
                "installed_version": cur["version"],
                "version": entry["version"],
            })
            continue
        info = _install_entry(entry, index_url=source, timeout=timeout,
                              dry_run=False)
        results.append({
            "code": target, "name": info["name"], "status": "updated",
            "previous_version": info.get("previous_version", ""),
            "version": info["version"],
            "messages": info.get("messages", 0),
        })
    return results


def remove_pack(code: str, *, dry_run: bool = False) -> dict:
    """卸载已安装语言包；内置语言拒绝。"""
    validate_pack_code(code)
    path = installed_path(code)
    if not os.path.isfile(path):
        raise LangpackError(_t("语言包未安装：{code}", code=code))
    if dry_run:
        return {"dry_run": True, "code": code, "path": path,
                "removed": False, "will_remove": True}
    try:
        os.remove(path)
    except OSError as e:
        raise LangpackError(_t("卸载语言包失败：{err}", err=e)) from e
    _invalidate_i18n(code)
    return {"dry_run": False, "code": code, "path": path, "removed": True}


def status(*, remote: bool = False, index_url: str | None = None,
           timeout: float = INDEX_TIMEOUT) -> dict:
    """汇总内置语言 / 已安装语言包；remote=True 时附带可下载目录。"""
    builtin = _builtin_langs()
    installed = installed_meta()
    inst_map = {m["code"]: m for m in installed}
    languages = [
        {"code": c, "name": n, "builtin": True, "installed": True}
        for c, n in builtin.items()
    ]
    for meta in installed:
        languages.append({
            "code": meta["code"], "name": meta["name"], "builtin": False,
            "installed": True, "version": meta["version"],
        })
    data: dict = {
        "builtin": [{"code": c, "name": n} for c, n in builtin.items()],
        "installed": installed,
        "languages": languages,
        "installed_dir": installed_dir(),
    }
    if remote:
        entries = load_catalog(index_url, timeout=timeout)
        available: list[dict] = []
        for e in entries:
            cur = inst_map.get(e["code"])
            available.append({
                "code": e["code"],
                "name": e["name"],
                "version": e["version"],
                "size": e.get("size", 0),
                "description": e.get("description", ""),
                "installed": bool(cur),
                "installed_version": cur["version"] if cur else "",
                "update_available": bool(cur and cur["version"] != e["version"]),
            })
        data["available"] = available
    return data
