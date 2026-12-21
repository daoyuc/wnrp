# -*- coding: utf-8 -*-
"""vhost ↔ PHP 端口映射与一键同步。

站点配置目录（主配置 / vhost 写入目录）跟随 NginxManager 推导出的
「实际生效」布局，而非写死 WNRP_ROOT：Windows/自定义 root 布局用
<prefix>/conf，Homebrew 布局用 <prefix>（/opt/homebrew/etc/nginx）。

- 解析主配置 nginx.conf 与 vhost/*.conf 中的 server 块，提取
  server_name / root / fastcgi_pass 端口，并通过 Config.ports 反查 PHP 版本；
- sync_port() 一键替换所有引用旧端口的 fastcgi_pass，随后 nginx -t 校验，
  校验失败自动还原备份，杜绝「改坏配置导致站点全挂」；
- include_status() 自动检测「生效 nginx.conf 是否 include 了站点目录」，
  ensure_include() 未覆盖时注入绝对路径 include（经备份，可回滚）。
"""
import getpass
import os
import re

from dataclasses import dataclass

from . import file_backup
from . import nginx_layout as nl
from .config import Config
from .i18n import t
from .nginx_manager import NginxManager

# 域名：允许单标签(localhost/foo)、FQDN、以及开头的通配符 *.xxx
_RE_DOMAIN = re.compile(
    r"^(?:\*\.)?(?:[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?\.)*"
    r"[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?$"
)
# 匹配行首（可带缩进）fastcgi_pass 指向本机端口，保留行尾注释
_RE_FCGI_LOCAL = re.compile(r"^(\s*)fastcgi_pass\s+127\.0\.0\.1:(\d+)(\s*;.*)$", re.M)
# 任意 fastcgi_pass 目标（TCP / unix socket / upstream），用于站点级切换 PHP
_RE_FCGI_ANY = re.compile(r"^(\s*)fastcgi_pass\s+(\S+)(\s*;.*)$", re.M)
# 块内任意位置出现的 fastcgi_pass 目标（用于判断指向 upstream 名称）
_RE_FCGI_TARGET = re.compile(r"^\s*fastcgi_pass\s+(\S+)\s*;", re.M)
_RE_SERVER_NAME = re.compile(r"^\s*server_name\s+(.+?)\s*;\s*$", re.M)
_RE_ROOT = re.compile(r"^\s*root\s+(.+?)\s*;\s*$", re.M)
_RE_SERVER_KEYWORD = re.compile(r"\bserver\s*$")
_RE_LINE_COMMENT = re.compile(r"#[^\n]*")
# 行首 include 指令（目标到分号前，可带引号）
_RE_INCLUDE = re.compile(r"^\s*include\s+(\S+)\s*;", re.M)


# --------------------------------------------------------------------- #
# 站点命名与路径（CLI 与 GUI 向导共用；此处实现，避免两处各写一份漂移）
# --------------------------------------------------------------------- #
def valid_domain(name: str) -> bool:
    """域名是否可用作 server_name（允许单标签与开头通配符，拒绝空串与连续短横线）。"""
    return bool(name and _RE_DOMAIN.match(name) and "--" not in name)


def safe_conf_base(domain: str) -> str:
    """由域名得到安全文件名主体（过滤非法字符，去掉首尾 . _ -；空结果回退 site）。

    例：``*.dev.test`` → ``dev.test``（通配符与点被过滤后仅剩合法字符）。
    """
    s = re.sub(r"[^A-Za-z0-9._-]", "_", domain).strip("._-")
    return s or "site"


def nginx_path(p: str) -> str:
    """把路径转成 nginx 配置里要求的正斜杠写法。"""
    return p.replace("\\", "/")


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


def is_permission_error(err: BaseException) -> bool:
    if isinstance(err, PermissionError):
        return True
    return isinstance(err, OSError) and getattr(err, "errno", None) in (1, 13)


@dataclass
class VhostEntry:
    """一个 server 块的解析结果。"""

    server_name: str  # 全部域名，空格分隔
    file: str  # 配置文件绝对路径
    root: str = ""
    port: int | None = None  # fastcgi_pass 指向的本机端口；无 PHP 处理/指向 upstream 时为 None
    php_version: str | None = None  # 反查到的 PHP 版本名（可多个，逗号分隔）
    note: str = ""  # 异常说明（如端口未映射到任何版本）
    conf_dir: str = ""  # 主配置所在目录（相对展示基准）；空则显示绝对路径
    disabled: bool = False  # 配置文件是否被重命名为 .conf.disabled（不参与 nginx 加载）

    @property
    def file_rel(self) -> str:
        """相对主配置所在目录的展示路径；不在其下则原样返回。"""
        if not self.conf_dir:
            return self.file
        rel = os.path.relpath(self.file, self.conf_dir)
        return rel if not rel.startswith("..") else self.file


class VhostManager:
    """nginx vhost 扫描与端口一键同步。"""

    DISABLED_SUFFIX = ".disabled"  # 禁用站点：配置改名 <name>.conf.disabled（不参与 include）

    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self.nginx = NginxManager(self.config)

    # ------------------------------------------------------------------ #
    # 站点目录（派生自实际生效的 nginx 布局，而非硬编码 WNRP_ROOT）
    # ------------------------------------------------------------------ #
    @property
    def conf_dir(self) -> str:
        """实际生效主配置所在目录（扫描 / 相对展示基准）。"""
        return self.nginx.site_base

    @property
    def main_conf(self) -> str:
        """实际生效主配置 nginx.conf 的绝对路径。"""
        return self.nginx.main_conf

    @property
    def vhost_dir(self) -> str:
        """Gearbox 生成的站点配置文件目录（须被主配置 include 才会加载）。"""
        return self.nginx.vhost_dir

    # ------------------------------------------------------------------ #
    # 扫描
    # ------------------------------------------------------------------ #
    def scan_files(self, include_disabled: bool = False) -> list[str]:
        """返回需扫描的配置文件：生效主配置 nginx.conf + 站点目录 *.conf。

        include_disabled=True 时额外包含被禁用的站点：
        - vhost/conf.d：``<name>.conf.disabled``；
        - sites-enabled 布局：sites-available 下仍是 ``.conf``，靠缺 symlink 判定禁用。
        """
        files: list[str] = []
        if os.path.exists(self.main_conf):
            files.append(self.main_conf)
        layout = self.nginx.layout
        if os.path.isdir(self.vhost_dir):
            for f in sorted(os.listdir(self.vhost_dir)):
                path = os.path.join(self.vhost_dir, f)
                if f.endswith(".conf"):
                    if include_disabled or nl.is_site_enabled(layout, path):
                        files.append(path)
                    elif layout.manages_symlink:
                        # symlink 布局：未启用也保留 .conf 文件名，仅在 include_disabled 时收录
                        pass
                elif include_disabled and f.endswith(".conf" + self.DISABLED_SUFFIX):
                    files.append(path)
        return files

    def port_to_versions(self) -> dict[int, list[str]]:
        """端口 -> 配置了该端口的 PHP 版本名列表（含默认端口）。"""
        mapping: dict[int, list[str]] = {}
        for name, port in self.config.ports.items():
            mapping.setdefault(port, []).append(name)
        return mapping

    def scan(self, include_disabled: bool = False) -> list[VhostEntry]:
        """扫描全部 server 块并反查端口对应 PHP 版本。

        include_disabled=True 时一并返回已禁用站点（disabled=True，界面可置灰并允许重新启用）。
        """
        port_versions = self.port_to_versions()
        entries: list[VhostEntry] = []
        for path in self.scan_files(include_disabled=include_disabled):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()
            except OSError:
                continue
            layout = self.nginx.layout
            for block in _iter_server_blocks(text):
                entry = _parse_block(block, path, port_versions, self.conf_dir)
                if path.endswith(self.DISABLED_SUFFIX):
                    entry.disabled = True
                elif layout.manages_symlink:
                    entry.disabled = not nl.is_site_enabled(layout, path)
                else:
                    entry.disabled = False
                entries.append(entry)
        return entries

    def entries_with_port(self, port: int) -> list[VhostEntry]:
        """返回 fastcgi_pass 引用指定端口的所有 server 条目。"""
        return [e for e in self.scan() if e.port == port]

    # ------------------------------------------------------------------ #
    # 一键同步
    # ------------------------------------------------------------------ #
    def _find_files_with_port(self, port: int) -> list[str]:
        """扫描全部配置文件，返回引用指定端口的文件绝对路径列表。"""
        pattern = re.compile(
            r"^(\s*)fastcgi_pass\s+127\.0\.0\.1:" + str(port) + r"(\s*;.*)$", re.M
        )
        found: list[str] = []
        for path in self.scan_files():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    if pattern.search(f.read()):
                        found.append(path)
            except OSError:
                continue
        return found

    def sync_port(self, old_port: int, new_port: int,
                  files: list[str] | None = None) -> list[dict]:
        """一键同步：将所有引用 old_port 的 fastcgi_pass 替换为 new_port。

        每个文件先备份为 <file>.bak，全部替换后执行 nginx -t 校验；
        校验失败自动还原所有备份（成功则保留 .bak 便于手动回滚）。
        返回每文件结果：[{file, replaced, ok, message, backup}]。
        """
        if old_port == new_port:
            return [{"file": f, "replaced": 0, "ok": True,
                     "message": t("端口未变化，跳过"), "backup": None}
                    for f in (files or self._find_files_with_port(old_port))]
        files = files if files is not None else self._find_files_with_port(old_port)
        if not files:
            return []
        applied: list[tuple[str, str, int]] = []  # (path, backup, replaced)
        results: list[dict] = []
        try:
            for path in files:
                try:
                    replaced, backup = self._replace_in_file(path, old_port, new_port)
                    applied.append((path, backup, replaced))
                except OSError as e:
                    results.append({"file": path, "replaced": 0, "ok": False,
                                    "message": t("写入失败：{err}", err=e), "backup": None})
            output = self.nginx.test_config()
            ok = "successful" in output.lower() and "failed" not in output.lower()
            for path, backup, replaced in applied:
                if ok:
                    results.append({"file": path, "replaced": replaced, "ok": True,
                                    "message": t("已同步，备份保留于 .bak"), "backup": backup})
                else:
                    file_backup.restore(backup, path)
                    results.append({"file": path, "replaced": replaced, "ok": False,
                                    "message": t("nginx -t 校验失败，已自动还原：{output}",
                                                 output=output),
                                    "backup": None})
        except Exception as e:  # noqa: BLE001 —— 兜底还原已写文件
            for path, backup, _ in applied:
                file_backup.restore(backup, path)
            if not results:
                results.append({"file": "", "replaced": 0, "ok": False,
                                "message": t("同步过程异常：{err}", err=e), "backup": None})
        return results

    def _replace_in_file(self, path: str, old_port: int, new_port: int) -> tuple[int, str]:
        """备份并替换单个文件中引用 old_port 的 fastcgi_pass。返回 (替换数, 备份路径)。"""
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        backup = file_backup.backup(path)

        changed = 0

        def _sub(m: re.Match) -> str:
            nonlocal changed
            if int(m.group(2)) == old_port:
                changed += 1
                return f"{m.group(1)}fastcgi_pass 127.0.0.1:{new_port}{m.group(3)}"
            return m.group(0)

        new_text = _RE_FCGI_LOCAL.sub(_sub, text)
        count = changed  # 只统计真正改动的行，而不是命中的 fastcgi 行总数
        if count:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(new_text)
        return count, backup

    # ------------------------------------------------------------------ #
    # 新建站点（向导用）
    # ------------------------------------------------------------------ #
    def ensure_vhost_dir(self) -> None:
        """确保站点目录存在。"""
        try:
            os.makedirs(self.vhost_dir, exist_ok=True)
        except OSError:
            pass

    def write_blocker(self) -> str:
        """站点目录当前不可写时返回说明，可写则返回空串。"""
        dirs = [self.vhost_dir] if self.vhost_dir else []
        try:
            enabled = self.nginx.enabled_dir or ""
        except Exception:  # noqa: BLE001
            enabled = ""
        if enabled and enabled not in dirs:
            dirs.append(enabled)
        for directory in dirs:
            if not directory_writable(directory):
                return write_permission_message(directory)
        return ""

    def write_vhost(self, filename: str, content: str) -> dict:
        """把站点配置写入站点目录/<filename>。

        已存在时先备份为 <filename>.bak（不覆盖删除）。
        Debian sites-enabled 布局还会确保 sites-enabled 下有相对 symlink。
        返回 {path, existed, backup, ok, message, enabled_link, link_changed}。
        """
        path = os.path.join(self.vhost_dir, filename)
        backup = None
        existed = os.path.exists(path)
        blocked = self.write_blocker()
        if blocked:
            return {"path": path, "existed": existed, "backup": backup,
                    "ok": False, "message": blocked,
                    "enabled_link": "", "link_changed": False}
        self.ensure_vhost_dir()
        existed = os.path.exists(path)
        try:
            if existed:
                backup = file_backup.backup(path)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(content)
        except OSError as e:
            message = (write_permission_message(self.vhost_dir)
                       if is_permission_error(e) else t("写入失败：{err}", err=e))
            return {"path": path, "existed": existed, "backup": backup,
                    "ok": False, "message": message,
                    "enabled_link": "", "link_changed": False}
        link_res = nl.ensure_enabled_link(self.nginx.layout, path)
        if not link_res.get("ok"):
            enabled = ""
            try:
                enabled = self.nginx.enabled_dir or ""
            except Exception:  # noqa: BLE001
                enabled = ""
            err = link_res.get("message") or ""
            if enabled and not directory_writable(enabled):
                message = write_permission_message(enabled)
            else:
                message = t("已写入配置，但启用 symlink 失败：{err}", err=err)
            return {"path": path, "existed": existed, "backup": backup,
                    "ok": False, "message": message,
                    "enabled_link": link_res.get("path") or "",
                    "link_changed": False}
        return {"path": path, "existed": existed, "backup": backup,
                "ok": True, "message": t("已写入"),
                "enabled_link": link_res.get("path") or "",
                "link_changed": bool(link_res.get("changed"))}

    # ------------------------------------------------------------------ #
    # 站点级操作（启用/禁用、切换 PHP 版本）
    # ------------------------------------------------------------------ #
    @staticmethod
    def site_url(entry: VhostEntry) -> str:
        """站点首选访问地址（跳过泛解析域名）；无可用域名返回空串。"""
        for d in entry.server_name.split():
            if d and not d.startswith("*."):
                return "http://" + d
        return ""

    def set_site_enabled(self, path: str, enabled: bool) -> dict:
        """启用 / 禁用站点。

        - vhost / conf.d：重命名 ``<name>.conf`` ↔ ``<name>.conf.disabled``；
        - sites-enabled：只动 symlink，sites-available 文件保留。

        返回 {ok, path, message}；nginx -t 失败时自动还原。
        """
        layout = self.nginx.layout
        if layout.manages_symlink:
            return self._set_site_enabled_symlink(path, enabled)
        disabled = path.endswith(self.DISABLED_SUFFIX)
        if enabled and not disabled:
            return {"ok": True, "path": path, "message": t("站点已处于启用状态")}
        if not enabled and disabled:
            return {"ok": True, "path": path, "message": t("站点已处于禁用状态")}
        target = (path[: -len(self.DISABLED_SUFFIX)] if disabled
                  else path + self.DISABLED_SUFFIX)
        if os.path.exists(target):
            return {"ok": False, "path": path,
                    "message": t("目标文件已存在，无法重命名：{path}", path=target)}
        conf_dir = os.path.dirname(path) or path
        if not directory_writable(conf_dir):
            return {"ok": False, "path": path,
                    "message": write_permission_message(conf_dir)}
        try:
            os.rename(path, target)
        except OSError as e:
            message = (write_permission_message(conf_dir)
                       if is_permission_error(e) else t("重命名失败：{err}", err=e))
            return {"ok": False, "path": path, "message": message}
        output = (self.nginx.test_config() or "").strip()
        if output and "failed" in output.lower():
            try:
                os.rename(target, path)  # 校验失败 → 改回原名
            except OSError:
                pass
            return {"ok": False, "path": path,
                    "message": t("nginx -t 校验失败，已还原：{output}", output=output)}
        verb = t("已启用") if enabled else t("已禁用")
        return {"ok": True, "path": target, "message": f"{verb}：{os.path.basename(target)}"}

    def _set_site_enabled_symlink(self, path: str, enabled: bool) -> dict:
        """Debian：用 sites-enabled symlink 启用 / 禁用。"""
        layout = self.nginx.layout
        currently = nl.is_site_enabled(layout, path)
        if enabled and currently:
            return {"ok": True, "path": path, "message": t("站点已处于启用状态")}
        if not enabled and not currently:
            return {"ok": True, "path": path, "message": t("站点已处于禁用状态")}
        enabled_dir = layout.enabled_dir or ""
        if enabled_dir and not directory_writable(enabled_dir):
            return {"ok": False, "path": path,
                    "message": write_permission_message(enabled_dir)}
        if enabled:
            res = nl.ensure_enabled_link(layout, path)
        else:
            res = nl.remove_enabled_link(layout, path)
        if not res.get("ok"):
            err = res.get("message") or ""
            if enabled_dir and not directory_writable(enabled_dir):
                message = write_permission_message(enabled_dir)
            else:
                message = t("启用状态切换失败：{err}", err=err)
            return {"ok": False, "path": path, "message": message}
        output = (self.nginx.test_config() or "").strip()
        if output and "failed" in output.lower():
            # 还原：启用失败则摘链，禁用失败则补回
            if enabled:
                nl.remove_enabled_link(layout, path)
            else:
                nl.ensure_enabled_link(layout, path)
            return {"ok": False, "path": path,
                    "message": t("nginx -t 校验失败，已还原：{output}", output=output)}
        verb = t("已启用") if enabled else t("已禁用")
        return {"ok": True, "path": path,
                "message": f"{verb}：{os.path.basename(path)}"}

    def set_site_php(self, path: str, server_name: str, new_port: int | None = None,
                     *, socket: str = "", fastcgi_pass: str = "") -> dict:
        """把指定 server 块的 fastcgi_pass 改为目标 PHP（端口或 unix socket）。

        只改目标 server 块（同文件多 server 时互不影响）；改前备份 .bak，
        nginx -t 失败自动还原。返回 {ok, message, backup}。
        """
        if fastcgi_pass:
            target_pass = fastcgi_pass.strip()
        elif socket:
            target_pass = f"unix:{socket.strip()}"
        elif new_port is not None:
            target_pass = f"127.0.0.1:{int(new_port)}"
        else:
            return {"ok": False, "backup": None,
                    "message": t("未指定 PHP 端口或 socket")}
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            return {"ok": False, "message": t("读取失败：{err}", err=e), "backup": None}

        matches = []
        for start, end, block in _iter_server_spans(text):
            m = _RE_SERVER_NAME.search(block)
            if m and m.group(1).strip() == server_name:
                matches.append((start, end, block))
        if not matches:
            return {"ok": False, "backup": None,
                    "message": t("未在 {file} 中找到 server_name 为 {name} 的 server 块",
                                 file=os.path.basename(path), name=server_name)}

        def _sub(m: re.Match) -> str:
            return f"{m.group(1)}fastcgi_pass {target_pass}{m.group(3)}"

        updates = []
        total_count = 0
        for start, end, block in matches:
            new_block, count = _RE_FCGI_ANY.subn(_sub, block)
            if count > 0:
                updates.append((start, end, new_block))
                total_count += count
        if total_count == 0:
            return {"ok": False, "backup": None,
                    "message": t("该站点没有 fastcgi_pass"
                                 "（静态 / 纯前端站点无需指定 PHP 版本）")}
        conf_dir = os.path.dirname(path) or path
        if not directory_writable(conf_dir):
            return {"ok": False, "backup": None,
                    "message": write_permission_message(conf_dir)}
        new_text = text
        for start, end, new_block in reversed(updates):
            new_text = new_text[:start] + new_block + new_text[end:]
        backup = ""
        try:
            backup = file_backup.backup(path)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(new_text)
        except OSError as e:
            message = (write_permission_message(os.path.dirname(path) or path)
                       if is_permission_error(e) else t("写入失败：{err}", err=e))
            return {"ok": False, "backup": backup, "message": message}
        output = self.nginx.test_config()
        ok = "successful" in output.lower() and "failed" not in output.lower()
        if not ok:
            file_backup.restore(backup, path)
            return {"ok": False, "backup": None,
                    "message": t("nginx -t 校验失败，已自动还原：{output}", output=output)}
        return {"ok": True, "backup": backup,
                "message": t("已将 {name} 的 PHP 后端改为 {target}，备份保留于 .bak",
                             name=server_name, target=target_pass)}

    # ------------------------------------------------------------------ #
    # include 自动检测 / 补全（针对「实际生效的 nginx.conf」）
    # ------------------------------------------------------------------ #
    def include_status(self) -> dict:
        """检测生效 nginx.conf 是否已 include Gearbox 站点目录。

        返回 {covered, main_conf, vhost_dir, reason, lines}：
        - covered=True：站点目录已被主配置加载（新站点写入即可生效）；
        - 否则 reason 说明为何未加载（主配置缺失 / http 块缺失 / 尚未 include）。
        """
        info = {"covered": False, "main_conf": self.main_conf,
                "vhost_dir": self.vhost_dir, "reason": "", "lines": []}
        if not os.path.exists(self.main_conf):
            info["reason"] = t("未找到生效主配置：{path}\n站点不会被 nginx 加载",
                               path=self.main_conf)
            return info
        try:
            with open(self.main_conf, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            info["reason"] = t("读取主配置失败：{err}", err=e)
            return info
        http = _http_block_text(_strip_comments(text))
        if http is None:
            info["reason"] = t("主配置 {path} 中未找到 http 块，无法确认站点加载",
                               path=self.main_conf)
            return info
        targets = [m.group(1).strip().strip('"').strip("'") for m in _RE_INCLUDE.finditer(http)]
        info["lines"] = targets
        layout = self.nginx.layout
        info["layout"] = layout.kind
        # 覆盖目录：写入目录；Debian 另认 sites-enabled（主配置通常 include 它）
        covered_dirs = {os.path.normpath(self.vhost_dir)}
        if layout.enabled_dir:
            covered_dirs.add(os.path.normpath(layout.enabled_dir))
        conf_root = os.path.normpath(self.conf_dir)
        for target in targets:
            # 注意：变量名不要用 t —— 会遮蔽 i18n 的 t() 翻译函数（历史缺陷）
            head = target.split("*")[0].rstrip("/") or target.rstrip("/")
            if not head:
                continue
            full = head if os.path.isabs(head) else os.path.join(conf_root, head)
            if os.path.normpath(full) in covered_dirs:
                info["covered"] = True
                break
        if not info["covered"]:
            cur = "、".join(targets) or t("（无）")
            info["reason"] = (t("生效主配置 {main} 尚未 include 站点目录：{vhost}\n"
                                "当前 http 块 include：{cur}",
                                main=self.main_conf, vhost=self.vhost_dir, cur=cur))
        return info

    def include_exists(self) -> bool:
        """是否已 include 站点目录（兼容旧调用）。"""
        return bool(self.include_status()["covered"])

    def ensure_include(self) -> dict:
        """若生效 nginx.conf 未 include 站点目录，在 http 块内自动补一行（绝对路径）。

        发行版 sites-enabled / conf.d 布局**不**自动改主配置（避免与包管理器冲突），
        未覆盖时只报告。自定义 vhost 布局仍自动注入。

        改前备份 nginx.conf → <name>.bak。返回
        {changed, ok, message, backup}。校验失败回滚由调用方（向导）负责。
        """
        status = self.include_status()
        if status["covered"]:
            return {"changed": False, "ok": True,
                    "message": t("生效 nginx.conf 已 include 站点目录，无需修改"), "backup": None}
        layout = self.nginx.layout
        if layout.kind in (nl.LAYOUT_SITES, nl.LAYOUT_CONFD):
            expect = layout.enabled_dir or self.vhost_dir
            return {"changed": False, "ok": False,
                    "message": t(
                        "发行版布局（{kind}）下主配置应已 include {path}；"
                        "Gearbox 不自动改发行版 nginx.conf，请运维确认 include 后重试",
                        kind=layout.kind, path=expect),
                    "backup": None}
        if not os.path.exists(self.main_conf):
            return {"changed": False, "ok": False,
                    "message": t("未找到生效主配置 {path}，无法自动补 include，请手动配置",
                                 path=self.main_conf),
                    "backup": None}
        try:
            with open(self.main_conf, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            return {"changed": False, "ok": False,
                    "message": t("读取失败：{err}", err=e), "backup": None}

        close_idx = _find_http_close_index(text)
        if close_idx is None:
            return {"changed": False, "ok": False,
                    "message": t("未在生效 nginx.conf 中找到 http 块，无法自动补 include"),
                    "backup": None}
        conf_dir = os.path.dirname(self.main_conf) or self.main_conf
        if not directory_writable(conf_dir):
            return {"changed": False, "ok": False,
                    "message": write_permission_message(conf_dir), "backup": None}
        try:
            backup = file_backup.backup(self.main_conf)
        except OSError as e:
            message = (write_permission_message(conf_dir)
                       if is_permission_error(e) else t("备份失败：{err}", err=e))
            return {"changed": False, "ok": False,
                    "message": message, "backup": None}
        include_dir = nginx_path(self.vhost_dir)
        insert = (f"\n    # Gearbox: 自动加载站点目录 {include_dir} 下的配置\n"
                  f"    include {include_dir}/*.conf;\n")
        new_text = text[:close_idx] + insert + text[close_idx:]
        try:
            with open(self.main_conf, "w", encoding="utf-8", newline="") as f:
                f.write(new_text)
        except OSError as e:
            message = (write_permission_message(conf_dir)
                       if is_permission_error(e) else t("写入失败：{err}", err=e))
            return {"changed": False, "ok": False,
                    "message": message, "backup": backup}
        return {"changed": True, "ok": True,
                "message": t("已自动在 http 块补上 include {path}/*.conf", path=include_dir),
                "backup": backup}


# --------------------------------------------------------------------- #
# 文本解析工具
# --------------------------------------------------------------------- #

def _strip_comments(text: str) -> str:
    """行注释替换为等长空格，保持坐标一致。"""
    return _RE_LINE_COMMENT.sub(lambda m: " " * len(m.group(0)), text)


def _find_http_close_index(text: str) -> int | None:
    """返回 http 块闭合 '}' 在原文中的下标；未找到返回 None。"""
    no_comment = _strip_comments(text)
    m = re.search(r"\bhttp\s*\{", no_comment)
    if not m:
        return None
    open_idx = no_comment.find("{", m.start())
    depth = 0
    n = len(no_comment)
    i = open_idx
    while i < n:
        c = no_comment[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _http_block_text(no_comment: str) -> str | None:
    """返回 http 块文本切片（含首尾大括号）；未找到 http 块返回 None。"""
    m = re.search(r"\bhttp\s*\{", no_comment)
    if not m:
        return None
    open_idx = no_comment.find("{", m.start())
    depth = 0
    n = len(no_comment)
    i = open_idx
    while i < n:
        c = no_comment[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return no_comment[open_idx:i + 1]
        i += 1
    return None


def _iter_server_spans(text: str):
    """按大括号匹配切分所有 server 块（支持嵌套 location、忽略行注释）。

    yield (start, end, block_text)：server 块在**原文**中的字符区间 [start, end) 与切片。
    """
    # 行注释替换为等长空格，保持原始坐标一致
    no_comment = _RE_LINE_COMMENT.sub(lambda m: " " * len(m.group(0)), text)
    n = len(no_comment)
    i = 0
    while i < n:
        brace = no_comment.find("{", i)
        if brace == -1:
            break
        # 确认该 { 是 server 块入口：{ 之前同行为 server 关键字
        line_start = no_comment.rfind("\n", 0, brace) + 1
        prefix = no_comment[line_start:brace].strip()
        if not _RE_SERVER_KEYWORD.search(prefix):
            i = brace + 1
            continue
        # 从 { 起匹配大括号（处理嵌套 location 块）
        depth = 1
        j = brace + 1
        while j < n and depth > 0:
            c = no_comment[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            j += 1
        if depth > 0:
            break  # 括号未闭合，文件损坏，终止扫描
        block_end = j  # 闭合 } 之后的位置
        yield line_start, block_end, text[line_start:block_end]
        i = block_end


def _iter_server_blocks(text: str):
    """只 yield server 块切片（_iter_server_spans 的便捷包装）。"""
    for _start, _end, block in _iter_server_spans(text):
        yield block


def _parse_block(block: str, path: str, port_versions: dict[int, list[str]],
                 conf_dir: str = "") -> VhostEntry:
    """解析单个 server 块文本为 VhostEntry。"""
    m = _RE_SERVER_NAME.search(block)
    server_name = m.group(1).strip() if m else "(无 server_name)"
    m_root = _RE_ROOT.search(block)
    root = m_root.group(1).strip().strip('"') if m_root else ""

    # fastcgi_pass 指向本机端口则记录，指向 upstream 名称等则不解析
    port: int | None = None
    for mf in _RE_FCGI_TARGET.finditer(block):
        target = mf.group(1).strip()
        mm = re.match(r"^127\.0\.0\.1:(\d+)$", target)
        if mm:
            port = int(mm.group(1))
            break

    versions = port_versions.get(port, []) if port else []
    php_version = ", ".join(versions) if versions else None
    note = t("端口 {port} 未映射到任何 PHP 版本", port=port) if port and not versions else ""
    return VhostEntry(
        server_name=server_name, file=path, root=root,
        port=port, php_version=php_version, note=note,
        conf_dir=conf_dir,
    )
