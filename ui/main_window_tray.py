# -*- coding: utf-8 -*-
"""主窗口托盘、关闭 / 重启流程与跨线程回调派发。"""
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from core import crash_watchdog, run_log
from core.config import IS_WIN
from core.i18n import t
from . import theme
from .tray_menu import build_tray_menu
from .window_utils import fit_window
from .main_window_consts import APP_TITLE


class TrayMixin:
    """主窗口托盘、关闭 / 重启流程与跨线程回调派发。由 MainWindow 组合使用（见 main_window.py）。"""

    # ------------------------------------------------------------------ #
    # 系统托盘 / 关闭行为
    def _init_tray(self) -> None:
        """初始化系统托盘。仅 Windows 支持；macOS/Linux 暂以 Dock 驻留代替。"""
        if not IS_WIN:
            self._tray = None
            return
        from .tray import TrayIcon  # 延迟导入：tray 模块依赖 Win32，仅 Windows 可用

        try:
            self._tray = TrayIcon(
                self.winfo_id(),
                tip=APP_TITLE,
                on_show=self._show_window,
                on_exit=self._real_quit,
                menu_builder=self._build_tray_menu,
            )
        except Exception:  # noqa: BLE001
            self._tray = None

    def _on_unmap(self, event) -> None:
        """最小化（iconic）时：有托盘则隐藏到托盘；无托盘交给 Dock 正常最小化。"""
        try:
            if self._tray is not None and self.state() == "iconic":
                self.withdraw()
        except tk.TclError:
            pass

    def _show_window(self) -> None:
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()
        self._refresh_panels()

    # ------------------------------------------------------------------ #
    # 托盘动态菜单：委托 ui.tray_menu.build_tray_menu 生成纯数据结构
    def _build_tray_menu(self) -> list[dict]:
        return build_tray_menu(
            self.nginx_mgr, self.redis_mgr, self.mysql_mgr, self.php_mgr,
            is_normal_window=(self.state() == "normal"),
            on_all_services=self._all_services,
            on_withdraw=self.withdraw,
            on_action=self._tray_action,
        )

    def _tray_action(self, target, action: str, arg=None) -> None:
        """托盘菜单操作：后台线程执行（start/stop 含等待探测），结果经队列回 UI。

        target：php 版本对象 / "nginx" / "redis"；redis 时 arg 为实例对象。
        """
        if target == "nginx":
            mgr, call_arg = self.nginx_mgr, None
        elif target == "redis":
            mgr, call_arg = self.redis_mgr, arg
        elif target == "mysql":
            mgr, call_arg = self.mysql_mgr, arg
        else:
            mgr, call_arg = self.php_mgr, target

        def worker():
            level = "info"
            try:
                if call_arg is None:
                    msg = getattr(mgr, action)()
                else:
                    msg = getattr(mgr, action)(call_arg)
            except Exception as e:  # noqa: BLE001
                msg = t("{name}：{text}", name=type(e).__name__, text=str(e))
                level = "error"
            # 手动停止 → 解除守护看护；启动/重启 → 纳入守护看护
            if not isinstance(target, str):
                try:
                    if action == "stop":
                        if t("已停止") in msg or t("未在运行") in msg:
                            crash_watchdog.unwatch(target.name)
                    elif action in ("start", "restart"):
                        crash_watchdog.watch_version(target.name)
                except Exception:  # noqa: BLE001
                    pass
            self._tray_queue.put((msg, level))

        threading.Thread(target=worker, daemon=True).start()
        self._start_tray_drain()

    # ------------------------------------------------------------------ #
    # 通用回调队列：worker → 主线程
    # ------------------------------------------------------------------ #
    def _post(self, fn) -> None:
        """把回调投递到主线程执行（**worker 线程安全**：只入队，不碰 Tk）。

        drain 循环由主线程在启动时挂一次（常驻自循环），因此这里不调 ``after()``
        —— 启动期主线程还没进 ``mainloop()``，worker 调 ``after()`` 会抛
        ``RuntimeError: main thread is not in main loop``，且 ``_ui_draining``
        若已被置 True 就会永久早退，队列消息被静默丢弃（见 ``docs/ARCHITECTURE.md``）。
        """
        self._ui_queue.put(fn)

    @staticmethod
    def _run_ui_callback(fn) -> None:
        fn()

    def _start_ui_drain(self) -> None:
        """挂起常驻 drain 循环（幂等；**必须在主线程调用**）。"""
        self._ui_drainer.start()

    def _start_tray_drain(self) -> None:
        """启动托盘/操作结果队列的唯一消费者（幂等）。"""
        self._tray_drainer.start()

    def _on_tray_batch(self, items: list) -> None:
        for item in items:
            msg, level = item if isinstance(item, tuple) else (item, "info")
            self.set_log(msg, level)
            if self._tray is not None:
                try:
                    self._tray.show_balloon("phpvm", str(msg)[:200])
                except Exception:  # noqa: BLE001
                    pass
        # 操作完成 → 立即刷新各面板状态
        self._refresh_panels()

    def _on_close(self) -> None:
        """点击关闭按钮：弹「重启 / 退出」选择框。

        macOS/Linux 无托盘：重启 / 退出 / 取消；
        Windows 有托盘时额外提供「最小化到托盘」。
        """
        self._close_dialog(show_tray=self._tray is not None)

    def _close_dialog(self, show_tray: bool) -> None:
        dlg = tk.Toplevel(self)
        dlg.title(t("关闭 phpvm"))
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        dlg.configure(bg=theme.BG)
        theme.setup_style(dlg)

        def choose(action: str) -> None:
            dlg.destroy()
            if action == "tray":
                self.withdraw()
            elif action == "restart":
                self._do_restart()
            elif action == "exit":
                self._real_quit()

        # 按钮栏先 pack 到底部：屏幕可用高度不足时按钮仍优先可见
        frm = ttk.Frame(dlg)
        frm.pack(side="bottom", pady=(0, 12))

        ttk.Label(dlg, text=t("要如何关闭 phpvm？"), style="Title.TLabel").pack(
            pady=(16, 6)
        )
        if show_tray:
            ttk.Label(
                dlg, text=t("可最小化到系统托盘后台运行，或完全退出。"),
                style="SubTitle.TLabel",
            ).pack(pady=(0, 12))

        # 安全默认在前：托盘 / 取消用 Accent；重启降为普通，避免误点中断手头工作
        if show_tray:
            ttk.Button(frm, text=t("最小化到托盘"), style="Accent.TButton",
                       command=lambda: choose("tray")).pack(
                side="left", padx=theme.PAD_SM
            )
        btn_cancel = ttk.Button(
            frm, text=t("取消"),
            style=("Accent.TButton" if not show_tray else "TButton"),
            command=dlg.destroy,
        )
        btn_cancel.pack(side="left", padx=theme.PAD_SM)
        ttk.Button(frm, text=t("退出"), style="Danger.TButton",
                   command=lambda: choose("exit")).pack(side="left", padx=theme.PAD_SM)
        ttk.Button(frm, text=t("重启"),
                   command=lambda: choose("restart")).pack(side="left", padx=theme.PAD_SM)

        # 按可用工作区收敛尺寸并定位：按钮栏已固定底部，保证右下角按钮不被遮挡
        fit_window(dlg, self, width=430 if show_tray else 330,
                   height=160 if show_tray else 150)
        try:
            btn_cancel.focus_set()
        except tk.TclError:
            pass

        dlg.wait_window()

    def _do_restart(self) -> None:
        """重启 phpvm（整体应用）：先拉起全新进程，再退出当前实例。

        新进程通过环境变量 PHPVM_RESTART=1 告知 main.py 这是「重启」拉起，
        在遇到单例锁（socket / 互斥体）被旧实例占用时短暂轮询等待，
        避开退出竞态（见 main.py）。
        """
        exe = sys.executable
        if IS_WIN:
            # GUI 应用：优先用 pythonw，避免弹出黑色控制台窗口
            pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
            if os.path.exists(pyw):
                exe = pyw
        script = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py"
        )
        env = dict(os.environ, PHPVM_RESTART="1")
        try:
            subprocess.Popen([exe, script], env=env)
        except OSError as e:
            run_log.error("app", t("无法启动新进程：{msg}", msg=e))
            messagebox.showerror(
                t("重启"), t("无法启动新进程：{msg}", msg=e), parent=self
            )
            return
        run_log.info("app", t("正在重启 phpvm（拉起新进程后退出当前实例）"))
        self._real_quit()

    def destroy(self) -> None:
        """销毁窗口前取消全部挂起的 after 定时器，杜绝关闭后的 Tcl 回调残留。

        只调 ``after cancel`` 而不调 ``self.after_cancel``：后者会把属于子控件的
        Tcl 命令从解释器删掉却不清子控件的 ``_tclCommands``，随后 ``super().destroy()``
        销毁子控件时会重复删除并抛 ``TclError: can't delete Tcl command``。
        """
        try:
            for aid in self.tk.call("after", "info"):
                try:
                    self.tk.call("after", "cancel", aid)
                except tk.TclError:
                    pass
        except tk.TclError:
            pass
        super().destroy()

    def _real_quit(self) -> None:
        run_log.info("app", t("用户退出 phpvm"))
        if self._tray:
            self._tray.remove()
            self._tray = None
        self.destroy()
