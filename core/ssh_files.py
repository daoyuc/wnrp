# -*- coding: utf-8 -*-
"""SSH/SFTP 远端文件浏览（按需拉式，ADR 45）。

边界：
- 复用 :mod:`core.ssh_manager` 的连接 / 指纹 / 凭据纪律，不另起传输栈；
- **读优先**：``ls`` / ``stat`` / ``cat`` / ``get`` 不改远端；写操作
  （``put`` / ``mkdir`` / ``rm``）支持 ``dry_run``，破坏性要 ``yes``；
- 列表与预览有硬上限，避免一次拉爆内存；下载有字节上限；
- 不装远端 agent、不轮询、不缓存远端目录树。
"""
from __future__ import annotations

import errno
import os
import stat as pystat
import time
from typing import Callable

from . import ssh_manager as mgr
from .i18n import t

DEFAULT_LIST_LIMIT = 500
DEFAULT_PREVIEW_BYTES = 256 * 1024
DEFAULT_DOWNLOAD_MAX = 32 * 1024 * 1024  # 32 MiB
_MODE_CHARS = "rwxrwxrwx"


def _base(host: dict) -> dict:
    return {
        "ok": False,
        "target": mgr.target_label(host),
        "path": "",
        "error": "",
        "error_kind": "",
        "duration_ms": 0,
    }


def _fail_connect(out: dict, exc: Exception, host: dict, timeout: float) -> dict:
    target = out.get("target") or mgr.target_label(host)
    if isinstance(exc, mgr.HostKeyNotTrusted):
        out.update(error_kind="host_key", fingerprint=exc.fingerprint,
                   key_type=exc.key_type,
                   error=t("主机指纹尚未信任：{fp}", fp=exc.fingerprint))
        return out
    if isinstance(exc, mgr.ParamikoMissing):
        out.update(error_kind="missing_dependency", error=str(exc))
        return out
    if isinstance(exc, mgr.MissingCredential):
        out.update(error_kind="credential", error=str(exc))
        return out
    kind = mgr._classify(exc)  # noqa: SLF001 — 与 exec_command 共用归类
    out.update(error_kind=kind,
               error=mgr._error_text(exc, kind, target, timeout))  # noqa: SLF001
    return out


def _sftp_exc(exc: Exception) -> tuple:
    """把 SFTP 异常归成 ``(error_kind, message)``。

    paramiko 对缺失路径通常抛 ``IOError``/``OSError``（带 ``errno``），
    不一定是 ``FileNotFoundError`` / ``PermissionError``。
    """
    if isinstance(exc, FileNotFoundError):
        return "not_found", t("远端路径不存在：{err}", err=exc)
    if isinstance(exc, PermissionError):
        return "permission", t("远端权限不足：{err}", err=exc)
    if isinstance(exc, OSError):
        code = getattr(exc, "errno", None)
        if code in (errno.ENOENT, errno.ENOTDIR):
            return "not_found", t("远端路径不存在：{err}", err=exc)
        if code in (errno.EACCES, errno.EPERM):
            return "permission", t("远端权限不足：{err}", err=exc)
        return "remote", t("SFTP 失败：{err}", err=exc)
    kind = mgr._classify(exc)  # noqa: SLF001 — 与 exec_command 共用归类
    return (kind or "error"), t("SFTP 失败：{err}", err=exc)


def _remote_exists(sftp, path: str) -> bool:
    try:
        sftp.stat(path)
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        if getattr(e, "errno", None) in (errno.ENOENT, errno.ENOTDIR):
            return False
        raise


def _normalize_remote(path: str) -> str:
    """规范化远端路径：拒空串与 NUL；保留绝对 / 相对语义。"""
    p = (path or "").strip() or "."
    if "\x00" in p:
        raise ValueError(t("路径含非法字符"))
    # 折叠多余斜杠，但不解析 ..（交给远端 SFTP，避免本地误判）
    while "//" in p:
        p = p.replace("//", "/")
    return p


def _mode_str(mode: int) -> str:
    """把 st_mode 转成 ``drwxr-xr-x`` 风格。"""
    if pystat.S_ISDIR(mode):
        kind = "d"
    elif pystat.S_ISLNK(mode):
        kind = "l"
    elif pystat.S_ISREG(mode):
        kind = "-"
    else:
        kind = "?"
    bits = "".join(
        (ch if mode & (1 << (8 - i)) else "-") for i, ch in enumerate(_MODE_CHARS))
    return kind + bits


def _entry_from_attr(name: str, attr) -> dict:
    mode = int(getattr(attr, "st_mode", 0) or 0)
    return {
        "name": name,
        "path": name,  # 调用方再拼绝对/相对
        "type": ("dir" if pystat.S_ISDIR(mode)
                 else "link" if pystat.S_ISLNK(mode)
                 else "file" if pystat.S_ISREG(mode) else "other"),
        "size": int(getattr(attr, "st_size", 0) or 0),
        "mtime": int(getattr(attr, "st_mtime", 0) or 0),
        "mode": _mode_str(mode),
        "mode_raw": mode,
        "uid": int(getattr(attr, "st_uid", 0) or 0),
        "gid": int(getattr(attr, "st_gid", 0) or 0),
    }


def _with_sftp(host: dict, timeout: float, trust: bool,
               fn: Callable) -> dict:
    """连接 → open_sftp → fn(sftp) → 关闭；fn 返回结果 dict（可缺 ok）。"""
    started = time.time()
    try:
        client, sftp = mgr.open_sftp(host, timeout=timeout, trust=trust)
    except Exception as e:  # noqa: BLE001
        out = _base(host)
        out["duration_ms"] = int((time.time() - started) * 1000)
        return _fail_connect(out, e, host, timeout)
    try:
        result = fn(sftp)
        if not isinstance(result, dict):
            result = {"ok": True, "data": result}
        result.setdefault("ok", True)
        result.setdefault("target", mgr.target_label(host))
        result.setdefault("error", "")
        result.setdefault("error_kind", "")
        result["duration_ms"] = int((time.time() - started) * 1000)
        return result
    except Exception as e:  # noqa: BLE001 — 统一收敛；paramiko 多为 OSError/IOError
        kind, msg = _sftp_exc(e)
        return {
            **_base(host),
            "ok": False,
            "error_kind": kind,
            "error": msg,
            "duration_ms": int((time.time() - started) * 1000),
        }
    finally:
        try:
            sftp.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass


def list_dir(host: dict, path: str = ".", *,
             trust: bool = False, timeout: float = mgr.DEFAULT_TIMEOUT,
             limit: int = DEFAULT_LIST_LIMIT,
             offset: int = 0) -> dict:
    """列出远端目录条目（排序后分页；``truncated`` 表示还有更多）。"""
    try:
        remote = _normalize_remote(path)
    except ValueError as e:
        out = _base(host)
        out.update(ok=False, path=path, error=str(e), error_kind="bad_path")
        return out
    limit = max(1, min(int(limit or DEFAULT_LIST_LIMIT), 5000))
    offset = max(0, int(offset or 0))

    def work(sftp):
        # listdir_attr 一次取完再切片：SFTP 无服务端分页
        attrs = list(sftp.listdir_attr(remote))
        attrs.sort(key=lambda a: (
            0 if pystat.S_ISDIR(int(getattr(a, "st_mode", 0) or 0)) else 1,
            str(getattr(a, "filename", "")).lower()))
        total = len(attrs)
        slice_attrs = attrs[offset: offset + limit]
        entries = []
        for a in slice_attrs:
            name = str(getattr(a, "filename", "") or "")
            ent = _entry_from_attr(name, a)
            if remote in (".", ""):
                ent["path"] = name
            else:
                ent["path"] = remote.rstrip("/") + "/" + name
            entries.append(ent)
        truncated = offset + len(entries) < total
        return {
            "ok": True,
            "path": remote,
            "entries": entries,
            "count": len(entries),
            "total": total,
            "offset": offset,
            "limit": limit,
            "truncated": truncated,
        }

    res = _with_sftp(host, timeout, trust, work)
    res.setdefault("path", remote)
    return res


def stat_path(host: dict, path: str, *,
              trust: bool = False, timeout: float = mgr.DEFAULT_TIMEOUT) -> dict:
    """远端 ``stat``（跟随符号链接）。"""
    try:
        remote = _normalize_remote(path)
    except ValueError as e:
        out = _base(host)
        out.update(ok=False, path=path, error=str(e), error_kind="bad_path")
        return out

    def work(sftp):
        attr = sftp.stat(remote)
        ent = _entry_from_attr(os.path.basename(remote.rstrip("/")) or remote, attr)
        ent["path"] = remote
        return {"ok": True, "path": remote, "entry": ent}

    res = _with_sftp(host, timeout, trust, work)
    res.setdefault("path", remote)
    return res


def read_text(host: dict, path: str, *,
              trust: bool = False, timeout: float = mgr.DEFAULT_TIMEOUT,
              max_bytes: int = DEFAULT_PREVIEW_BYTES) -> dict:
    """预览远端文本文件（截断到 ``max_bytes``，二进制用替换解码）。"""
    try:
        remote = _normalize_remote(path)
    except ValueError as e:
        out = _base(host)
        out.update(ok=False, path=path, error=str(e), error_kind="bad_path")
        return out
    max_bytes = max(1, min(int(max_bytes or DEFAULT_PREVIEW_BYTES),
                           DEFAULT_DOWNLOAD_MAX))

    def work(sftp):
        attr = sftp.stat(remote)
        mode = int(getattr(attr, "st_mode", 0) or 0)
        if pystat.S_ISDIR(mode):
            return {"ok": False, "path": remote, "error_kind": "is_dir",
                    "error": t("路径是目录，请用 ls：{path}", path=remote)}
        size = int(getattr(attr, "st_size", 0) or 0)
        with sftp.open(remote, "rb") as fh:
            data = fh.read(max_bytes + 1)
        truncated = len(data) > max_bytes or size > max_bytes
        raw = data[:max_bytes]
        text = raw.decode("utf-8", "replace")
        return {
            "ok": True,
            "path": remote,
            "size": size,
            "read_bytes": len(raw),
            "truncated": truncated,
            "content": text,
            "encoding": "utf-8",
        }

    res = _with_sftp(host, timeout, trust, work)
    res.setdefault("path", remote)
    return res


def download(host: dict, remote_path: str, local_path: str, *,
             trust: bool = False, timeout: float = mgr.DEFAULT_TIMEOUT,
             max_bytes: int = DEFAULT_DOWNLOAD_MAX,
             dry_run: bool = False) -> dict:
    """下载远端文件到本地（有大小上限；``dry_run`` 只探测不写盘）。"""
    try:
        remote = _normalize_remote(remote_path)
    except ValueError as e:
        out = _base(host)
        out.update(ok=False, path=remote_path, error=str(e), error_kind="bad_path")
        return out
    local = os.path.expanduser((local_path or "").strip())
    if not local:
        out = _base(host)
        out.update(ok=False, path=remote, error=t("请指定本地保存路径"),
                   error_kind="bad_path")
        return out
    max_bytes = max(1, min(int(max_bytes or DEFAULT_DOWNLOAD_MAX),
                           512 * 1024 * 1024))

    def work(sftp):
        attr = sftp.stat(remote)
        mode = int(getattr(attr, "st_mode", 0) or 0)
        if pystat.S_ISDIR(mode):
            return {"ok": False, "path": remote, "local": local,
                    "error_kind": "is_dir",
                    "error": t("不能下载目录：{path}", path=remote)}
        size = int(getattr(attr, "st_size", 0) or 0)
        if size > max_bytes:
            return {"ok": False, "path": remote, "local": local, "size": size,
                    "max_bytes": max_bytes, "error_kind": "too_large",
                    "error": t("远端文件过大（{size} > {limit} 字节）",
                               size=size, limit=max_bytes)}
        if dry_run:
            return {"ok": True, "dry_run": True, "path": remote, "local": local,
                    "size": size,
                    "message": t("将下载 {remote} → {local}（{size} 字节）",
                                 remote=remote, local=local, size=size)}
        parent = os.path.dirname(os.path.abspath(local))
        if parent:
            os.makedirs(parent, exist_ok=True)
        sftp.get(remote, local)
        return {"ok": True, "dry_run": False, "path": remote, "local": local,
                "size": size,
                "message": t("已下载 {remote} → {local}",
                             remote=remote, local=local)}

    res = _with_sftp(host, timeout, trust, work)
    res.setdefault("path", remote)
    res.setdefault("local", local)
    return res


def upload(host: dict, local_path: str, remote_path: str, *,
           trust: bool = False, timeout: float = mgr.DEFAULT_TIMEOUT,
           dry_run: bool = False, yes: bool = False,
           max_bytes: int = DEFAULT_DOWNLOAD_MAX) -> dict:
    """上传本地文件到远端；覆盖已有文件需 ``yes``。"""
    local = os.path.expanduser((local_path or "").strip())
    try:
        remote = _normalize_remote(remote_path)
    except ValueError as e:
        out = _base(host)
        out.update(ok=False, path=remote_path, error=str(e), error_kind="bad_path")
        return out
    if not local or not os.path.isfile(local):
        out = _base(host)
        out.update(ok=False, path=remote, local=local,
                   error=t("本地文件不存在：{path}", path=local or "—"),
                   error_kind="not_found")
        return out
    size = os.path.getsize(local)
    max_bytes = max(1, min(int(max_bytes or DEFAULT_DOWNLOAD_MAX),
                           512 * 1024 * 1024))
    if size > max_bytes:
        out = _base(host)
        out.update(ok=False, path=remote, local=local, size=size,
                   max_bytes=max_bytes, error_kind="too_large",
                   error=t("本地文件过大（{size} > {limit} 字节）",
                           size=size, limit=max_bytes))
        return out

    def work(sftp):
        exists = _remote_exists(sftp, remote)
        if exists and not yes and not dry_run:
            return {"ok": False, "path": remote, "local": local,
                    "error_kind": "exists",
                    "error": t("远端已存在 {path}，覆盖请加 --yes", path=remote)}
        if dry_run:
            verb = t("覆盖") if exists else t("上传")
            return {"ok": True, "dry_run": True, "path": remote, "local": local,
                    "size": size, "exists": exists,
                    "message": t("将{verb} {local} → {remote}（{size} 字节）",
                                 verb=verb, local=local, remote=remote, size=size)}
        sftp.put(local, remote)
        return {"ok": True, "dry_run": False, "path": remote, "local": local,
                "size": size, "overwrote": exists,
                "message": t("已上传 {local} → {remote}",
                             local=local, remote=remote)}

    res = _with_sftp(host, timeout, trust, work)
    res.setdefault("path", remote)
    res.setdefault("local", local)
    return res


def mkdir(host: dict, path: str, *,
          trust: bool = False, timeout: float = mgr.DEFAULT_TIMEOUT,
          dry_run: bool = False) -> dict:
    """在远端创建目录（不递归；已存在视为成功）。"""
    try:
        remote = _normalize_remote(path)
    except ValueError as e:
        out = _base(host)
        out.update(ok=False, path=path, error=str(e), error_kind="bad_path")
        return out
    if remote in (".", "/"):
        out = _base(host)
        out.update(ok=False, path=remote, error_kind="bad_path",
                   error=t("拒绝在根路径创建目录"))
        return out

    def work(sftp):
        try:
            attr = sftp.stat(remote)
            if pystat.S_ISDIR(int(getattr(attr, "st_mode", 0) or 0)):
                return {"ok": True, "path": remote, "created": False,
                        "message": t("目录已存在：{path}", path=remote)}
            return {"ok": False, "path": remote, "error_kind": "exists",
                    "error": t("路径已存在且不是目录：{path}", path=remote)}
        except FileNotFoundError:
            pass
        except OSError as e:
            if getattr(e, "errno", None) not in (errno.ENOENT, errno.ENOTDIR):
                raise
        if dry_run:
            return {"ok": True, "dry_run": True, "path": remote,
                    "message": t("将创建目录：{path}", path=remote)}
        sftp.mkdir(remote)
        return {"ok": True, "dry_run": False, "path": remote, "created": True,
                "message": t("已创建目录：{path}", path=remote)}

    res = _with_sftp(host, timeout, trust, work)
    res.setdefault("path", remote)
    return res


def remove(host: dict, path: str, *,
           trust: bool = False, timeout: float = mgr.DEFAULT_TIMEOUT,
           dry_run: bool = False, yes: bool = False) -> dict:
    """删除远端文件或空目录（不递归）；必须 ``yes``（或 ``dry_run``）。"""
    try:
        remote = _normalize_remote(path)
    except ValueError as e:
        out = _base(host)
        out.update(ok=False, path=path, error=str(e), error_kind="bad_path")
        return out
    if remote in (".", "/"):
        out = _base(host)
        out.update(ok=False, path=remote, error_kind="bad_path",
                   error=t("拒绝删除根路径"))
        return out
    if not yes and not dry_run:
        out = _base(host)
        out.update(ok=False, path=remote, error_kind="need_confirm",
                   error=t("删除远端路径需 --yes（可先 --dry-run 预览）"))
        return out

    def work(sftp):
        attr = sftp.stat(remote)
        mode = int(getattr(attr, "st_mode", 0) or 0)
        is_dir = pystat.S_ISDIR(mode)
        if dry_run:
            kind = t("目录") if is_dir else t("文件")
            return {"ok": True, "dry_run": True, "path": remote, "is_dir": is_dir,
                    "message": t("将删除远端{kind}：{path}", kind=kind, path=remote)}
        if is_dir:
            sftp.rmdir(remote)  # 非空会失败，符合「不递归」边界
        else:
            sftp.remove(remote)
        return {"ok": True, "dry_run": False, "path": remote, "is_dir": is_dir,
                "message": t("已删除：{path}", path=remote)}

    res = _with_sftp(host, timeout, trust, work)
    res.setdefault("path", remote)
    return res
