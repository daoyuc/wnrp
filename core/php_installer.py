# -*- coding: utf-8 -*-
"""PHP 版本安装编排：下载 → SHA-256 校验 → 解压 → 落盘 → ini 生成 → 端口分配 → 运行验证。

设计原则：
- 安装原子性：下载到 phpvm/.tmp 临时区，校验通过后再落盘，任何一步失败均清理
- 目录/端口命名与现有扫描规则完全一致（php83 / 9083 …），落盘即被 scan_versions 识别
- ini 生成基于包内 php.ini-development，输出唯一的 php.ini（CLI 与 FastCGI 共用，
  末尾追加 php-cgi 直连所需的关键项）
"""
import os
import re
import shutil
import time
from dataclasses import dataclass, field

from . import process_utils as pu, run_log
from .config import DEFAULT_PORTS, WNRP_ROOT, Config
from .i18n import t
from .php_downloader import (
    DownloadCancelled,
    PhpPackage,
    download_with_progress,
    extract_zip_safe,
    verify_sha256,
)

CLI_NAME = "php.exe"
INI_NAME = "php.ini"
TMP_ROOT = os.path.join(WNRP_ROOT, "phpvm", ".tmp")

# 启用扩展清单（从 php.ini-development 取消注释）
ENABLE_EXTENSIONS = {
    "bz2", "curl", "exif", "fileinfo", "gd", "gettext", "gmp", "intl",
    "ldap", "mbstring", "mysqli", "opcache", "openssl", "pdo_mysql",
    "pdo_sqlite", "sodium", "soap", "sockets", "sqlite3", "zip",
}

# FastCGI 附加配置（追加到 php.ini 末尾，覆盖旧值；CLI 与 Web 共用一份配置）
FASTCGI_EXTRA = [
    "cgi.fix_pathinfo=1",
    "cgi.force_redirect=0",
    "cgi.fastcgi=1",
    "opcache.enable=1",
    "opcache.enable_cli=0",
]

MINIMAL_INI = """; Gearbox 生成的最小可用配置（包内缺少 ini 模板时兜底）
extension_dir = "ext"
date.timezone = Asia/Shanghai
display_errors = On
cgi.force_redirect = 0
cgi.fix_pathinfo = 1
"""


@dataclass
class InstallResult:
    """安装结果。"""
    ok: bool
    message: str
    name: str | None = None       # 目录名 php83 / php70 ...
    version: str | None = None    # 安装后的真实版本号
    port: int | None = None
    dir: str | None = None
    cancelled: bool = False       # 用户主动取消（UI 不应当成错误弹框）
    rolled_back: bool = False     # 升级验证失败，已自动恢复旧版本目录
    warnings: list[str] = field(default_factory=list)  # 成功但需留意的问题


@dataclass
class RuntimeProbe:
    """对安装目录里的 PHP 做一次运行探测（php -v / php -m 的结果汇总）。"""
    exe: str
    version: str | None          # 解析出的版本号；None 表示 php -v 失败
    text: str                    # php -v 的合并输出（用于错误展示与 VC 运行时识别）
    startup_errors: list[str]    # 启动期扩展加载告警（如 Unable to load dynamic library）
    modules: set[str]            # php -m 的模块清单（小写）


# 启动期扩展加载失败的典型输出（php -v 时打印在 stderr，进程退出码仍为 0）
_STARTUP_ERR_RE = re.compile(
    r"Unable to load dynamic library|PHP Startup:|PHP Fatal error", re.I)
# php -m 输出里需要忽略的噪声行（分节标题、启动告警、版本行）
_MODULE_NOISE_RE = re.compile(r"^\[|^PHP\s|Warning|Unable to load|PHP Startup", re.I)


# --------------------------------------------------------------------------- #
# 命名规则（与现有扫描约定完全一致）
# --------------------------------------------------------------------------- #
def install_dir_for(series: str) -> str:
    """系列版本 → 目录名：8.4→php84、8.0→php8、7.3→php73、5.6→php56。"""
    try:
        major, minor = (int(x) for x in series.split("."))
    except (ValueError, AttributeError):
        raise ValueError(t("非法版本系列：{series}", series=repr(series)))
    if major == 8:
        return "php8" if minor == 0 else f"php{major}{minor}"
    if major == 5:
        return "php" if minor <= 5 else f"php{major}{minor}"
    return f"php{major}{minor}"


def default_port_for(name: str, config: Config) -> int:
    """目录名 → 默认端口：已有约定的按约定，否则按 90{主}{次} 规则。"""
    dflt = config.ports.get(name, DEFAULT_PORTS.get(name))
    if dflt is not None:
        return dflt
    m = re.search(r"(\d+)$", name)
    if m:
        return 9000 + int(m.group(1))
    return 9001


# --------------------------------------------------------------------------- #
# ini 生成
# --------------------------------------------------------------------------- #
def _process_ini_lines(lines: list[str]) -> list[str]:
    """逐行处理模板：启用扩展、固定 extension_dir / date.timezone。"""
    out: list[str] = []
    for raw in lines:
        line = raw.strip()
        m = re.match(r"^;?\s*extension\s*=\s*([A-Za-z0-9_.\-]+)\s*$", line, re.I)
        if m and m.group(1).lower() in ENABLE_EXTENSIONS:
            out.append(f"extension={m.group(1)}")
            continue
        m = re.match(r"^;?\s*extension_dir\s*=\s*\"?([^\";]*)\"?\s*$", line, re.I)
        if m and m.group(1).strip().lower() in ("ext", "."):
            out.append('extension_dir = "ext"')
            continue
        if re.match(r"^;?\s*date\.timezone\s*=", line, re.I):
            out.append("date.timezone = Asia/Shanghai")
            continue
        out.append(raw)
    return out


def generate_ini(php_dir: str) -> None:
    """基于 php.ini-development 生成唯一的 `php.ini`（CLI 与 FastCGI 共用）。

    末尾追加 FASTCGI_EXTRA：这些是 php-cgi 直连所需的关键项（PHP 解析后
    后出现的值覆盖先前的值），合并进同一份 php.ini 后无需再生成 php-web.ini。
    """
    dev = os.path.join(php_dir, "php.ini-development")
    prod = os.path.join(php_dir, "php.ini-production")
    src = dev if os.path.exists(dev) else (prod if os.path.exists(prod) else None)
    if src:
        with open(src, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    else:
        lines = MINIMAL_INI.splitlines()

    ini_text = "\n".join(_process_ini_lines(lines)).rstrip() + \
        "\n\n; ---------- Gearbox FastCGI ----------\n" + "\n".join(FASTCGI_EXTRA) + "\n"
    with open(os.path.join(php_dir, INI_NAME), "w", encoding="utf-8", newline="\n") as f:
        f.write(ini_text)


def _find_real_root(extract_dir: str) -> str:
    """部分旧包 zip 内带单层前缀目录，剥掉它。"""
    entries = [e for e in os.listdir(extract_dir) if e not in {"__MACOSX"}]
    if len(entries) == 1:
        sub = os.path.join(extract_dir, entries[0])
        if os.path.isdir(sub) and os.path.exists(os.path.join(sub, CLI_NAME)):
            return sub
    return extract_dir


def _detect_vc_missing(text: str) -> bool:
    """识别缺少 VC 运行时（VCRUNTIME140.dll 等）的典型报错。"""
    low = text.lower()
    return "vcruntime" in low or "msvcp" in low or "api-ms-win" in low or "无法继续执行代码" in text


# --------------------------------------------------------------------------- #
# 安装编排
# --------------------------------------------------------------------------- #
def _mb(size: int) -> str:
    """字节数 → 展示用 MB 文本。"""
    return f"{size / 1048576:.1f} MB"


def probe_runtime(target_dir: str) -> RuntimeProbe:
    """对安装目录做运行探测：php -v（版本 + 启动告警）与 php -m（模块清单）。

    只读：不修改任何文件；php -m 失败时模块清单为空集（不影响版本判定）。
    """
    exe = os.path.join(target_dir, CLI_NAME)
    if not os.path.exists(exe):
        exe = os.path.join(target_dir, "php-cgi.exe")
    _, out, err = pu.run_cmd([exe, "-v"], timeout=15)
    text = (out or "") + (err or "")
    ver_m = re.search(r"PHP\s+([0-9]+\.[0-9]+\.[0-9]+)", text)
    startup = []
    for line in text.splitlines():
        if _STARTUP_ERR_RE.search(line):
            startup.append(line.strip())
    modules: set[str] = set()
    if ver_m:
        _, mout, _ = pu.run_cmd([exe, "-m"], timeout=15)
        for line in (mout or "").splitlines():
            s = line.strip()
            if s and not _MODULE_NOISE_RE.search(s):
                modules.add(s.lower())
    return RuntimeProbe(exe=exe, version=ver_m.group(1) if ver_m else None,
                        text=text, startup_errors=startup[:5], modules=modules)


def _rollback_upgrade(target_dir: str, moved_old: str, tmp_root: str,
                      name: str) -> bool:
    """升级失败：把新版本目录移走，旧版本目录原样搬回。返回是否恢复成功。

    失败时旧版本备份保留在 moved_old（由调用方在消息里告知路径），绝不删除。
    """
    failed = os.path.join(tmp_root, f"{name}_failed")
    try:
        if os.path.isdir(failed):
            shutil.rmtree(failed, ignore_errors=True)
        if os.path.isdir(target_dir):
            shutil.move(target_dir, failed)
        shutil.move(moved_old, target_dir)
    except OSError as e:
        run_log.error("php", t("升级回滚失败：{err}", err=f"{type(e).__name__}: {e}"))
        return False
    shutil.rmtree(failed, ignore_errors=True)
    run_log.warn("php", t("升级验证失败，已回滚到旧版本：{name}", name=name))
    return True


def install(pkg: PhpPackage, config: Config, progress=None,
            stop_event=None) -> InstallResult:
    """执行完整安装流程。

    progress(stage, ratio, detail)：stage 为 下载/校验/解压/落盘/生成配置/验证；
    ratio 为 0~1 进度（None 表示不确定阶段），detail 为补充说明（如「12.3 MB / 34.5 MB」）。
    也兼容只接收 (stage, ratio) 两参的旧回调。
    stop_event: ``threading.Event``，置位后中断下载并返回 ``cancelled=True``
    （已下载部分留在 ``.part``，下次同版本安装自动续传）。
    任何一步失败均清理临时文件；目标目录冲突 / 端口冲突提前返回不触碰磁盘。
    """
    def report(stage: str, ratio: float | None = None, detail: str = ""):
        if not progress:
            return
        try:
            progress(stage, ratio, detail)
        except TypeError:  # 旧签名的回调
            progress(stage, ratio)

    name = install_dir_for(pkg.series)
    target_dir = os.path.join(WNRP_ROOT, name)
    port = default_port_for(name, config)
    # 目标目录已存在：是 PHP 版本目录 → 版本内升级（同目录换新小版本，保留 php.ini）；
    # 不是 PHP 目录 → 拒绝覆盖，绝不误删用户数据
    upgrade = False
    moved_old = ""   # 升级时旧版本目录整体挪去的位置（失败原样搬回）
    saved_ini = ""   # 用户自定义 php.ini 暂存位置
    if os.path.exists(target_dir):
        has_php = os.path.isfile(os.path.join(target_dir, CLI_NAME)) or \
            os.path.isfile(os.path.join(target_dir, "php-cgi.exe"))
        if not has_php:
            return InstallResult(
                False, t("目标目录 {dir} 已存在且不是 PHP 版本目录，拒绝覆盖。",
                          dir=target_dir), name=name)
        pids = [p for p in pu.port_to_pid_fast(port) if pu.is_pid_alive_fast(p)]
        if pids:
            return InstallResult(
                False, t("{name} 正在运行（PID {pids}），请先停止该版本再升级。",
                          name=name, pids="、".join(map(str, pids))),
                name=name, port=port)
        upgrade = True

    conflict = config.validate_unique(name, port)
    if conflict:
        return InstallResult(
            False,
            t("{conflict}\n请在安装完成后到「编辑端口」中为该版本调整端口，"
              "并同步修改 nginx vhost 的 fastcgi_pass。",
              conflict=conflict),
            name=name, port=port,
        )

    tmp_root = TMP_ROOT
    os.makedirs(tmp_root, exist_ok=True)
    zip_path = os.path.join(tmp_root, os.path.basename(pkg.url))
    extract_dir = os.path.join(tmp_root, f"{name}_src")
    target_ready = False
    succeeded = False
    old_modules: set[str] = set()
    try:
        # 1. 下载：先报「连接中」占位（Range 探测 + 建连可能数秒），首字节到达后
        #    才有字节进度；detail 附平均速度，运行日志留痕便于排查「到底在不在下」
        report("下载", None, t("正在连接服务器…"))
        run_log.info("php", t("开始下载 PHP 安装包：{url}", url=pkg.url))
        dl = {"t0": time.monotonic(), "t_first": 0.0, "done0": 0}

        def dl_progress(done: int, total: int):
            now = time.monotonic()
            if done and not dl["t_first"]:
                dl["t_first"], dl["done0"] = now, done
            detail = f"{_mb(done)} / {_mb(total)}" if total else _mb(done)
            if dl["t_first"] and now > dl["t_first"]:
                speed = (done - dl["done0"]) / (now - dl["t_first"]) / 1048576
                detail += f" · {speed:.1f} MB/s"
            report("下载", (done / total) if total else None, detail)

        download_with_progress(pkg.url, zip_path, dl_progress, stop_event=stop_event)
        dl_secs = time.monotonic() - dl["t0"]
        run_log.info("php", t("下载完成：{size}，耗时 {s} 秒",
                              size=_mb(max(os.path.getsize(zip_path), 0)),
                              s=f"{dl_secs:.0f}"))

        # 2. SHA-256 校验（archives 无元数据时跳过，空串 verify_sha256 返回 True）
        report("校验", None)
        if not verify_sha256(zip_path, pkg.sha256):
            return InstallResult(
                False,
                t("SHA-256 校验失败：文件可能被篡改或下载不完整，已自动清理临时文件。"),
                name=name,
            )

        # 3. 解压到临时目录
        report("解压", 0.0)
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir, ignore_errors=True)
        os.makedirs(extract_dir, exist_ok=True)
        extract_zip_safe(zip_path, extract_dir, lambda done, total: report("解压", done / total))
        root = _find_real_root(extract_dir)
        if not os.path.exists(os.path.join(root, "php-cgi.exe")) and \
                not os.path.exists(os.path.join(root, CLI_NAME)):
            raise RuntimeError(t("解压内容异常：未找到 php.exe / php-cgi.exe"))

        # 4. 落盘到 C:\wnrp\php{XX}；升级时先整体挪走旧目录（失败可原样恢复）
        report("落盘", None)
        if upgrade:
            # 旧版本的模块清单：升级后用作对比基线（落盘前旧目录仍在原位）
            old_modules = probe_runtime(target_dir).modules
        if upgrade:
            moved_old = os.path.join(tmp_root, f"{name}_old")
            if os.path.exists(moved_old):
                shutil.rmtree(moved_old, ignore_errors=True)
            old_ini = os.path.join(target_dir, INI_NAME)
            if os.path.isfile(old_ini):
                saved_ini = os.path.join(tmp_root, f"{name}_php.ini.keep")
                shutil.copy2(old_ini, saved_ini)
            shutil.move(target_dir, moved_old)
        os.makedirs(target_dir, exist_ok=True)
        for item in os.listdir(root):
            shutil.move(os.path.join(root, item), os.path.join(target_dir, item))
        target_ready = True

        # 5. php.ini：升级时保留用户自定义配置；全新安装按模板生成（CLI 与 FastCGI 共用）
        report("生成配置", None)
        if saved_ini and os.path.isfile(saved_ini):
            shutil.copy2(saved_ini, os.path.join(target_dir, INI_NAME))
        else:
            generate_ini(target_dir)

        # 6. 端口持久化
        config.set_port(name, port)

        # 7. 运行验证：php -v 版本 + 启动期扩展告警；升级时对照旧版模块清单
        report("验证", None)
        probe = probe_runtime(target_dir)

        # 升级：新版本不可用（php -v 失败 / 扩展加载失败）→ 自动回滚到旧版本。
        # 旧版本已被验证过可用，这是升级闭环里唯一需要「还原」的分支。
        reason = ""
        if probe.version is None:
            if _detect_vc_missing(probe.text):
                reason = t("缺少 VC 运行时导致无法运行：\n{detail}\n"
                           "请下载安装对应的 vc_redist.x64.exe（{compiler} 对应运行库）后重试。",
                           detail=probe.text.strip()[:300], compiler=pkg.compiler)
            else:
                reason = t("php -v 验证失败：\n{detail}", detail=probe.text.strip()[:300])
        elif probe.startup_errors:
            reason = t("扩展加载失败：\n{detail}", detail="\n".join(probe.startup_errors))
        if upgrade and reason:
            if _rollback_upgrade(target_dir, moved_old, tmp_root, name):
                moved_old = ""   # 已搬回，finally 不再处理
                return InstallResult(
                    False, t("{name} 升级失败，已自动回滚到旧版本。\n{reason}",
                             name=name, reason=reason),
                    name=name, port=port, dir=target_dir, rolled_back=True)
            return InstallResult(
                False, t("{name} 升级失败，且自动回滚未成功；旧版本备份位于：{path}\n{reason}",
                         name=name, path=moved_old, reason=reason),
                name=name, port=port, dir=target_dir)

        # 全新安装：php -v 失败才算失败（保持原行为）
        if probe.version is None:
            if _detect_vc_missing(probe.text):
                return InstallResult(
                    False,
                    t("{name} 已安装，但缺少 VC 运行时导致无法运行：\n{detail}\n"
                      "请下载安装对应的 vc_redist.x64.exe（{compiler} 对应运行库）后重试。",
                      name=name, detail=probe.text.strip()[:300], compiler=pkg.compiler),
                    name=name, port=port, dir=target_dir,
                )
            return InstallResult(
                False, t("{name} 已安装，但 php -v 验证失败：\n{detail}",
                         name=name, detail=probe.text.strip()[:300]),
                name=name, port=port, dir=target_dir,
            )

        # 成功路径：启动告警（全新安装）与模块缺失（升级）只作为警告返回，不回滚
        warnings: list[str] = []
        if probe.startup_errors:
            warnings.append(t("部分扩展未能加载（已保留安装，请在 PHP 页的「扩展」列检查）：\n{detail}",
                              detail="\n".join(probe.startup_errors)))
        if upgrade:
            lost = sorted(old_modules - probe.modules)
            if lost:
                warnings.append(t("新版本缺少旧版已加载的模块：{mods}（请检查扩展文件与 php.ini）",
                                  mods="、".join(lost)))
        succeeded = True
        if upgrade:
            head = t("PHP {version} 升级成功（{name}，默认端口 {port}）",
                     version=probe.version, name=name, port=port)
        else:
            head = t("PHP {version} 安装成功（{name}，默认端口 {port}）",
                     version=probe.version, name=name, port=port)
        return InstallResult(
            True, "\n".join([head, *warnings]),
            name=name, version=probe.version, port=port, dir=target_dir,
            warnings=warnings,
        )
    except DownloadCancelled:
        return InstallResult(False, t("已取消下载。"), name=name, cancelled=True)
    except Exception as e:  # noqa: BLE001
        return InstallResult(False, t("安装失败：{err}",
                                      err=f"{type(e).__name__}: {e}"), name=name)
    finally:
        # 清理临时文件（下载包 + 解压目录 + php.ini 暂存）
        for p in (zip_path, extract_dir, saved_ini):
            try:
                if os.path.isfile(p):
                    os.remove(p)
                elif os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass
        # 升级：仅「真正成功」才清掉旧版本备份；其余情况（异常、落盘中断、
        # 或新版已落盘但验证失败）一律回滚到旧版本。
        # 注意：旧实现在 target_ready=True 时直接删除旧版本备份，导致新版验证失败
        # 无法恢复——这是本轮修复的核心缺陷。
        if moved_old and os.path.isdir(moved_old):
            if succeeded:
                shutil.rmtree(moved_old, ignore_errors=True)
            else:
                _rollback_upgrade(target_dir, moved_old, tmp_root, name)
        # 全新安装落盘未完成时清理目标目录，避免残留半成品。
        # 升级场景绝不走这里：目标目录是旧版本本体，恢复由上面 moved_old 分支负责
        if not target_ready and not upgrade and os.path.exists(target_dir):
            shutil.rmtree(target_dir, ignore_errors=True)
