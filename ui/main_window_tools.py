# -*- coding: utf-8 -*-
"""主窗口工具动作：更新、备份还原、Adminer、建站向导、cmd php 切换。"""
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox
from core.i18n import t
from . import theme
from .window_utils import rearm_poll
from .main_window_consts import CLI_PREFIX


class ToolsMixin:
    """主窗口工具动作：更新、备份还原、Adminer、建站向导、cmd php 切换。由 MainWindow 组合使用（见 main_window.py）。"""

    # ------------------------------------------------------------------ #
    # 软件更新
    # ------------------------------------------------------------------ #
    def open_update_dialog(self) -> None:
        """打开「软件更新」对话框（打开即检查一次）。"""
        self._update_label.configure(text="")
        from .update_dialog import UpdateDialog
        UpdateDialog(self, self.config, on_status=self.set_log)

    def _open_update_dir(self) -> None:
        """打开安装包下载缓存目录。"""
        from core import process_utils as pu
        from core import updater

        pu.open_path(updater.updates_dir())

    def _on_update_found(self, rel) -> None:
        """启动检查发现新版本：状态栏提示（不弹窗打扰）。"""
        self._update_label.configure(
            text=t("发现新版本 {ver}，点击升级", ver=rel.version))
        self.set_log(t("发现新版本 {ver}，可点击状态栏提示升级", ver=rel.version))

    # ------------------------------------------------------------------ #
    # 环境备份与迁移（F6）
    # ------------------------------------------------------------------ #
    def _export_backup(self) -> None:
        """导出环境配置为 zip（后台执行，仅配置，不含数据库数据）。"""
        dest = filedialog.asksaveasfilename(
            parent=self, title=t("导出环境配置"),
            defaultextension=".zip", initialfile="phpvm-env.zip",
            filetypes=[(t("Zip 压缩包"), "*.zip")])
        if not dest:
            return
        self.set_log(t("正在导出环境配置…"))

        def worker():
            from core import backup_bundle
            res = backup_bundle.export_bundle(dest, self.config)
            self._post(lambda: self._backup_done(res, True))

        threading.Thread(target=worker, daemon=True).start()

    def _restore_backup(self) -> None:
        """从 zip 恢复环境配置（改前备份；nginx -t 失败整体回滚）。"""
        src = filedialog.askopenfilename(
            parent=self, title=t("从备份恢复"),
            filetypes=[(t("Zip 压缩包"), "*.zip")])
        if not src:
            return
        if not messagebox.askyesno(
                t("从备份恢复"),
                t("将用备份覆盖当前环境配置（config.json / 站点配置 / nginx.conf / php.ini）。\n"
                  "恢复前会备份现有文件，nginx -t 失败会整体回滚。\n\n确定继续？"),
                parent=self):
            return
        self.set_log(t("正在恢复环境配置…"))

        def worker():
            from core import backup_bundle
            res = backup_bundle.restore_bundle(src, self.config)
            self._post(lambda: self._backup_done(res, False))

        threading.Thread(target=worker, daemon=True).start()

    def _backup_done(self, res: dict, exporting: bool) -> None:
        msg = res.get("message", "")
        if res.get("ok"):
            self.set_log(msg, "ok")
            messagebox.showinfo(
                t("导出环境配置") if exporting else t("从备份恢复"), msg, parent=self)
            if not exporting:
                self._refresh_panels()
        else:
            self.set_log(msg, "error")
            messagebox.showerror(t("操作失败"), msg, parent=self)

    # ------------------------------------------------------------------ #
    # 数据库 GUI（Adminer，F9）
    # ------------------------------------------------------------------ #
    def _install_adminer(self) -> None:
        """下载 Adminer 并托管为本地站点（会写 hosts，可能请求系统授权）。"""
        if not messagebox.askyesno(
                t("安装 / 更新 Adminer"),
                t("将下载 Adminer 单文件并创建站点 http://{domain}，"
                  "同时写入 hosts（可能请求系统授权）。\n\n确定继续？",
                  domain="adminer.test"),
                parent=self):
            return
        self.set_log(t("正在安装 Adminer…"))

        def worker():
            from core import adminer
            res = adminer.install(self.config, hosts=True, reload=True)
            self._post(lambda: self._adminer_done(res))

        threading.Thread(target=worker, daemon=True).start()

    def _adminer_done(self, res: dict) -> None:
        msg = res.get("message", "")
        warns = res.get("warnings") or []
        if warns:
            # 未运行的 PHP 会让站点 502：不能只报「安装成功」
            msg = msg + "\n\n" + "\n".join(warns)
        if res.get("ok"):
            self.set_log(msg, "ok")
            messagebox.showinfo(t("安装 / 更新 Adminer"), msg, parent=self)
            self._refresh_panels()
        else:
            self.set_log(msg, "error")
            messagebox.showerror(t("操作失败"), msg, parent=self)

    def _open_adminer(self) -> None:
        """在浏览器打开 Adminer；未安装时询问是否现在安装。"""
        from core import adminer
        st = adminer.status(self.config)
        if not st.get("installed"):
            if messagebox.askyesno(t("打开 Adminer"),
                                   t("尚未安装 Adminer，是否现在安装？"), parent=self):
                self._install_adminer()
            return
        webbrowser.open(st["url"])
        self.set_log(t("已在浏览器打开 {url}", url=st["url"]))

    def _open_site_wizard(self) -> None:
        """打开「新建站点」向导（Nginx 管理页入口），完成后刷新站点映射列表。"""
        def on_done() -> None:
            # 站点映射页可能还没被访问过（惰性构造）：未构造时不必为了刷新
            # 把整页建出来，它首次打开时的 __init__ 本来就会加载最新列表。
            panel = self.vhost_panel
            if panel is not None and getattr(panel, "built", True):
                panel.refresh()

        from .site_wizard import SiteWizardDialog
        SiteWizardDialog(self, self.config, on_done=on_done)

    # cmd php 版本展示 / 切换
    def _open_cli_switch(self) -> None:
        from .dialogs import CliSwitchDialog
        CliSwitchDialog(self, self.php_mgr, on_switched=self._refresh_cli)

    def _refresh_cli(self) -> None:
        """后台读取当前 cmd php 生效版本（含 User/Machine PATH 顺序），避免阻塞 UI。"""
        def worker():
            try:
                from core import path_manager
                info = path_manager.get_cli_info()
            except Exception:  # noqa: BLE001
                info = {"dir": None, "name": None, "version": None}
            self._cli_queue.put(info)

        threading.Thread(target=worker, daemon=True).start()
        self._poll_cli()

    def _poll_cli(self) -> None:
        try:
            if not self.winfo_exists():  # 窗口已销毁：停止轮询
                return
        except tk.TclError:
            return
        try:
            info = self._cli_queue.get_nowait()
        except queue.Empty:
            rearm_poll(self, self._poll_cli, 100)
            return
        try:
            name, version = info.get("name"), info.get("version")
            if not name:
                self._appbar.set_cli(
                    theme.GRAY, t("{prefix}：未启用 wnrp 版本", prefix=CLI_PREFIX))
                return
            running_fg = theme.OK if version != t("未知") else theme.ERR
            self._appbar.set_cli(
                running_fg,
                t("{prefix}：{name} · PHP {version}",
                  prefix=CLI_PREFIX, name=name, version=version))
        except tk.TclError:
            pass
