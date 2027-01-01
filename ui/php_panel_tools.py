# -*- coding: utf-8 -*-
"""PHP 页版本级工具：端口、ini、调优、扩展、Composer、终端等。"""
import os
from tkinter import messagebox
from core import process_utils as pu
from core.config import IS_WIN
from core.health_monitor import HealthMonitor
from core.i18n import t


class PhpToolsMixin:
    """PHP 页版本级工具：端口、ini、调优、扩展、Composer、终端等。由 PhpPanel 组合使用（见 php_panel.py）。"""

    # ------------------------------------------------------------------ #
    # 端口 / 配置
    # ------------------------------------------------------------------ #
    def _edit_port(self) -> None:
        v = self._selected()
        if v is None:
            return
        from .dialogs import PortDialog
        PortDialog(self, v, self.config, on_saved=self.refresh_versions)

    def _view_ini(self) -> None:
        v = self._selected()
        if v is None:
            return
        from .dialogs import IniDialog
        IniDialog(self, v, self.php_mgr)

    def _edit_ini(self) -> None:
        v = self._selected()
        if v is None:
            return
        if not self.php_mgr.ini_ready(v):
            messagebox.showwarning(
                t("无独立配置文件"),
                t("[{name}] 还没有生效的 php.ini：{path}\n"
                  "请先点「初始化 php.ini」生成配置，再使用该功能。",
                  name=v.name, path=self.php_mgr.ini_target(v)),
                parent=self,
            )
            return
        from .dialogs import IniEditDialog
        self._bind_metrics_refresh(IniEditDialog(
            self, v, self.php_mgr,
            on_restart=lambda: self._operate("restart"),
        ))

    def _recommend_settings(self) -> None:
        """按本机硬件给出 php.ini 的开发环境推荐值，由用户勾选后写入。"""
        v = self._selected()
        if v is None:
            return
        if not self.php_mgr.ini_ready(v):
            messagebox.showwarning(
                t("无独立配置文件"),
                t("[{name}] 还没有生效的 php.ini：{path}\n"
                  "请先点「初始化 php.ini」生成配置，再使用该功能。",
                  name=v.name, path=self.php_mgr.ini_target(v)),
                parent=self,
            )
            return
        from core import tuning

        profile = tuning.detect_machine()
        items = tuning.php_suggestions(v.ini, profile, v.display)
        if not items:
            messagebox.showinfo(
                t("推荐设置"),
                t("[{name}] 的 php.ini 已经符合开发环境推荐值，无需改动。", name=v.name),
                parent=self,
            )
            return
        from .tuning_dialog import TuningDialog
        self._bind_metrics_refresh(TuningDialog(
            self,
            t("PHP 推荐设置 · {name}", name=v.name),
            t("配置文件：{file}", file=v.ini),
            profile, items, tuning.php_notes(),
            lambda picked: self._apply_tuning(v, picked),
            php_name=v.name,
            php_running=bool(v.running),
            on_restart=lambda: self._operate("restart"),
        ))

    def _apply_tuning(self, v, items) -> tuple[bool, str]:
        """写入勾选的推荐项；返回 (是否成功, 提示文本)。"""
        from core import tuning

        res = tuning.apply_php(v.ini, items)
        self.notify(t("已按推荐值更新 {count} 项配置（{name}）",
                      count=res.get("changed", 0), name=v.name))
        return True, t("已更新 {count} 项配置，备份保留于：\n{backup}",
                       count=res.get("changed", 0), backup=res.get("backup", ""))

    def _init_ini(self) -> None:
        """为没有生效配置的 PHP 版本生成 php.ini（官方模板优先，其次内置骨架）。"""
        v = self._selected()
        if v is None:
            return
        target = self.php_mgr.ini_target(v)
        if os.path.exists(target):
            messagebox.showinfo(
                t("初始化 php.ini"),
                t("[{name}] 已有配置文件：{path}", name=v.name, path=target),
                parent=self,
            )
            self._update_buttons()
            return
        src, src_desc = self.php_mgr.ini_template(v)
        if not messagebox.askyesno(
                t("初始化 php.ini"),
                t("[{name}] 当前没有生效的 php.ini，「编辑配置 / 推荐设置」不可用。\n\n"
                  "将生成：{path}\n来源：{src}\n\n生成后需重启该版本生效。是否继续？",
                  name=v.name, path=target, src=src_desc),
                parent=self):
            return
        ok, msg = self.php_mgr.init_ini(v)
        if not ok:
            self.notify(msg)
            messagebox.showerror(t("初始化 php.ini"), msg, parent=self)
            return
        self.notify(msg)
        messagebox.showinfo(t("初始化 php.ini"), msg, parent=self)
        # v.ini 已同步：直接重绘本行，无需重新扫描
        self._update_rows()

    def _open_xdebug(self) -> None:
        """Xdebug 调试开关（写 php.ini，自动备份 + 自检，失败还原）。"""
        v = self._selected()
        if v is None:
            return
        from .xdebug_dialog import XdebugDialog
        self._bind_metrics_refresh(
            XdebugDialog(self, v, on_restart=lambda: self._operate("restart"),
                         notify=lambda msg: self.notify(msg)))

    def _self_check(self) -> None:
        v = self._selected()
        if v is None:
            return
        from .dialogs import SelfCheckDialog
        SelfCheckDialog(self, v, HealthMonitor())

    def _download_version(self) -> None:
        """macOS 引导 Homebrew；Windows 打开官方下载安装对话框。"""
        if not IS_WIN:
            messagebox.showinfo(
                t("macOS 安装 PHP 版本"),
                t("macOS 下请用 Homebrew 安装，Gearbox 会自动发现已安装的 keg：\n\n"
                  "  brew install php@8.1        # 示例：PHP 8.1\n"
                  "  brew install php@7.4 php@5.6\n\n"
                  "安装完成回到本页点「刷新」即出现新版本。\n"
                  "也可以自行放置官方二进制到 ~/wnrp/phpNN/（含 bin/php-cgi）后刷新。"),
                parent=self,
            )
            return

        def on_installed():
            self.notify(t("新版本已安装，正在刷新列表…"))
            self.refresh_versions()

        from .download_dialog import DownloadDialog
        DownloadDialog(self, self.php_mgr, self.config, on_installed=on_installed)

    def _manage_ext(self) -> None:
        v = self._selected()
        if v is None:
            return
        if not IS_WIN:
            messagebox.showinfo(
                t("macOS 扩展管理"),
                t("[{name}] 运行于 macOS，扩展不再使用 Windows .dll 安装页：\n\n"
                  "已随 brew 公式编译的扩展（redis/memcached/imap 等）装好即默认加载；\n"
                  "其它 PECL 扩展请在终端安装（默认装到当前 brew 默认 PHP，多版本并存时\n"
                  "建议先切 keg：brew link php@8.1 --force）：\n"
                  "  pecl install redis\n\n"
                  "启用/禁用请点上方「编辑配置」改对应 php.ini：\n"
                  "  extension=redis.so\n"
                  "brew 的 ini 一般在 /opt/homebrew/etc/php/<版本>/php.ini"
                  "（Intel 前缀为 /usr/local）。",
                  name=v.name),
                parent=self,
            )
            return
        from .extension_dialog import ExtensionDialog
        self._bind_metrics_refresh(ExtensionDialog(
            self, v, self.php_mgr,
            on_restart=lambda: self._operate("restart"),
        ))

    def _composer(self) -> None:
        """检测 Composer，并在所选 PHP 版本的 PATH 下打开终端查看版本。"""
        v = self._selected()
        if v is None:
            return
        from core import tool_manager

        info = tool_manager.info()
        if not info["ok"]:
            messagebox.showinfo(t("Composer"), info["message"], parent=self)
            self.notify(t("未检测到 Composer"))
            return
        if tool_manager.open_composer_terminal(php_dir=v.dir):
            self.notify(t("Composer（{ver}）已在终端打开 · PHP 版本：{name}",
                          ver=info["version"], name=v.name))
        else:
            messagebox.showinfo(
                t("Composer"),
                t("已检测到 Composer：{path}\n{ver}\n\n"
                  "无法自动打开终端，可手动执行：\n"
                  "  set PATH={dir};%PATH%\n  composer -V",
                  path=info["path"], ver=info["version"], dir=v.dir),
                parent=self,
            )

    def _open_terminal(self) -> None:
        """新开终端，PATH 前置所选 PHP 版本目录（新窗口生效）。"""
        v = self._selected()
        if v is None:
            return
        if pu.open_terminal(cwd=v.dir, path_prepend=v.dir):
            self.notify(t("已打开终端：{name}（PATH 已前置该版本目录）", name=v.name))
        else:
            messagebox.showwarning(
                t("无法打开终端"),
                t("未找到可用的终端程序。可手动执行：\n  set PATH={dir};%PATH%", dir=v.dir),
                parent=self,
            )
