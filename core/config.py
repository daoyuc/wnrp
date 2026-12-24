# -*- coding: utf-8 -*-
"""配置加载 / 保存 / 端口映射管理。

- 端口映射持久化到 phpvm/config.json
- 默认端口映射与现有脚本约定保持一致：
  php82 -> 9000（主版本，vhost 默认指向）
  php74 -> 9074（start_php74.bat 已改为 9074）
  php   -> 9001（与 fund.conf / type_test.conf 的 vhost 兼容）
  其余按版本号规则：9056 / 9072 / 9073 / 9080 / 9081
"""
import copy
import json
import os
import re
import sys

from . import app_paths, file_backup

IS_WIN = sys.platform.startswith("win")

# 环境根目录：Windows 默认 C:\wnrp；macOS/Linux 默认 ~/wnrp（可用 WNRP_ROOT 覆盖）
WNRP_ROOT = os.environ.get("WNRP_ROOT") or (
    r"C:\wnrp" if IS_WIN else os.path.join(os.path.expanduser("~"), "wnrp")
)


def default_config_path() -> str:
    """配置文件路径（由 core/app_paths.py 判定数据目录）。

    - 源码 / 绿色版（包目录可写）：包目录内的 config.json，与历史行为一致；
    - 安装包（.app / Program Files 等只读目录）：~/.phpvm/config.json，
      这样升级替换程序文件时，端口映射与设置不会丢失。

    可用 ``PHPVM_CONFIG`` 环境变量强制指定（测试用）。
    """
    env = (os.environ.get("PHPVM_CONFIG") or "").strip()
    return os.path.expanduser(env) if env else app_paths.data_file("config.json")


CONFIG_PATH = default_config_path()

DEFAULT_PORTS = {
    "php": 9001,     # PHP 5.x 老版本（start_nginx-php72.bat 中曾用 9001）
    "php56": 9056,
    "php72": 9072,
    "php73": 9073,
    "php74": 9074,   # 已按用户要求改为 9074
    "php8": 9080,
    "php81": 9081,
    "php82": 9000,   # 主版本，vhost 默认指向
    "php85": 9085,
}

# 功能开关等设置（持久化到 config.json 的 settings 字段）
DEFAULT_SETTINGS = {
    "auto_recover_crash": False,  # php-cgi 崩溃后自动重启（自愈），默认关闭
    "auto_recover_limit": 3,      # 每小时每版本自愈次数上限
    "lang": None,                 # 界面语言；None = 跟随系统 locale（内置 en/zh_CN/zh_TW/ja/ko + 已安装语言包）
    "sqlite_last_db": "",         # SQLite 查询页上次打开的数据库文件（下次启动自动带回）
    "last_page": "",              # 主窗口上次停留的导航页 key（重启恢复，失效回落首页）
    "log_last_source": "",        # 日志页上次选择的来源（分组::标签，重启恢复）
    "mail_php": "",               # 邮件捕获页上次选择的 PHP 版本名
    # 新装默认关掉旧「SQLite 数据库」页（已并入「数据库」）以及非核心插件；
    # 升级用户若配置里已有 disabled_modules 键则保持原样，不会被默认值覆盖。
    "disabled_modules": [
        "sqlite",
        "access_insights",
        "cert_watch",
        "git_status",
        "keymouse",
        "net_sim",
        "php_errors",
        "port_scan",
        "project_launcher",
        "site_guard",
        "site_health",
        "front_dev",
        "pwa_ready",
        "laravel_workers",
        "spa_pair",
    ],
    "check_update_on_start": True,  # 启动时静默检查新版本（发现后仅状态栏提示）
    "skipped_version": "",          # 用户点过「跳过此版本」的版本号，启动检查不再提示
    "theme": "system",              # 界面主题：light / dark / aurora / system（跟随系统外观，见 core/theme.py）
    "mail_sink_port": 1025,         # 邮件捕获 SMTP sink 端口（仅 Windows，见 core/mail_sink.py）
    "start_services_on_launch": False,  # 启动 Gearbox 时自动启动全部服务（结果见「运行日志」页签）
    # 自动启动服务时启动哪些 PHP 版本（见 core/service_group.py PHP_SCOPES）：
    # newest=仅版本号最新（默认，避免一次拉起全部版本）/ used=站点实际引用+最新
    # / active=跟随 cmd 中生效的版本 / custom=按 PHP 页勾选 / all=全部版本
    "autostart_php_scope": "newest",
    # scope=custom 时开机自启的版本名（PHP 页「开机自启」列勾选，如 ["php82", "php85"]）
    "autostart_php_versions": [],
    # posix 下每个 PHP 版本的 php-cgi worker 数（PHP_FCGI_CHILDREN，ADR 40）。
    # 1 = 单进程（旧行为）；>=2 时 fork 多个 worker 并发处理请求（同一端口）。
    # Windows 版 php-cgi 不支持 fork，此项在 Windows 上被忽略（恒为单进程）。
    "php_workers": 4,
    # 额外 MySQL 实例目录（第三方安装位置，如 ["D:\\mysql"]）。面板/CLI 已自动
    # 探测常见位置、Windows 服务与 PATH，此项用于显式补充环境根以外的安装。
    "mysql_dirs": [],
    # SSH 命令片段（不含凭据；主机与密码单独存 ssh_hosts.json，见 core/ssh_store.py）
    "ssh_snippets": [],
    # 内置片段播种到第几版（0=还没播过，见 ssh_store.ensure_builtin_snippets）。
    # 用它而不是「片段表为空」来判断，用户把预置片段删光后不会再被塞回来。
    "ssh_snippets_builtin": 0,
    # 站点资源配额（软限制，ADR 25）：{站点标识: 配额字典}，见 core/site_quotas.py。
    # 注意 Config._load() 只加载 DEFAULT_SETTINGS 里已有的键，新增设置必须在此登记。
    "site_quotas": {},
    # Linux 服务后端："auto"（默认，Linux+systemd 且有单元时用 systemd）/
    # "native"（始终进程直管，开发机默认）/ "systemd"（强制，无 systemd 则回退）
    "service_backend": "auto",
    # 按发行版覆盖 systemd 单元名：{"mysql": "mariadb.service", "php82": "php8.2-fpm.service"}
    "service_units": {},
    # 系统包 nginx 的站点目录布局（ADR 43）：auto 时 Debian→sites-enabled、RHEL→conf.d，
    # 非 system 模式始终 vhost/；可强制 vhost / sites-enabled / conf.d
    "nginx_site_layout": "auto",
    # 每站点 PHP-FPM pool 文件（ADR 44）：默认 off；切 file 后写 pool.d，不创建 unit
    "fpm_pool_backend": "off",   # "off" | "file"
    "fpm_pool_dir": "",          # 空 = 按 PHP 系列探测 /etc/php/X.Y/fpm/pool.d 等
    "fpm_pool_socket_dir": "",   # 空 = /run/php
    "fpm_pool_user": "",         # 空 = www-data（Debian）或 nginx（RHEL 探测）
    "fpm_pool_group": "",
    "site_fpm_pools": {},        # {站点标识: {php, socket, pool_file, ...}}
    # cgroup v2 硬限制（ADR 31）：默认 soft（只做 nginx 软限制）。切 hard 前需
    # 运维装好 tools/phpvm_quota_helper.py 并在 sudoers 放行；unit 必须显式配置。
    "quota_backend": "soft",
    "quota_helper": "",          # 空 = /usr/local/bin/phpvm-quota-helper
    "quota_units": {},           # {站点标识: 站点专属 systemd unit 名}
    # 磁盘配额 P2a（ADR 32）：默认 off；探测只读，不写 fstab / projid / chattr
    "disk_quota_backend": "off",  # "off" | "project"
    "disk_quota_root": "",        # 空 = /www；docroot 必须在此之下（helper 内校验）
    # 插件设置（唯一落点）：{插件 key: {设置名: 值}}，见 core/plugins/settings.py
    "plugin_settings": {},
}


_BREW_PREFIX_CACHE: tuple[str, list[str]] | None = None


def brew_prefixes() -> list[str]:
    """返回存在的 Homebrew 前缀根（仅 posix；Windows 返回空）。

    用于 mac/Linux 自动发现 brew 安装的 php/nginx/redis。常见前缀：
    /opt/homebrew（Apple Silicon）、/usr/local（Intel）、/home/linuxbrew/.linuxbrew。
    同一进程内前缀几乎不变，按 ``HOMEBREW_PREFIX`` 缓存，避免反复 ``isdir``。
    """
    global _BREW_PREFIX_CACHE
    if IS_WIN:
        return []
    env = os.environ.get("HOMEBREW_PREFIX", "")
    if _BREW_PREFIX_CACHE is not None and _BREW_PREFIX_CACHE[0] == env:
        return list(_BREW_PREFIX_CACHE[1])
    cands = [
        env,
        "/opt/homebrew",
        "/usr/local",
        "/home/linuxbrew/.linuxbrew",
    ]
    out: list[str] = []
    for c in cands:
        c = c.rstrip("/")
        if c and c not in out and os.path.isdir(os.path.join(c, "opt")):
            out.append(c)
    _BREW_PREFIX_CACHE = (env, list(out))
    return out


def clear_brew_prefix_cache() -> None:
    """测试或前缀变化后丢弃缓存。"""
    global _BREW_PREFIX_CACHE
    _BREW_PREFIX_CACHE = None


def _derive_port(name: str) -> int:
    """未在默认映射表中的版本名推导端口。

    规则与目录约定一致：php{两位版本号} → 9000+版本号（php74→9074、
    php83→9083），保证多版本自动发现时默认端口互不冲突；无规则可循时回落 9000。
    """
    m = re.fullmatch(r"php(\d{2,3})", name)
    if m:
        return 9000 + int(m.group(1))
    return 9000


class Config:
    """Gearbox 配置：端口映射 + 功能设置 的加载与持久化。"""

    def __init__(self, config_path: str = CONFIG_PATH):
        self.config_path = config_path
        self.ports: dict[str, int] = dict(DEFAULT_PORTS)
        self.settings: dict = copy.deepcopy(DEFAULT_SETTINGS)
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.config_path):
            self.save()
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            saved = data.get("ports", {})
            for k, v in saved.items():
                try:
                    self.ports[str(k)] = int(v)
                except (TypeError, ValueError):
                    continue
            for k in DEFAULT_SETTINGS:
                if k in data.get("settings", {}):
                    self.settings[k] = data["settings"][k]
        except (OSError, json.JSONDecodeError):
            # 配置损坏：先把坏文件改名留档（便于人工找回端口映射），
            # 再回退默认并重新生成，绝不覆盖掉用户可能抢救的数据
            try:
                os.replace(self.config_path, self.config_path + ".broken")
            except OSError:
                pass
            self.save()

    def save(self) -> None:
        data = {"ports": self.ports, "settings": self.settings}
        try:
            file_backup.atomic_write_json(
                self.config_path, data, indent=2, fsync=False, prefix=".config-",
            )
        except OSError:
            pass

    def get_setting(self, key: str, default=None):
        return self.settings.get(key, DEFAULT_SETTINGS.get(key, default))

    def set_setting(self, key: str, value) -> None:
        self.settings[key] = value
        self.save()

    # ---- 界面语言 ----
    def get_lang(self) -> str:
        """返回当前界面语言 code；配置为空或语言包已卸载时按系统 locale 探测。"""
        from .i18n import available_languages, detect_language

        saved = self.settings.get("lang")
        return saved if saved in available_languages() else detect_language()

    def set_lang(self, lang: str) -> None:
        """持久化界面语言（None 表示恢复“跟随系统”）。"""
        from .i18n import available_languages

        if lang is None or lang in available_languages():
            self.settings["lang"] = lang
            self.save()

    def get_port(self, name: str) -> int:
        return self.ports.get(name, _derive_port(name))

    def set_port(self, name: str, port: int) -> None:
        self.ports[name] = int(port)
        self.save()

    @staticmethod
    def validate_port(port: int) -> str | None:
        """端口合法性校验，返回错误信息；合法返回 None。"""
        from .i18n import t

        if isinstance(port, bool) or not isinstance(port, int):
            return t("端口必须是整数")
        if not (1 <= port <= 65535):
            return t("端口必须在 1-65535 之间")
        return None

    def validate_unique(self, name: str, port: int) -> str | None:
        """校验端口在所有版本间唯一（排除自身）。"""
        from .i18n import t

        for other, p in self.ports.items():
            if other != name and p == port:
                return t("端口 {port} 已被 [{other}] 占用", port=port, other=other)
        return None
