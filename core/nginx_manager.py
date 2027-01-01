# -*- coding: utf-8 -*-
"""Nginx 管理：启动 / 停止 / 重载 / 配置检查 / 状态与版本获取。

跨平台：
- Windows：C:\\wnrp\\nginx\\nginx.exe，命令带 `-p C:/wnrp/nginx`（与现有脚本一致）；
- macOS / Linux：优先 WNRP_ROOT/nginx/nginx（自定义 relocatable 版，同样带 -p）；
  其次自动发现 Homebrew nginx（前缀无 -p，使用编译期默认配置
  /opt/homebrew/etc/nginx/nginx.conf）。
状态判定：Windows 用 tasklist；posix 用一次 ps 全量快照按命令行匹配，
只统计本安装（路径/前缀命中）的 nginx 进程。
"""
import os
import re
import time

from . import nginx_layout as nl
from . import process_utils as pu
from .config import IS_WIN, WNRP_ROOT, brew_prefixes
from .i18n import t

# Windows / 自定义目录布局
ROOT_NGINX = os.path.join(WNRP_ROOT, "nginx")

#: nginx -t 的 emerg 行（含时间戳前缀）
_RE_EMERG = re.compile(r"\[emerg\]", re.I)


def _nonroot_permission_test_ok(code: int, text: str) -> bool:
    """非 root 跑发行版 ``nginx -t`` 时，配置语法已通过、失败只因权限。

    Debian/Ubuntu 上普通用户执行 ``nginx -t`` 会依次撞上
    ``/run/nginx.pid``、``/var/log/nginx/*.log``、绑定 80 端口的
    ``Permission denied``。语法本身是过的（输出含 ``syntax is ok``），
    真正以 root / systemd 拉起时 ``sudo nginx -t`` 也能通过。把这类
    结果当成配置失败会让建站 / 切 PHP / 配额写入全部回滚。
    """
    if code == 0:
        return False
    low = (text or "").lower()
    if "syntax is ok" not in low:
        return False
    emerg = [ln for ln in (text or "").splitlines() if _RE_EMERG.search(ln)]
    if not emerg:
        return False
    return all("permission denied" in ln.lower() or "(13:" in ln for ln in emerg)


def _syntax_ok_success_text(main_conf: str) -> str:
    """给依赖 ``successful`` / 不含 ``failed`` 的调用方一条可通过的校验文本。"""
    path = main_conf or "nginx.conf"
    return (
        f"nginx: the configuration file {path} syntax is ok\n"
        f"nginx: configuration file {path} test is successful"
    )


def _locate_nginx() -> tuple[str, str, str]:
    """返回 (exe, 配置目录/前缀, mode)。mode: 'root'（WNRP 布局，用 -p）| 'brew'。"""
    if IS_WIN:
        return os.path.join(ROOT_NGINX, "nginx.exe"), ROOT_NGINX, "root"
    exe = os.path.join(ROOT_NGINX, "nginx")
    if os.path.exists(exe):
        return exe, ROOT_NGINX, "root"
    for prefix in brew_prefixes():
        for cand in (os.path.join(prefix, "bin", "nginx"),
                     os.path.join(prefix, "opt", "nginx", "bin", "nginx")):
            if os.path.exists(cand):
                return os.path.realpath(cand), os.path.join(prefix, "etc", "nginx"), "brew"
    # 均未找到：返回自定义布局路径，启动时报「未找到」并给出提示
    return exe, ROOT_NGINX, "root"


def _locate_system_nginx() -> tuple[str, str]:
    """systemd 环境下从 PATH 找系统 nginx，并从 `nginx -V` 解析编译期配置路径。"""
    import shutil
    exe = shutil.which("nginx") or ""
    prefix = ""
    if exe:
        _code, _out, err = pu.run_cmd([exe, "-V"], timeout=10)
        m = re.search(r"--conf-path=(\S+)", err or _out or "")
        if m:
            prefix = os.path.dirname(m.group(1))
    return exe, prefix


class NginxManager:
    def __init__(self, config=None):
        self.config = config
        self.exe, self.prefix, self.mode = _locate_nginx()
        # Linux 服务器常见「系统包安装的 nginx」：不在 WNRP 布局、也不是 brew，
        # 用 PATH 里的 nginx 与 nginx -V 的配置路径补齐，保证 nginx -t / include 可用
        if not os.path.exists(self.exe) and not IS_WIN:
            sys_exe, sys_prefix = _locate_system_nginx()
            if sys_exe:
                self.exe, self.prefix, self.mode = sys_exe, sys_prefix, "system"

    def _systemd_unit(self):
        from . import systemd_service
        return systemd_service.unit_for("nginx", self.config)

    @property
    def conf_dir(self) -> str:
        """配置文件所在目录（UI 展示 / 打开用）。"""
        return self.prefix

    # ------------------------------------------------------------------ #
    # 站点配置目录推导（唯一事实来源，供 vhost 写入 / include / 扫描共用）
    # ------------------------------------------------------------------ #
    @property
    def site_base(self) -> str:
        """Gearbox 站点管理基准目录 = 实际生效主配置所在目录：
        - root/Windows 布局（nginx 带 `-p <prefix>`）：主配置默认读
          <prefix>/conf/nginx.conf → 基准 = <prefix>/conf；
        - brew / system 布局（无 -p）：主配置默认读 <prefix>/nginx.conf → 基准 = <prefix>。
        """
        if IS_WIN or self.mode == "root":
            return os.path.join(self.prefix, "conf")
        return self.prefix

    @property
    def main_conf(self) -> str:
        """当前实际生效的 nginx.conf（Gearbox 视角，也用于 include 注入/检测）。"""
        return os.path.join(self.site_base, "nginx.conf")

    @property
    def layout(self) -> nl.NginxSiteLayout:
        """站点目录布局（Debian sites-enabled / RHEL conf.d / Gearbox vhost）。"""
        setting = "auto"
        if self.config is not None:
            try:
                setting = str(self.config.get_setting(nl.LAYOUT_KEY, "auto") or "auto")
            except (AttributeError, TypeError):
                setting = "auto"
        return nl.detect(
            self.prefix, self.site_base, setting=setting, mode=self.mode)

    @property
    def vhost_dir(self) -> str:
        """Gearbox 生成站点配置的目录（写入后需被主配置 include / symlink）。"""
        return self.layout.available_dir

    @property
    def enabled_dir(self) -> str:
        """Debian sites-enabled 目录；其它布局为空串。"""
        return self.layout.enabled_dir or ""

    # ------------------------------------------------------------------ #
    # nginx 日志目录（UI 日志面板共用，唯一事实来源）
    # ------------------------------------------------------------------ #
    _LOG_FILE_RE = re.compile(r"^\s*(?:error_log|access_log)\s+([^\s;]+)", re.MULTILINE)

    @property
    def logs_dir(self) -> str:
        """实际生效的 nginx 日志目录（access/error 所在目录）。

        候选顺序：主配置 error_log/access_log 显式写出的**绝对路径**所在目录 →
        布局默认落点（root/Windows 带 -p：<prefix>/logs；brew 编译期默认：
        <brew_root>/var/log/nginx）。返回第一个已存在的目录，全不存在时
        返回首个候选，便于 UI 展示「目录缺失」而非崩溃。
        """
        cands = self._log_dir_candidates()
        for d in cands:
            if os.path.isdir(d):
                return d
        return cands[0]

    def _log_dir_candidates(self) -> list[str]:
        cands: list[str] = []
        # 主配置显式指定的绝对日志路径最可信（可覆盖编译期默认），排最前
        try:
            with open(self.main_conf, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            text = ""
        seen: set[str] = set()
        for m in self._LOG_FILE_RE.finditer(text):
            p = m.group(1)
            if p.startswith(("/", "~")) or re.match(r"^[A-Za-z]:[\\/]", p):
                d = os.path.dirname(os.path.expanduser(p))
                if d and d not in seen:
                    seen.add(d)
                    cands.append(d)
        # 布局默认落点（对应二进制编译期 --error-log-path/--http-log-path 常规值）
        if IS_WIN or self.mode == "root":
            cands.append(os.path.join(self.prefix, "logs"))
        if self.mode == "brew":
            # prefix 形如 /opt/homebrew/etc/nginx，brew 根需再上溯两级（/opt/homebrew）
            if self.prefix.endswith("/etc/nginx"):
                brew_root = self.prefix[: -len("/etc/nginx")]
            else:
                brew_root = os.path.dirname(os.path.dirname(self.prefix))
            cands.append(os.path.join(brew_root, "var", "log", "nginx"))
        if self.mode == "system":
            cands.append("/var/log/nginx")
        return cands

    # ------------------------------------------------------------------ #
    def _cmd(self, extra: list[str]) -> list[str]:
        """拼完整命令。brew 版不传 -p（使用编译期默认配置）。"""
        if IS_WIN or self.mode == "root":
            return [self.exe, "-p", self.prefix] + extra
        return [self.exe] + extra

    def get_status(self) -> tuple[bool, list[int]]:
        """(是否运行, PID 列表)。

        posix 只统计「本安装」的 nginx：命令行命中本安装锚点
        （brew：Cellar/opt 路径、默认配置目录；自定义布局：exe/前缀），
        避免把用户其它用途的 nginx（argv 仅为裸名 nginx 等）纳入管理范围。
        """
        if IS_WIN:
            # 镜像名快照（零子进程，带 TTL 缓存）——面板每 8 秒刷新一次也不派生进程
            pids = sorted(pu.pids_by_image("nginx.exe"))
            return len(pids) > 0, pids
        unit = self._systemd_unit()
        if unit:
            return unit.status()
        hits = pu.cmdline_matches_pids(("nginx",))
        alive = pu.get_process_snapshot()
        pids = sorted(p for p, cmd in hits.items() if p in alive and self._cmd_is_mine(cmd))
        return len(pids) > 0, pids

    def _cmd_is_mine(self, cmd: str) -> bool:
        """进程命令行是否属于本 nginx 安装。"""
        anchors = [self.exe, self.prefix]
        if self.mode == "brew":
            root = self.prefix[: -len("/etc/nginx")] if self.prefix.endswith("/etc/nginx") else ""
            if root:
                anchors += [os.path.join(root, "opt", "nginx"),
                            os.path.join(root, "bin", "nginx")]
        return any(a and a in cmd for a in anchors)

    def get_version(self) -> str:
        code, out, err = pu.run_cmd(self._cmd(["-V"]), timeout=10)
        text = err or out
        m = re.search(r"nginx/(\d+\.\d+\.\d+)", text)
        return m.group(1) if m else t("未知")

    def _ensure_exe(self) -> str | None:
        if not os.path.exists(self.exe):
            if self.mode == "brew":
                return t("未找到 Homebrew nginx，请先安装：brew install nginx")
            return t("未找到 {path}", path=self.exe)
        return None

    # ------------------------------------------------------------------ #
    def start(self) -> str:
        unit = self._systemd_unit()
        if unit:
            return unit.start()
        err = self._ensure_exe()
        if err:
            return err
        running, pids = self.get_status()
        if running:
            return t("Nginx 已在运行（PID {pids}）", pids=", ".join(map(str, pids)))
        code, out, err_text = pu.run_cmd(self._cmd([]), timeout=10)
        time.sleep(0.8)
        pu.invalidate_process_cache()
        running, pids = self.get_status()
        if running:
            return t("Nginx 启动成功（PID {pids}）", pids=", ".join(map(str, pids)))
        detail = err_text.strip() or out.strip() or t("未知错误")
        msg = t("Nginx 启动失败：{detail}", detail=detail)
        if self.mode == "system" and "permission denied" in detail.lower():
            from .access_hint import current_account
            user = current_account() or t("当前用户")
            msg += "\n" + t(
                "当前用户 {user} 不能按发行版方式启动 Nginx。"
                "发行版 Nginx 需要写入 pid / 日志并绑定特权端口；"
                "请用 root 或 systemd 启动，Gearbox 不会提权。",
                user=user)
        return msg

    def stop(self) -> str:
        unit = self._systemd_unit()
        if unit:
            return unit.stop()
        import signal as _signal

        running, pids = self.get_status()
        if not running:
            return t("Nginx 未在运行")
        if IS_WIN:
            pu.run_cmd(self._cmd(["-s", "quit"]), timeout=10)
        else:
            # posix：pid 文件可能缺失/为空，直接向 master PID 发 SIGQUIT（优雅退出）
            for pid in pids:
                try:
                    os.kill(pid, _signal.SIGQUIT)
                except (ProcessLookupError, PermissionError):
                    pass
        time.sleep(0.8)
        pu.invalidate_process_cache()
        running, _ = self.get_status()
        if not running:
            return t("Nginx 已停止")
        # 优雅退出未生效时兜底强制结束
        for pid in pids:
            pu.kill_pid(pid)
        time.sleep(0.3)
        pu.invalidate_process_cache()
        running, _ = self.get_status()
        if not running:
            return t("Nginx 已停止（强制结束）")
        return t("Nginx 停止失败，请手动检查进程")

    def reload(self) -> str:
        unit = self._systemd_unit()
        if unit:
            return unit.reload()
        running, pids = self.get_status()
        if not running:
            return t("Nginx 未在运行，无法重载")
        # 先修正 pid 文件：nginx -s reload 靠 pid 文件定位 master，而该文件在 nginx 多次
        # 启停后可能滞后于真实 master（指向已退出的进程），导致打开过期的
        # Global\ngx_reload_<旧pid> 事件失败。单进程（即 master）时直接写回真实 PID。
        if len(pids) == 1:
            self._sync_pid_file(pids[0])
        # 统一执行 `nginx -s reload`（root 模式带 -p，brew 不带）。
        # 注意：nginx 的 SIGUSR1 是「重开日志文件」，不是重载配置，故不能发给 master 代替。
        code, out, err_text = pu.run_cmd(self._cmd(["-s", "reload"]), timeout=10)
        text = (out or err_text).strip()
        if code == 0:
            return t("Nginx 已平滑重载") if not text else t("Nginx 已平滑重载：{text}", text=text)
        # 平滑重载失败（pid 文件滞后 / master 事件缺失等）→ 退化为「停止 + 启动」：
        # 全新启动会重写 pid 文件并重建 reload 事件，配置同样生效。代价是短暂断开已有
        # 连接，但比「reload 静默失败、配置改动不生效」更可接受。
        self.stop()
        self.start()
        running2, _ = self.get_status()
        if running2:
            return t("Nginx 重载失败，已重启以应用配置：{detail}",
                     detail=text or t("未知错误"))
        return t("Nginx 重载失败且重启未成功：{text}", text=text or t("未知错误"))

    def _pid_path(self) -> str:
        """nginx 实际使用的 pid 文件路径（来自生效 nginx.conf 的 pid 指令）。

        缺省：root / Windows 布局为 ``<prefix>/logs/nginx.pid``；发行版 system
        布局读的是 ``<prefix>/nginx.conf``（如 ``/etc/nginx/nginx.conf``），
        不能再拼 ``conf/nginx.conf``，否则会落到不存在的路径。
        """
        directive = "/run/nginx.pid" if self.mode == "system" else "logs/nginx.pid"
        conf = self.main_conf
        try:
            with open(conf, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    m = re.search(r"^\s*pid\s+(\S+);", line)
                    if m:
                        directive = m.group(1).strip("\"'")
                        break
        except OSError:
            pass
        if not os.path.isabs(directive):
            directive = os.path.join(self.prefix, directive)
        return os.path.normpath(directive)

    def _sync_pid_file(self, pid: int) -> None:
        """把真实在跑的 master PID 写回 pid 文件（仅用于 reload 前修正滞后）。"""
        try:
            with open(self._pid_path(), "w", encoding="utf-8") as fh:
                fh.write(str(pid))
        except OSError:
            pass

    def _run_config_test(self) -> tuple[int, str]:
        """跑 ``nginx -t``，返回 ``(退出码, 合并后的输出)``。"""
        code, out, err_text = pu.run_cmd(self._cmd(["-t"]), timeout=10)
        text = "\n".join(p for p in (out, err_text) if p).strip()
        return code, text

    def test_config(self) -> str:
        code, text = self._run_config_test()
        if _nonroot_permission_test_ok(code, text):
            return _syntax_ok_success_text(self.main_conf)
        return text or (t("配置检查通过") if code == 0 else t("配置检查失败"))

    def verify_config(self) -> tuple[int, str]:
        """返回 (退出码, 输出)：供写入配置后校验（区分于只回文本的 test_config）。"""
        code, text = self._run_config_test()
        if _nonroot_permission_test_ok(code, text):
            return 0, _syntax_ok_success_text(self.main_conf)
        return code, text
