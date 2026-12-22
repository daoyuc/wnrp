# -*- coding: utf-8 -*-
"""当前用户对路径的读写说明。独立成模块，避免 nginx_manager ↔ vhost_manager 成环。"""
import getpass
import os

from .i18n import t


def current_account() -> str:
    """当前进程用户名；取不到时返回空串。"""
    try:
        name = (getpass.getuser() or "").strip()
        if name:
            return name
    except Exception:  # noqa: BLE001 - 无登录名的环境仍继续报路径
        pass
    return (os.environ.get("USER") or os.environ.get("USERNAME") or "").strip()


def directory_writable(path: str) -> bool:
    """``path`` 或其最近已存在的父目录是否允许当前用户写入。"""
    if not path:
        return False
    probe = os.path.abspath(path)
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return False
        probe = parent
    try:
        return os.path.isdir(probe) and os.access(probe, os.W_OK)
    except OSError:
        return False


def write_permission_message(path: str) -> str:
    """目录不可写时的说明：当前用户、路径、需要写权限。"""
    user = current_account() or t("当前用户")
    return t(
        "当前用户 {user} 不能写入 {path}。需要该目录的写权限；"
        "请让运维授权，或改用有权限的账号执行写入。",
        user=user, path=path)


def file_writable(path: str) -> bool:
    """已存在的文件看自身写权限；文件还不存在时看所在目录。"""
    if not path:
        return False
    try:
        if os.path.exists(path):
            return os.access(path, os.W_OK)
    except OSError:
        return False
    return directory_writable(os.path.dirname(path) or path)


def file_readable(path: str) -> bool:
    """当前用户能否读取该文件。目录不可进入时 ``isfile`` 会失败，一并视为不可读。"""
    if not path:
        return False
    try:
        return os.path.isfile(path) and os.access(path, os.R_OK)
    except OSError:
        return False


def file_write_permission_message(path: str) -> str:
    """文件不可写时的说明：当前用户、路径、需要写权限。"""
    user = current_account() or t("当前用户")
    return t(
        "当前用户 {user} 不能写入 {path}。需要该文件的写权限；"
        "请让运维授权，或改用有权限的账号执行写入。",
        user=user, path=path)


def read_permission_message(path: str) -> str:
    """文件不可读时的说明：当前用户、路径、需要读权限。"""
    user = current_account() or t("当前用户")
    return t(
        "当前用户 {user} 不能读取 {path}。需要该文件的读权限；"
        "请让运维授权，或改用有权限的账号执行。",
        user=user, path=path)


def is_permission_error(err: BaseException) -> bool:
    if isinstance(err, PermissionError):
        return True
    return isinstance(err, OSError) and getattr(err, "errno", None) in (1, 13)
