# -*- coding: utf-8 -*-
"""PHP 版本管理：自动发现、版本解析、按端口精确启停/重启、状态判定、ini 关键配置提取。

核心设计：**按端口精确启停**，绝不使用 taskkill/`pkill php-cgi` 一刀切，
从而解决现有 start_phpXX.bat 相互误杀的问题。
状态判定：端口监听存在 + PID 存活 + 进程命令行包含本版本 cgi 可执行名。

跨平台版本目录发现：
- Windows：C:\\wnrp（WNRP_ROOT）下 php* 目录，cgi 位于目录根（php-cgi.exe）；
- macOS / Linux：WNRP_ROOT 下 php* 目录优先；其次自动发现 Homebrew keg
  （/opt/homebrew/opt/php@X.Y …，二进制在 dir/bin 或 dir/sbin）。
  brew 版本默认不带独立 ini 时以 PHP 编译默认配置运行（对应 brew 的
  /opt/homebrew/etc/php/<ver>/php.ini）；
- Linux 发行版：再探测系统包 PHP-FPM（``/usr/sbin/php-fpmX.Y`` +
  ``/run/php/phpX.Y-fpm.sock``），backend=fpm，启停走 systemd（ADR 30/43）。
"""
import glob
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from . import app_paths, file_backup, process_utils as pu
from .config import Config, IS_WIN, WNRP_ROOT, brew_prefixes
from .i18n import t

CGI_NAME = "php-cgi.exe" if IS_WIN else "php-cgi"
CLI_NAME = "php.exe" if IS_WIN else "php"
INI_NAME = "php.ini"
WEB_INI_NAME = "php-web.ini"  # 老安装产物（CLI/Web 分离时代的 FastCGI 配置），现已不读取

# 需要跳过的目录
SKIP_DIRS = {"phpvm", "phpcbf"}

# 关键配置项（按展示顺序）
KEY_INI_ITEMS = [
    "memory_limit",
    "post_max_size",
    "upload_max_filesize",
    "max_file_uploads",
    "max_execution_time",
    "max_input_time",
    "extension_dir",
    "date.timezone",
    "display_errors",
    "error_reporting",
    "default_charset",
    "opcache.enable",
]


#: 官方模板（Windows 官方包 / 部分发行版自带），按此优先级挑选
INI_TEMPLATES = ("php.ini-production", "php.ini-development")

#: 找不到官方模板时写入的最小骨架：未列出的指令沿用 PHP 编译默认值
INI_SKELETON = """\
; Gearbox 生成的最小 php.ini
;
; 本版本目录内没有 php.ini-production / php.ini-development 模板，
; 故生成此骨架：未列出的指令沿用 PHP 编译默认值。
; 生成后可在 Gearbox 的「推荐设置」里按本机硬件补齐开发环境推荐值。

[PHP]
; 资源与上传
memory_limit = 128M
post_max_size = 8M
upload_max_filesize = 2M
max_file_uploads = 20
max_execution_time = 30
max_input_time = 60

; 开发环境：直接显示错误
display_errors = On
error_reporting = E_ALL
default_charset = "UTF-8"

; 时区（按需取消注释）
;date.timezone = Asia/Shanghai

; 扩展（按版本实际提供的 .dll / .so 填写）
;extension_dir = "ext"
;extension=mysqli
;extension=pdo_mysql
;extension=openssl
"""


class PortConflictError(RuntimeError):
    """端口被其它进程占用。"""


@dataclass
class PhpVersion:
    name: str            # 目录名/短名：php / php56 / php74 / php82 ...
    display: str         # PHP 版本号，如 8.2.4
    dir: str             # 版本根目录（绝对路径）
    cgi: str             # php-cgi / php-fpm 可执行文件完整路径
    ini: str             # FastCGI 配置文件路径（"" 表示使用 PHP 编译默认配置）
    port: int            # 当前配置端口（FPM 时仍保留映射，建站优先用 socket）
    running: bool = False
    pid: int | None = None
    error: str = ""      # `php -v` 失败时的可读原因（如缺少动态库）；空表示正常
    backend: str = "cgi"  # "cgi"（php-cgi TCP）| "fpm"（发行版 PHP-FPM）
    socket: str = ""      # FPM unix socket 路径；空表示走 TCP port


def fastcgi_target(v: PhpVersion) -> str:
    """该版本写入 nginx 的 ``fastcgi_pass`` 目标。"""
    sock = (getattr(v, "socket", "") or "").strip()
    if sock:
        return sock if sock.startswith("unix:") else f"unix:{sock}"
    return f"127.0.0.1:{int(v.port)}"


# 版本号：display（8.2.4）优先，目录名（php85）只在 display 不可用时兜底
_RE_VER = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def version_key(v: PhpVersion) -> tuple[int, int, int]:
    """版本排序键（升序，最大者即最新版）。

    display（由 `php -v` 解析，见 PhpManager.resolve）优先；解析不出时用目录名
    兜底：php85 → (8, 5, 0)、php56 → (5, 6, 0)、php → (0, 0, 0)（无版本号的老目录
    排最前）。注意不能直接比较目录名字符串（php8 > php85 在字符串序里成立）。
    """
    disp = (getattr(v, "display", "") or "").strip()
    if disp and disp != t("未知"):
        m = _RE_VER.match(disp)
        if m:
            return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))
    m = re.search(r"(\d+)", getattr(v, "name", "") or "")
    if m:
        digits = m.group(1)
        if len(digits) >= 2:
            return (int(digits[:-1]), int(digits[-1]), 0)
        return (int(digits), 0, 0)
    return (0, 0, 0)


#: dyld 缺库报错（Homebrew 升级 icu/openssl 后，老 keg 常因此无法运行）
_RE_DYLD_LIB = re.compile(r"Library not loaded:\s*(\S+)")


def _first_line(text: str) -> str:
    """取输出中第一条非空行（把多行报错归纳成一行提示）。"""
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def error_hint(text: str) -> str:
    """把子进程输出归纳成一行可读原因：优先「缺少动态库 x」，其次首个非空行。"""
    m = _RE_DYLD_LIB.search(text or "")
    if m:
        return t("缺少动态库：{lib}", lib=os.path.basename(m.group(1)))
    return _first_line(text)


# --------------------------------------------------------------------------- #
# 目录发现辅助
# --------------------------------------------------------------------------- #
def _locate_exe(d: str, name: str) -> str:
    """在版本目录内定位可执行文件：目录根 → bin/ → sbin/。找不到返回 ""。"""
    for rel in ("", "bin", "sbin"):
        p = os.path.join(d, rel, name)
        if os.path.exists(p):
            return p
    return ""


def _brew_name(base: str) -> str:
    """Homebrew 公式名 → 短版本名：php@7.4 → php74、php@8.1 → php81、php → php。"""
    m = re.fullmatch(r"php@(\d+)(?:\.(\d+))?", base)
    if m:
        major, minor = int(m.group(1)), int(m.group(2) or 0)
        return f"php{major}{minor}"
    return base


def _resolve_ini(d: str, name: str, is_brew: bool, brew_conf: str = "") -> str:
    """解析版本实际使用的配置（CLI 与 FastCGI 统一为 `php.ini`）。

    Homebrew keg 的规范配置在 ``<prefix>/etc/php/<ver>/php.ini``，也是 `php`
    命令行默认加载的那份，故 brew 版本**优先**取它：keg 目录内若残留 `php.ini`
    （历史上「初始化 php.ini」会写到 keg 内，且 `brew upgrade` 会连目录一起替换），
    忽略之 —— 否则会出现「CLI 读 A、FastCGI 读 B」，扩展开关（如 redis）在站点侧
    不生效。

    历史上曾为 php82 / php85（后扩展到「目录内存在即用」）优先使用
    `php-web.ini`，把 CLI 与 Web 拆成两份配置；现统一回 `php.ini`，避免
    「改了 php.ini 不生效」的困惑。老安装留下的 `php-web.ini` 不再被读取，
    也不参与下面的散落 `*.ini` 兜底（否则等于又把它选回来）。
    """
    if is_brew and brew_conf and os.path.exists(brew_conf):
        return brew_conf
    p = os.path.join(d, INI_NAME)
    if os.path.exists(p):
        return p
    # 任意 *.conf 不适用 PHP；容忍目录中散落的 *.ini（取首个，跳过 php-web.ini）
    for f in sorted(glob.glob(os.path.join(d, "*.ini"))):
        if os.path.basename(f).lower() != WEB_INI_NAME.lower():
            return f
    if brew_conf and os.path.exists(brew_conf):
        return brew_conf
    return "" if not IS_WIN else os.path.join(d, INI_NAME)


def _brew_etc_ini(d: str) -> str:
    """Homebrew keg 对应的 etc 配置：``<prefix>/etc/php/<ver>/php.ini``。

    keg 名可能是带版本号的 ``php@7.4``，也可能是无版本号的 ``php``（当前 8.5）：
    后者从 keg 的真实路径（``Cellar/php/8.5.10``）推 ``major.minor`` 定位 etc 目录，
    否则会漏掉这份规范配置。
    """
    ver = ""
    m = re.fullmatch(r"php@(\d+(?:\.\d+)?)", os.path.basename(d))
    if m:
        ver = m.group(1)
    elif os.path.basename(d) == "php":
        real = os.path.basename(os.path.realpath(d))  # 如 8.5.10
        vm = re.match(r"(\d+)\.(\d+)", real)
        if vm:
            ver = f"{vm.group(1)}.{vm.group(2)}"
    if not ver:
        return ""
    for prefix in brew_prefixes():
        if os.path.dirname(d) == os.path.join(prefix, "opt"):
            p = os.path.join(prefix, "etc", "php", ver, INI_NAME)
            if os.path.exists(p):
                return p
    return ""


# --------------------------------------------------------------------------- #
# Linux 发行版 PHP-FPM 发现（Debian/Ubuntu / RHEL 常见路径）
# --------------------------------------------------------------------------- #
_RE_FPM_VER = re.compile(
    r"(?:^|/)php-fpm(\d+(?:\.\d+)?)(?:$)|(?:^|/)php(\d+(?:\.\d+)?)-fpm(?:$)")


def _fpm_series_from_path(path: str) -> str:
    """从可执行路径抽出系列号：``php-fpm8.2`` / ``php8.2-fpm`` → ``8.2``。"""
    base = os.path.basename(path)
    m = re.fullmatch(r"php-fpm(\d+(?:\.\d+)?)", base)
    if m:
        return m.group(1)
    m = re.fullmatch(r"php(\d+(?:\.\d+)?)-fpm", base)
    if m:
        return m.group(1)
    return ""


def _fpm_short_name(series: str) -> str:
    """``8.2`` → ``php82``；空系列 → ``php``。"""
    if not series:
        return "php"
    parts = series.split(".")
    if len(parts) >= 2:
        return f"php{parts[0]}{parts[1]}"
    return f"php{parts[0]}"


def _fpm_socket_candidates(series: str) -> list[str]:
    """常见 socket 候选（存在才用）。"""
    cands: list[str] = []
    if series:
        cands += [
            f"/run/php/php{series}-fpm.sock",
            f"/var/run/php/php{series}-fpm.sock",
            f"/run/php-fpm/php{series}-fpm.sock",
        ]
    cands += [
        "/run/php/php-fpm.sock",
        "/run/php-fpm/www.sock",
        "/var/run/php-fpm/www.sock",
    ]
    return cands


def _discover_system_fpm() -> list[tuple[str, str, str, str]]:
    """扫描系统 PHP-FPM：返回 [(name, fpm_bin, socket, series), ...]。

    仅 posix；Windows 返回空。同名时不覆盖（WNRP/brew 优先）。
    """
    if IS_WIN:
        return []
    bins: list[str] = []
    for pattern in ("/usr/sbin/php-fpm[0-9]*", "/usr/sbin/php[0-9]*-fpm",
                    "/usr/sbin/php-fpm"):
        bins.extend(sorted(glob.glob(pattern)))
    # 去重并保序
    seen_bin: set[str] = set()
    out: list[tuple[str, str, str, str]] = []
    for exe in bins:
        if not os.path.isfile(exe) or not os.access(exe, os.X_OK):
            continue
        real = os.path.realpath(exe)
        if real in seen_bin:
            continue
        seen_bin.add(real)
        series = _fpm_series_from_path(exe)
        sock = ""
        for cand in _fpm_socket_candidates(series):
            if os.path.exists(cand):
                sock = cand
                break
        # socket 暂时不存在也可能是 FPM 未启动——仍登记，建站时写 unix: 路径
        if not sock and series:
            sock = f"/run/php/php{series}-fpm.sock"
        elif not sock:
            sock = "/run/php-fpm/www.sock"
        name = _fpm_short_name(series)
        out.append((name, exe, sock, series))
    return out


class PhpManager:
    def __init__(self, config: Config):
        self.config = config
        self.versions: list[PhpVersion] = []

    def _systemd_unit(self, v: "PhpVersion | None" = None):
        from . import systemd_service
        name = v.name if v is not None else ""
        # 优先按版本名查（如 php82 → php8.2-fpm.service 或自定义 service_units），
        # 没有再退回通用 php-fpm.service
        return (systemd_service.unit_for("php", self.config, name)
                or systemd_service.unit_for("php", self.config))

    # ------------------------------------------------------------------ #
    # 扫描与解析
    # ------------------------------------------------------------------ #
    def _candidate_dirs(self) -> list[tuple[str, bool]]:
        """返回 [(版本目录, 是否 brew), ...]，去重（按目录 basename，root 优先）。"""
        found: dict[str, tuple[str, bool]] = {}
        # 1) WNRP_ROOT 下的 php* 目录（Windows 唯一来源；root 布局优先）
        for d in sorted(glob.glob(os.path.join(WNRP_ROOT, "php*"))):
            base = os.path.basename(d)
            if base in SKIP_DIRS or not base.startswith("php") or not os.path.isdir(d):
                continue
            if not _locate_exe(d, CGI_NAME):
                continue
            found.setdefault(base, (d, False))
        # 2) Homebrew keg（仅 posix）
        if not IS_WIN:
            for prefix in brew_prefixes():
                for d in sorted(glob.glob(os.path.join(prefix, "opt", "php*"))):
                    base = os.path.basename(d)
                    if base in SKIP_DIRS or not base.startswith("php"):
                        continue
                    if not os.path.isdir(d) or not _locate_exe(d, CGI_NAME):
                        continue
                    name = _brew_name(base)
                    found.setdefault(name, (d, True))
        return list(found.values())

    def scan_versions(self) -> list[PhpVersion]:
        """扫描全部候选目录，自动发现版本（含 Linux 系统包 PHP-FPM）。"""
        self.versions = []
        seen_names: set[str] = set()
        for d, is_brew in self._candidate_dirs():
            base = os.path.basename(d)
            name = base if not is_brew else _brew_name(base)
            cgi = _locate_exe(d, CGI_NAME)
            if not cgi:
                continue
            ini = _resolve_ini(d, name, is_brew, _brew_etc_ini(d) if is_brew else "")
            self.versions.append(
                PhpVersion(
                    name=name,
                    display="",
                    dir=d,
                    cgi=cgi,
                    ini=ini,
                    port=self.config.get_port(name),
                    backend="cgi",
                )
            )
            seen_names.add(name)
        for name, exe, sock, series in _discover_system_fpm():
            if name in seen_names:
                # 已有同名 WNRP/brew 版本时，改用 php{series}-fpm 避免覆盖
                alt = f"php{series.replace('.', '')}-fpm" if series else "php-fpm"
                if alt in seen_names:
                    continue
                name = alt
            # FPM 的「目录」取可执行文件所在目录；ini 尽量找发行版 conf
            ini = ""
            if series:
                for cand in (
                    f"/etc/php/{series}/fpm/php.ini",
                    f"/etc/php/{series}/php.ini",
                    f"/etc/php.ini",
                ):
                    if os.path.exists(cand):
                        ini = cand
                        break
            self.versions.append(
                PhpVersion(
                    name=name,
                    display="",
                    dir=os.path.dirname(exe),
                    cgi=exe,
                    ini=ini,
                    port=self.config.get_port(name),
                    backend="fpm",
                    socket=sock,
                )
            )
            seen_names.add(name)
        # 默认版本（php）保持最前，其余按名称排序
        self.versions.sort(key=lambda v: (v.name != "php", v.name))
        self._dedupe_same_binary()
        return self.versions

    def _dedupe_same_binary(self) -> None:
        """同一物理可执行文件只保留一条（brew 的 php@8.2/php@8.3 别名可能
        与主 php keg 指向同一二进制，避免界面出现重复版本行）。"""
        seen: set[str] = set()
        kept: list[PhpVersion] = []
        for v in self.versions:
            try:
                r = os.path.realpath(v.cgi)
            except OSError:
                r = os.path.abspath(v.cgi)
            if r in seen:
                continue
            seen.add(r)
            kept.append(v)
        self.versions = kept

    def resolve(self, refresh_status: bool = True, fast: bool = True) -> list[PhpVersion]:
        """解析各版本号 + 失败原因，并（可选）刷新运行状态。耗时操作，建议后台线程调用。

        fast=True 时状态判定仅用「端口监听 + PID 存活」（适合定时刷新）；
        完整操作后校验用 fast=False（额外校验进程命令行含本版本 php-cgi）。
        版本号解析带 mtime 缓存 + 并发执行。
        """
        with ThreadPoolExecutor(max_workers=min(6, len(self.versions) or 1)) as ex:
            for v, (disp, err) in zip(self.versions,
                                      ex.map(self._probe_version, self.versions)):
                v.display, v.error = disp, err
        if refresh_status:
            if fast:
                self.refresh_all_status(self.versions, fast=True)
            else:
                for v in self.versions:
                    v.running, v.pid = self.get_status(v, fast=fast)
        return self.versions

    # 版本号缓存：{可执行文件绝对路径: (版本号, 失败原因, mtime)}，mtime 未变即复用。
    # 进程内缓存之外再落盘，CLI 每次都是新进程，避免重复拉起 php -v。
    _VERSION_CACHE: dict[str, tuple[str, str, float]] = {}
    _VERSION_CACHE_LOCK: threading.Lock = threading.Lock()
    _VERSION_CACHE_IO: threading.Lock = threading.Lock()
    _VERSION_CACHE_LOADED = False
    _VERSION_CACHE_DIRTY = False

    @classmethod
    def _version_cache_path(cls) -> str:
        return app_paths.data_file("php_version_cache.json")

    @classmethod
    def _load_version_cache(cls) -> None:
        if cls._VERSION_CACHE_LOADED:
            return
        with cls._VERSION_CACHE_LOCK:
            if cls._VERSION_CACHE_LOADED:
                return
            cls._VERSION_CACHE_LOADED = True
        path = cls._version_cache_path()
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        loaded: dict[str, tuple[str, str, float]] = {}
        for exe, item in raw.items():
            if not isinstance(exe, str) or not isinstance(item, list) or len(item) != 3:
                continue
            version, why, mtime = item
            if isinstance(version, str) and isinstance(why, str) and isinstance(mtime, (int, float)):
                loaded[exe] = (version, why, float(mtime))
        with cls._VERSION_CACHE_LOCK:
            for exe, item in loaded.items():
                cls._VERSION_CACHE.setdefault(exe, item)

    @classmethod
    def _save_version_cache(cls) -> None:
        # 落盘串行：并发探测时后写的快照必须覆盖先写的，避免旧快照把新条目冲掉。
        with cls._VERSION_CACHE_IO:
            if not cls._VERSION_CACHE_DIRTY:
                return
            with cls._VERSION_CACHE_LOCK:
                payload = {exe: [ver, why, mtime]
                           for exe, (ver, why, mtime) in cls._VERSION_CACHE.items()}
                cls._VERSION_CACHE_DIRTY = False
            try:
                file_backup.atomic_write_json(
                    cls._version_cache_path(), payload, indent=None)
            except OSError:
                with cls._VERSION_CACHE_LOCK:
                    cls._VERSION_CACHE_DIRTY = True

    def _probe_version(self, v: PhpVersion) -> tuple[str, str]:
        """运行 ``php -v``：返回 ``(版本号, 失败原因)``，成功时原因为空串。

        失败原因取输出的首条有效行（如 Homebrew 升级 icu 后的 dyld 缺库），
        比只显示「未知」更利于定位；版本号与原因一起按 mtime 缓存。
        """
        self._load_version_cache()
        exe = os.path.join(os.path.dirname(v.cgi), CLI_NAME)
        if not os.path.exists(exe):
            exe = v.cgi
        try:
            mtime = os.path.getmtime(exe)
        except OSError:
            mtime = 0.0
        with self._VERSION_CACHE_LOCK:
            cached = self._VERSION_CACHE.get(exe)
            if cached is not None and cached[2] == mtime:
                return cached[0], cached[1]
        _, out, err = pu.run_cmd([exe, "-v"], timeout=10)
        text = out or err
        m = re.search(r"PHP\s+([0-9]+\.[0-9]+\.[0-9]+)", text)
        if m:
            version, why = m.group(1), ""
        else:
            version, why = t("未知"), error_hint(text) or t("无法执行：{exe}", exe=exe)
        with self._VERSION_CACHE_LOCK:
            self._VERSION_CACHE[exe] = (version, why, mtime)
            # 布尔标志必须写在类上：self.X = True 只会造出实例属性，
            # 类方法 _save_version_cache 读到的仍是 False，缓存永远不落盘。
            PhpManager._VERSION_CACHE_DIRTY = True
        self._save_version_cache()
        return version, why

    def parse_version(self, v: PhpVersion) -> str:
        """从 php -v 首行解析版本号，如 8.2.4。带 mtime 缓存。"""
        return self._probe_version(v)[0]

    # ------------------------------------------------------------------ #
    # 状态判定
    # ------------------------------------------------------------------ #
    def _cmd_matches(self, v: PhpVersion, cmd: str) -> bool:
        """该进程命令行是否属于本版本：含 cgi 可执行名（目录布局差异导致的
        大小写/相对路径差异均允许）。cmd 为空时不强判（保持旧行为）。"""
        if not cmd:
            return True
        return os.path.basename(v.cgi).lower() in cmd.lower()

    def get_status(self, v: PhpVersion, fast: bool = False) -> tuple[bool, int | None]:
        """(是否运行, PID)。端口监听 + PID 存活 + 命令行含 php-cgi（fast 跳过）。

        顺带回写 v.running / v.pid，保证 stop/start 后版本状态立即一致。
        """
        unit = self._systemd_unit(v)
        if unit:
            active, pids = unit.status()
            v.running, v.pid = active, (pids[0] if pids else None)
            return v.running, v.pid
        if getattr(v, "backend", "cgi") == "fpm":
            return self._fpm_native_status(v)
        pids = pu.port_to_pid_fast(v.port)
        if not pids:
            v.running, v.pid = False, None
            return v.running, v.pid
        for pid in pids:
            if not pu.is_pid_alive_fast(pid):
                continue
            if fast:
                v.running, v.pid = True, pid
                return v.running, v.pid
            if self._cmd_matches(v, pu.pid_to_path(pid) or ""):
                v.running, v.pid = True, pid
                return v.running, v.pid
        v.running, v.pid = False, None
        return v.running, v.pid

    def _fpm_native_status(self, v: PhpVersion) -> tuple[bool, int | None]:
        """无 systemd 时，按 FPM 进程（及 socket）判断是否在跑。

        发行版 PHP-FPM 听 unix socket，不占用 ``config.ports`` 里的 TCP 端口；
        继续按端口探测会把已经起来的 FPM 报成未运行。
        """
        base = os.path.basename(v.cgi or "").lower()
        series = _fpm_series_from_path(v.cgi or "")
        needles = [n for n in (base, f"php-fpm{series}" if series else "",
                               f"/etc/php/{series}/fpm" if series else "") if n]
        cmds = pu.get_process_cmd_snapshot()
        pid = None
        if cmds:
            for cand, cmd in cmds.items():
                text = (cmd or "").lower()
                if any(n in text for n in needles) and pu.is_pid_alive_fast(cand):
                    pid = cand
                    break
        sock = (getattr(v, "socket", "") or "").strip()
        sock_ok = bool(sock) and os.path.exists(sock)
        running = bool(pid) or (cmds is None and sock_ok)
        v.running, v.pid = running, pid if running else None
        return v.running, v.pid

    def refresh_all_status(self, versions: list[PhpVersion] | None = None, fast: bool = True) -> None:
        """一次进程/端口快照内批量刷新全部版本状态。

        仅做 2 次系统调用：一次 TCP 全量快照 + 一次存活 PID 集合，所有版本的
        「端口监听 + PID 存活」判定均在本地完成。仅当底层快照不可用时回退逐版本。
        """
        versions = versions if versions is not None else self.versions
        if not versions:
            return
        if any(self._systemd_unit(v) or getattr(v, "backend", "cgi") == "fpm"
               for v in versions):
            for v in versions:
                self.get_status(v, fast=fast)
            return
        snap = pu.get_tcp_snapshot()
        if snap is None:
            for v in versions:
                v.running, v.pid = self.get_status(v, fast=fast)
            return
        alive = pu.get_process_snapshot()
        for v in versions:
            pids = snap.get(v.port) or []
            pid = next((p for p in pids if p in alive), None)
            v.running, v.pid = (True, pid) if pid else (False, None)

    # ------------------------------------------------------------------ #
    # 启停 / 重启
    # ------------------------------------------------------------------ #
    def worker_count(self) -> int:
        """当前配置的 php-cgi worker 数（0/1 = 单进程，即旧行为）。

        Windows 版 php-cgi 不能 fork，``PHP_FCGI_CHILDREN`` 会被忽略，故恒为 0；
        其余平台把 ``settings.php_workers`` 钳制在 0–16，非法值按 0 处理。
        """
        if IS_WIN:
            return 0
        try:
            n = int(self.config.settings.get("php_workers", 0) or 0)
        except (TypeError, ValueError):
            return 0
        return max(0, min(n, 16))

    def _worker_env(self) -> dict[str, str] | None:
        """多 worker 需要的环境变量；单进程时返回 None（完全继承当前环境）。"""
        n = self.worker_count()
        if n < 2:
            return None
        return {
            "PHP_FCGI_CHILDREN": str(n),
            # 每个 worker 处理一定请求数后自行退出、由 master 重新 fork，
            # 避免长期驻留累积内存（php-cgi 默认 500，这里放宽到 1000）。
            "PHP_FCGI_MAX_REQUESTS": "1000",
        }

    def _require_fpm_systemd(self, v: PhpVersion) -> None:
        """系统 PHP-FPM 只能走 systemd；没有可用 unit 时说明原因。"""
        from . import systemd_service
        if not systemd_service.available():
            state = systemd_service.system_state() or t("不可用")
            raise RuntimeError(t(
                "[{name}] 是系统 PHP-FPM，需由 systemd 管理；"
                "当前环境的 systemd 未在运行（{state}）。"
                "请在 systemd 可用的环境中操作，Gearbox 不会改进程直管。",
                name=v.name, state=state))
        raise RuntimeError(t(
            "[{name}] 是系统 PHP-FPM，需由 systemd 管理；"
            "请确认已安装对应 unit，或在 settings.service_units 中指定"
            "（如 {{\"php82\": \"php8.2-fpm.service\"}}）",
            name=v.name))

    def start(self, v: PhpVersion) -> str:
        unit = self._systemd_unit(v)
        if unit:
            return unit.start()
        if getattr(v, "backend", "cgi") == "fpm":
            self._require_fpm_systemd(v)
        running, pid = self.get_status(v)
        if running:
            return t("[{name}] 已在运行（PID {pid}，端口 {port}）",
                     name=v.name, pid=pid, port=v.port)

        pids = pu.port_to_pid(v.port)
        if pids:
            names = ", ".join(f"{pu.pid_to_name(p)}({p})" for p in pids[:3])
            raise PortConflictError(
                t("[{name}] 端口 {port} 已被占用：{names}\n"
                  "请先停止占用进程，或在界面中修改 {name} 的端口，"
                  "并同步修改 nginx vhost 的 fastcgi_pass。",
                  name=v.name, port=v.port, names=names)
            )

        args = ["-b", f"127.0.0.1:{v.port}"]
        if v.ini:
            args += ["-c", v.ini]
        pu.start_hidden(v.cgi, args, workdir=v.dir, env=self._worker_env())
        # php-cgi 冷启动（加载扩展/ini）可能超过 1s；轮询等待最多约 5s
        running, pid = False, None
        for _ in range(15):
            time.sleep(0.3)
            pu.invalidate_process_cache()
            running, pid = self.get_status(v)
            if running:
                break
        if running:
            return t("[{name}] 启动成功（PID {pid}，端口 {port}）",
                     name=v.name, pid=pid, port=v.port)
        raise RuntimeError(
            t("[{name}] 启动失败：端口 {port} 未能监听，请查看 php.ini 配置或端口是否被占用。",
              name=v.name, port=v.port)
        )

    def stop(self, v: PhpVersion) -> str:
        unit = self._systemd_unit(v)
        if unit:
            return unit.stop()
        if getattr(v, "backend", "cgi") == "fpm":
            self._require_fpm_systemd(v)
        pids = pu.port_to_pid(v.port)
        if not pids:
            return t("[{name}] 未在运行（端口 {port} 无监听）", name=v.name, port=v.port)
        # 多 worker 时同一端口有多个 php-cgi，且 master 会在子进程退出后立刻
        # fork 新 worker：只杀一轮会「越杀越多」。按轮反复清理，直到端口不再
        # 监听（最多 3 轮，避免异常情况下死循环）。
        killed: list[int] = []
        for _ in range(3):
            if not pids:
                break
            for pid in pids:
                if pu.kill_pid(pid) and pid not in killed:
                    killed.append(pid)
            time.sleep(0.3)
            pu.invalidate_process_cache()
            pids = pu.port_to_pid(v.port)
        running, _ = self.get_status(v)
        if not running:
            return t("[{name}] 已停止（结束 PID {pids}）",
                     name=v.name, pids=", ".join(map(str, killed)))
        raise RuntimeError(t("[{name}] 停止失败，请手动结束相关进程", name=v.name))

    def restart(self, v: PhpVersion) -> str:
        self.stop(v)
        return self.start(v)

    # ------------------------------------------------------------------ #
    # ini 初始化（没有生效配置时生成一份，否则「编辑配置 / 推荐设置」无从下手）
    # ------------------------------------------------------------------ #
    def ini_target(self, v: PhpVersion) -> str:
        """该版本「生效配置」的路径（可能尚未创建）。

        Windows 上 `_resolve_ini` 总会给出 `<版本目录>\\php.ini`（历史行为：
        假定官方包一定有），posix 上找不到时是 ""；一律在这里兜底成版本目录
        内的 php.ini，界面才能稳定显示「将要生成到哪里」。
        """
        return v.ini or os.path.join(v.dir, INI_NAME)

    def ini_ready(self, v: PhpVersion) -> bool:
        """生效配置文件是否已存在（存在才谈得上编辑 / 调优）。"""
        return os.path.exists(self.ini_target(v))

    def ini_template(self, v: PhpVersion) -> tuple[str, str]:
        """返回 ``(模板路径, 模板说明)``；无模板时路径为 ""（走内置骨架）。"""
        for name in INI_TEMPLATES:
            p = os.path.join(v.dir, name)
            if os.path.exists(p):
                return p, t("官方模板 {name}", name=name)
        return "", t("内置最小骨架")

    def init_ini(self, v: PhpVersion) -> tuple[bool, str]:
        """为没有生效配置的版本生成 php.ini，返回 ``(是否成功, 提示文本)``。

        - 目标已存在 → 不覆盖，返回失败提示；
        - 优先复制官方模板（production → development），保持官方原样；
        - 都没有 → 写入内置最小骨架（未列出的指令沿用编译默认值）。
        成功后同步 ``v.ini``，界面无需重新扫描即可直接编辑 / 调优。
        """
        target = self.ini_target(v)
        if os.path.exists(target):
            return False, t("[{name}] 已有配置文件：{path}", name=v.name, path=target)
        src, src_desc = self.ini_template(v)
        try:
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            if src:
                shutil.copy2(src, target)
            else:
                with open(target, "w", encoding="utf-8") as f:
                    f.write(INI_SKELETON)
        except OSError as e:
            return False, t("[{name}] 生成配置文件失败：{err}", name=v.name, err=e)
        v.ini = target
        return True, t("[{name}] 已生成 {path}（来源：{src}）；重启该版本后生效，"
                       "之后即可使用「编辑配置 / 推荐设置」。",
                       name=v.name, path=target, src=src_desc)

    # ------------------------------------------------------------------ #
    # ini 配置读取
    # ------------------------------------------------------------------ #
    def read_ini(self, v: PhpVersion) -> str:
        """返回 ini 完整内容。"""
        if not self.ini_ready(v):
            return t("（未使用独立配置文件：将读取 PHP 编译默认配置，"
                     "可点「初始化 php.ini」生成一份）")
        try:
            with open(v.ini, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError as e:
            return t("读取失败：{err}", err=e)

    def read_key_ini(self, v: PhpVersion) -> dict:
        """提取关键配置项 + 已启用扩展列表。"""
        result: dict = {}
        enabled_ext: list[str] = []
        if not self.ini_ready(v):
            return {"__error__": t("未使用独立配置文件（将读取 PHP 编译默认配置）")}
        try:
            with open(v.ini, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError as e:
            return {"__error__": str(e)}

        for raw in lines:
            line = raw.strip()
            if not line or line.startswith(";"):
                continue
            m = re.match(r"^extension\s*=\s*(\S+)", line, re.IGNORECASE)
            if m:
                enabled_ext.append(m.group(1))
                continue
            for key in KEY_INI_ITEMS:
                if line.lower().startswith(key.lower() + "=") or line.lower().startswith(key.lower() + " ="):
                    result[key] = line.split("=", 1)[1].strip()
                    break

        try:
            from .php_extension import read_enabled_exts
            enabled_ext = sorted(read_enabled_exts(v.ini)) or enabled_ext
        except Exception:  # noqa: BLE001 —— 扩展清单失败时仍返回主 ini 解析结果
            pass
        result["__extensions__"] = enabled_ext
        return result
