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
                    self._tray.show_balloon("Gearbox", str(msg)[:200])
                except Exception:  # noqa: BLE001
                    pass
        # 操作完成 → 立即刷新各面板状态
        self._refresh_panels()

    def _on_close(self) -> None:
        """点击关闭按钮：弹「重启 / 退出」选择框。

        macOS/Linux 无托盘：重启 / 退出 / 取消；
        Windows 有托盘时额外提供「最小化到托盘」。
        """
        # 选择框是 wait_window 阻塞式（内部跑嵌套事件循环）：重复点关闭时不能再
        # 叠一个，否则关掉上面那个后下面那个还留着，看起来就是「残留窗口」。
        if getattr(self, "_close_dialog_open", False):
            return
        self._close_dialog_open = True
        try:
            self._close_dialog(show_tray=self._tray is not None)
        finally:
            self._close_dialog_open = False

    def _close_dialog(self, show_tray: bool) -> None:
        dlg = tk.Toplevel(self)
        dlg.title(t("关闭 Gearbox"))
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

        ttk.Label(dlg, text=t("要如何关闭 Gearbox？"), style="Title.TLabel").pack(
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
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        try:
            btn_cancel.focus_set()
        except tk.TclError:
            pass

        dlg.wait_window()

    def _do_restart(self) -> None:
        """重启 Gearbox（整体应用）：先拉起全新进程，再退出当前实例。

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
        run_log.info("app", t("正在重启 Gearbox（拉起新进程后退出当前实例）"))
        self._real_quit()

    def destroy(self) -> None:
        """销毁主窗口：个别子控件状态异常也必须把窗口关掉、让 mainloop 退出。

        事故背景：子控件的 Tcl 命令被提前删除后，``Misc.destroy`` 会抛
        ``TclError: can't delete Tcl command``；异常沿父链冒泡，根窗口销毁到一半
        就中断 —— 主窗口残留、mainloop 不退出、单实例互斥体一直被占着。于是
        「重启」拉起的新实例等满 5s 拿不到锁自行退出（表现为重启没反应），
        旧实例也再也关不掉（每次点关闭都挂在同一个地方）。

        这里的做法：
        1. 先撤掉挂起的 ``after`` 定时器（防止子控件销毁后定时器仍触发，
           刷出 ``invalid command name`` 噪音）；
        2. **逐个子控件防御式销毁**：坏掉的摘出 ``children`` 并清空命令表，
           不让一个控件把整体退出带崩；
        3. 再销毁根窗口（失败也只记日志，不影响后面的 ``quit``）；
        4. 最后 ``quit()`` 兜底结束 mainloop —— 即使窗口没销毁成功，进程也能退。

        撤定时器必须用裸 ``tk.call("after", "cancel", id)`` 而不是
        ``self.after_cancel``：后者会把属于子控件的 Tcl 命令从解释器删掉却不清
        子控件的 ``_tclCommands``，随后销毁子控件时重复删除，反抛
        ``TclError: can't delete Tcl command``（见 ``tests/test_main_window_smoke.py``）。
        """
        self._close_dialog_open = False
        try:
            for aid in self.tk.call("after", "info"):
                try:
                    self.tk.call("after", "cancel", aid)
                except tk.TclError:
                    pass
        except tk.TclError:
            pass
        for child in list(self.children.values()):
            self._destroy_child_quietly(child)
        try:
            super().destroy()
        except tk.TclError as e:
            run_log.warn("ui", t("销毁主窗口失败，改为直接销毁窗口：{err}", err=e))
            try:
                self.tk.call("destroy", self._w)
            except tk.TclError:
                pass
        try:
            self.quit()  # 兜底：保证 mainloop() 一定返回，进程才能退出
        except tk.TclError:
            pass

    def _destroy_child_quietly(self, child) -> None:
        """销毁单个子控件；命令表已损坏时强制脱钩，避免拖住整体退出。"""
        try:
            child.destroy()
            return
        except tk.TclError as e:
            run_log.warn(
                "ui", t("子控件销毁失败，已强制清理：{name}：{err}",
                        name=type(child).__name__, err=e))
        # 走到这里说明该控件的 Tcl 命令已被提前删除：清空命令表（否则下一次
        # destroy 还会在同一个地方抛同样的错），并从父级 children 里摘掉。
        try:
            child._tclCommands = None
        except Exception:  # noqa: BLE001
            pass
        self.children.pop(getattr(child, "_name", ""), None)
        try:
            if child.winfo_exists():
                child.tk.call("destroy", child._w)
        except tk.TclError:
            pass

    def _real_quit(self) -> None:
        """真正退出应用：移除托盘 → 销毁主窗口 → 保证 mainloop 一定退出。"""
        run_log.info("app", t("用户退出 Gearbox"))
        if self._tray:
            try:
                self._tray.remove()
            except Exception as e:  # noqa: BLE001 - 托盘失败不能挡住退出
                run_log.warn("app", t("移除托盘图标失败：{err}", err=e))
            self._tray = None
        try:
            self.destroy()
        except Exception as e:  # noqa: BLE001
            run_log.error("app", t("销毁主窗口异常（仍强制退出）：{name}：{err}",
                                   name=type(e).__name__, err=e))
        finally:
            try:
                self.quit()
            except tk.TclError:
                pass
