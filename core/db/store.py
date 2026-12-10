# -*- coding: utf-8 -*-
"""数据库连接持久化（凭据独立文件，不进 config.json / 备份包）。

文件：``app_paths.data_file("db_connections.json")``，写前 ``.bak``，POSIX 0600。
``PHPVM_DB_CONNECTIONS`` 可覆盖路径（测试隔离）。见 ADR 28。
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid

from core import app_paths, file_backup
from core.i18n import t

from .base import ACCESS_MODES, ACCESS_READONLY, ENGINES

CONNECTIONS_FILE = "db_connections.json"
DATA_VERSION = 1
MAX_NAME = 64
MAX_HOST = 255
MAX_USER = 64
MAX_DB = 64
_RE_NAME = re.compile(r"^[\w.\- \u4e00-\u9fff]+$", re.U)
_RE_HOST = re.compile(r"^[A-Za-z0-9._:\-\[\]]+$")
_RE_USER = re.compile(r"^[\w.\-@]+$", re.U)


def connections_path() -> str:
    env = (os.environ.get("PHPVM_DB_CONNECTIONS") or "").strip()
    return os.path.expanduser(env) if env else app_paths.data_file(CONNECTIONS_FILE)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def new_id() -> str:
    return f"conn-{uuid.uuid4().hex[:8]}"


def load_all() -> dict:
    path = connections_path()
    if not os.path.isfile(path):
        return {"version": DATA_VERSION, "connections": []}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"version": DATA_VERSION, "connections": []}
    if not isinstance(data, dict):
        return {"version": DATA_VERSION, "connections": []}
    conns = data.get("connections")
    if not isinstance(conns, list):
        conns = []
    data["version"] = DATA_VERSION
    data["connections"] = [c for c in conns if isinstance(c, dict)]
    return data


def save_all(data: dict) -> None:
    path = connections_path()
    file_backup.backup(path, secret=True)
    payload = {
        "version": DATA_VERSION,
        "connections": list(data.get("connections") or []),
    }
    file_backup.atomic_write_json(path, payload, secret=True, prefix=".dbconn-")


def list_connections(*, include_secret: bool = False) -> list[dict]:
    rows = []
    for c in load_all().get("connections") or []:
        rows.append(public(c) if not include_secret else dict(c))
    return rows


def get(conn_id: str, *, include_secret: bool = False) -> dict | None:
    cid = (conn_id or "").strip()
    if not cid:
        return None
    for c in load_all().get("connections") or []:
        if c.get("id") == cid or c.get("name") == cid:
            return dict(c) if include_secret else public(c)
    return None


_SECRET_KEYS = ("password", "ssh_password", "ssh_passphrase")
_SSH_AUTHS = ("key", "password")


def public(conn: dict) -> dict:
    """对外视图：不含 password / ssh_password / ssh_passphrase；标 credential_ready。"""
    out = {k: v for k, v in conn.items() if k not in _SECRET_KEYS}
    engine = (conn.get("engine") or "").lower()
    if engine == "sqlite":
        ready = bool((conn.get("path") or "").strip())
    else:
        ready = bool((conn.get("user") or "").strip() and (conn.get("host") or "").strip())
        if conn.get("ssh_enabled"):
            ssh_host = (conn.get("ssh_host") or "").strip()
            ssh_user = (conn.get("ssh_user") or "").strip()
            ssh_auth = (conn.get("ssh_auth") or "key").strip().lower()
            if ssh_auth == "password":
                ssh_secret_ok = bool(conn.get("ssh_password"))
            else:
                ssh_secret_ok = bool((conn.get("ssh_key_path") or "").strip())
            ready = ready and bool(ssh_host and ssh_user and ssh_secret_ok)
    out["credential_ready"] = ready
    out["access_mode"] = _access(conn)
    out["has_password"] = bool(conn.get("password"))
    out["has_ssh_password"] = bool(conn.get("ssh_password"))
    out["has_ssh_passphrase"] = bool(conn.get("ssh_passphrase"))
    return out


def validate(fields: dict, *, partial: bool = False) -> list[str]:
    """校验字段；返回错误文案列表（空 = 通过）。"""
    errs: list[str] = []
    engine = (fields.get("engine") or "").strip().lower()
    if not partial or "engine" in fields:
        if engine not in ENGINES:
            errs.append(t("引擎必须是 mysql 或 sqlite"))
    name = (fields.get("name") or "").strip()
    if not partial or "name" in fields:
        if not name or len(name) > MAX_NAME or not _RE_NAME.match(name):
            errs.append(t("连接名称不合法"))
    if engine == "sqlite" or (partial and fields.get("path") is not None):
        if engine == "sqlite" or "path" in fields:
            path = (fields.get("path") or "").strip()
            if engine == "sqlite" and not path:
                errs.append(t("SQLite 连接需要数据库文件路径"))
    if engine == "mysql" or (not engine and not partial):
        host = (fields.get("host") or "127.0.0.1").strip()
        if not partial or "host" in fields:
            if not host or len(host) > MAX_HOST or not _RE_HOST.match(host):
                errs.append(t("主机名不合法"))
        user = (fields.get("user") or "").strip()
        if not partial or "user" in fields:
            if not user or len(user) > MAX_USER or not _RE_USER.match(user):
                errs.append(t("用户名不合法"))
        if "port" in fields or not partial:
            try:
                port = int(fields.get("port") or 3306)
            except (TypeError, ValueError):
                port = -1
            if not (1 <= port <= 65535):
                errs.append(t("端口必须在 1–65535"))
        if bool(fields.get("ssh_enabled")):
            ssh_host = (fields.get("ssh_host") or "").strip()
            if not ssh_host or len(ssh_host) > MAX_HOST or not _RE_HOST.match(ssh_host):
                errs.append(t("SSH 主机名不合法"))
            ssh_user = (fields.get("ssh_user") or "").strip()
            if not ssh_user or len(ssh_user) > MAX_USER or not _RE_USER.match(ssh_user):
                errs.append(t("SSH 用户名不合法"))
            try:
                ssh_port = int(fields.get("ssh_port") or 22)
            except (TypeError, ValueError):
                ssh_port = -1
            if not (1 <= ssh_port <= 65535):
                errs.append(t("SSH 端口必须在 1–65535"))
            ssh_auth = (fields.get("ssh_auth") or "key").strip().lower()
            if ssh_auth not in _SSH_AUTHS:
                errs.append(t("SSH 认证方式必须是 key 或 password"))
    if "access_mode" in fields and fields.get("access_mode") not in (None, ""):
        mode = str(fields.get("access_mode")).strip().lower()
        if mode not in ACCESS_MODES:
            errs.append(t("访问模式必须是 readonly 或 readwrite"))
    return errs


def _access(fields: dict) -> str:
    """规范化访问模式；缺省或非法值一律视为只读（ADR 47：默认只读）。"""
    mode = str(fields.get("access_mode") or ACCESS_READONLY).strip().lower()
    return mode if mode in ACCESS_MODES else ACCESS_READONLY


def add(fields: dict, *, dry_run: bool = False) -> dict:
    errs = validate(fields)
    if errs:
        raise ValueError("; ".join(errs))
    data = load_all()
    name = fields["name"].strip()
    if any(c.get("name") == name for c in data["connections"]):
        raise ValueError(t("连接名称已存在：{name}", name=name))
    row = _normalize_new(fields)
    if dry_run:
        return {"dry_run": True, "connection": public(row)}
    data["connections"].append(row)
    save_all(data)
    return {"connection": public(row)}


def update(conn_id: str, fields: dict, *, dry_run: bool = False) -> dict:
    data = load_all()
    idx = _index(data["connections"], conn_id)
    if idx < 0:
        raise KeyError(t("未找到连接：{id}", id=conn_id))
    cur = dict(data["connections"][idx])
    merged = dict(cur)
    for k, v in fields.items():
        if k in ("id", "created_at"):
            continue
        if k in _SECRET_KEYS and v is None:
            continue
        merged[k] = v
    errs = validate(merged)
    if errs:
        raise ValueError("; ".join(errs))
    # 改名冲突
    new_name = merged["name"].strip()
    for i, c in enumerate(data["connections"]):
        if i != idx and c.get("name") == new_name:
            raise ValueError(t("连接名称已存在：{name}", name=new_name))
    merged = _normalize_existing(merged)
    if dry_run:
        return {"dry_run": True, "connection": public(merged)}
    data["connections"][idx] = merged
    save_all(data)
    return {"connection": public(merged)}


def remove(conn_id: str, *, yes: bool = False, dry_run: bool = False) -> dict:
    data = load_all()
    idx = _index(data["connections"], conn_id)
    if idx < 0:
        raise KeyError(t("未找到连接：{id}", id=conn_id))
    row = public(data["connections"][idx])
    if dry_run:
        return {"dry_run": True, "connection": row}
    if not yes:
        raise ValueError(t("删除连接需要 --yes"))
    data["connections"].pop(idx)
    save_all(data)
    return {"connection": row, "removed": True}


def _index(conns: list, conn_id: str) -> int:
    cid = (conn_id or "").strip()
    for i, c in enumerate(conns):
        if c.get("id") == cid or c.get("name") == cid:
            return i
    return -1


def _normalize_ssh(fields: dict, engine: str) -> dict:
    if engine == "sqlite" or not bool(fields.get("ssh_enabled")):
        return {
            "ssh_enabled": False,
            "ssh_host": "",
            "ssh_port": 22,
            "ssh_user": "",
            "ssh_auth": "key",
            "ssh_key_path": "",
            "ssh_password": "",
            "ssh_passphrase": "",
        }
    auth = (fields.get("ssh_auth") or "key").strip().lower()
    if auth not in _SSH_AUTHS:
        auth = "key"
    return {
        "ssh_enabled": True,
        "ssh_host": (fields.get("ssh_host") or "").strip(),
        "ssh_port": int(fields.get("ssh_port") or 22),
        "ssh_user": (fields.get("ssh_user") or "").strip(),
        "ssh_auth": auth,
        "ssh_key_path": (fields.get("ssh_key_path") or "").strip(),
        "ssh_password": fields.get("ssh_password") or "",
        "ssh_passphrase": fields.get("ssh_passphrase") or "",
    }


def _normalize_new(fields: dict) -> dict:
    engine = fields["engine"].strip().lower()
    now = _now()
    row = {
        "id": new_id(),
        "name": fields["name"].strip(),
        "engine": engine,
        "host": (fields.get("host") or "127.0.0.1").strip(),
        "port": int(fields.get("port") or 3306),
        "user": (fields.get("user") or "").strip(),
        "password": fields.get("password") or "",
        "database": (fields.get("database") or "").strip(),
        "socket": (fields.get("socket") or "").strip(),
        "path": (fields.get("path") or "").strip(),
        "mysql_cli": (fields.get("mysql_cli") or "").strip(),
        "access_mode": _access(fields),
        **_normalize_ssh(fields, engine),
        "created_at": now,
        "updated_at": now,
    }
    if engine == "sqlite":
        row["host"] = ""
        row["port"] = 0
        row["user"] = ""
        row["password"] = ""
    return row


def _normalize_existing(row: dict) -> dict:
    engine = (row.get("engine") or "mysql").strip().lower()
    out = {
        "id": row.get("id") or new_id(),
        "name": (row.get("name") or "").strip(),
        "engine": engine,
        "host": (row.get("host") or "127.0.0.1").strip(),
        "port": int(row.get("port") or (3306 if engine == "mysql" else 0)),
        "user": (row.get("user") or "").strip(),
        "password": row.get("password") or "",
        "database": (row.get("database") or "").strip(),
        "socket": (row.get("socket") or "").strip(),
        "path": (row.get("path") or "").strip(),
        "mysql_cli": (row.get("mysql_cli") or "").strip(),
        "access_mode": _access(row),
        **_normalize_ssh(row, engine),
        "created_at": row.get("created_at") or _now(),
        "updated_at": _now(),
    }
    if engine == "sqlite":
        out["host"] = ""
        out["port"] = 0
        out["user"] = ""
        out["password"] = ""
    return out
