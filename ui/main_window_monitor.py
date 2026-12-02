# -*- coding: utf-8 -*-
"""主窗口周期任务：状态 tick、内存、崩溃自愈与告警。"""
import queue
import threading
import tkinter as tk
from core import crash_watchdog, run_log, system_memory
from core.i18n import t
from .dialogs import CrashDialog

CRASH_POLL_TICKS = 8  # 崩溃检测频率 ≈ 8 × 8s = 64s 一次（仅告警展示用）


class MonitorMixin:
    """主窗口周期任务：状态 tick、内存、崩溃自愈与告警。由 MainWindow 组合使用（见 main_window.py）。"""

    def _tick(self) -> None:
        # 自动轻量刷新状态（面板内部自行排队异步执行）
        self._refresh_panels()
        self._refresh_memory()
        # cmd php 版本号变化极少，降频刷新（每 4 轮 tick ≈ 32s 一次）
        self._tick_count = getattr(self, "_tick_count", 0) + 1
        if self._tick_count % 4 == 0:
            self._refresh_cli()
            # 导航状态圆点与 cmd php 同频（≈32s）：PHP/Nginx/Redis/MySQL 各探一次
            self._refresh_nav_states()
            # 跟随系统外观时，探测系统是否切了浅色/深色
            self._check_system_theme()
            # MySQL 状态查询涉及服务枚举，同样降频（且只在页签可见时）
            if self.mysql_panel is not None and self._panel_visible(self.mysql_panel):
                try:
                    self.mysql_panel.auto_refresh()
                except Exception as e:  # noqa: BLE001
                    # 不再静默 pass：MySQL 状态会永远停在旧值而用户毫无提示
                    run_log.error("mysql", t("界面回调异常：{name}：{msg}",
                                             name=type(e).__name__, msg=e))
        # 崩溃检测（低频轮询事件日志，仅用于告警展示）+ 自愈守护保活
        self._crash_tick += 1
        if self._crash_tick >= CRASH_POLL_TICKS:
            self._crash_tick = 0
            self._poll_crash()
            self._ensure_recover_daemon()
        self.after(8000, self._tick)

    def _refresh_memory(self) -> None:
        """整机内存槽位：采集下沉 worker，结果只经 _post 回主线程（不新建轮询）。"""
        if getattr(self, "_mem_busy", False):
            return
        self._mem_busy = True

        def worker():
            try:
                snap = system_memory.snapshot()
            except Exception as e:  # noqa: BLE001 - 取数失败只显示占位
                run_log.warn("ui", t("系统内存采集失败：{err}", err=e))
                snap = system_memory.MemorySnapshot()
            self._post(lambda: self._set_memory(snap))

        threading.Thread(target=worker, daemon=True).start()

    def _set_memory(self, snap) -> None:
        """主线程：drain 回调里更新状态栏文案（窗口已销毁时安静返回）。"""
        self._mem_busy = False
        if not snap.ok:
            text = t("内存 —")
        else:
            text = t("内存 {pct}% · {used}/{total}",
                     pct=int(round(snap.percent)),
                     used=system_memory.format_gb(snap.used_bytes),
                     total=system_memory.format_gb(snap.total_bytes))
        try:
            self._mem_var.set(text)
        except tk.TclError:
            pass

    def _ensure_recover_daemon(self) -> None:
        """若开启了崩溃自愈，确保独立守护进程存活（后台探测/拉起，不阻塞 UI）。"""

        def worker():
            try:
                if not self.config.get_setting("auto_recover_crash", False):
                    return
                if crash_watchdog.is_running():
                    return
                ok, msg = crash_watchdog.spawn()
                if not ok:
                    self._crash_queue.put(("wd", t("自愈守护进程异常：{msg}", msg=msg)))
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------ #
    # 崩溃告警
    def _check_crash_startup(self) -> None:
        """启动回溯：查询最近 24h 崩溃，仅状态栏 + 托盘气泡提示。"""

        def worker():
            try:
                events = self.health.poll_new_crashes(24)
            except Exception:  # noqa: BLE001
                events = []
            self._crash_queue.put(("startup", events))

        threading.Thread(target=worker, daemon=True).start()
        self._poll_crash_queue()

    def _poll_crash(self) -> None:
        """定时轮询新增崩溃事件。"""

        def worker():
            try:
                events = self.health.poll_new_crashes(24)
            except Exception:  # noqa: BLE001
                events = []
            self._crash_queue.put(("tick", events))

        threading.Thread(target=worker, daemon=True).start()
        self._poll_crash_queue()

    def _poll_crash_queue(self) -> None:
        if not self.winfo_exists():  # 窗口已销毁：停止轮询
            return
        # 一次排空再重排：守护反馈（wd）与崩溃事件会同时排队。此前 wd 分支
        # 直接 return、且处理完事件后不再排 after，导致已排队的崩溃事件被压到
        # 下一轮 _poll_crash()（≈64s）才显示，告警严重延迟甚至被丢。
        while True:
            try:
                kind, events = self._crash_queue.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == "wd":
                    # 守护进程操作反馈（自愈开关/保活线程回传）
                    self.set_log(events)
                    continue
                if events:
                    self._on_crash(events, startup=(kind == "startup"))
            except Exception as e:  # noqa: BLE001 - 单条失败不压住后续事件
                run_log.error("ui", t("界面回调异常：{name}：{msg}",
                                      name=type(e).__name__, msg=e))
        self.after(120, self._poll_crash_queue)

    def _on_crash(self, events: list[dict], startup: bool) -> None:
        """收到崩溃事件：状态栏告警 + 托盘气泡；运行中新崩溃额外弹详情。"""
        self._crash_alert_active = True
        n = len(events)
        summary = self._crash_summary(events)
        self._alert_label.configure(text=t("⚠ php-cgi 崩溃 {n} 次，点击查看", n=n))
        self.set_log(t("检测到 php-cgi 崩溃（{n} 次），详见状态栏告警", n=n))
        run_log.error("crash", t("检测到 php-cgi 崩溃（{n} 次）：\n{detail}",
                                 n=n, detail=summary))
        if self._tray is not None:
            try:
                self._tray.show_balloon(t("php-cgi 崩溃告警"), summary)
            except Exception:  # noqa: BLE001
                pass
        if not startup:
            self._show_crash_detail(events)
            # 崩溃自愈由独立守护进程执行（core/crash_watchdog，与 GUI 解耦）；
            # 此处仅确保守护进程存活。故障若未产生崩溃事件（如进程被清理），
            # 守护进程的失联探测仍会兜底恢复。
            if self.config.get_setting("auto_recover_crash", False):
                self._ensure_recover_daemon()

    def _crash_summary(self, events: list[dict]) -> str:
        lines = []
        for e in events[:3]:
            ver = f"[{e['version']}] " if e.get("version") else ""
            lines.append(t("{time} {ver}{app} 异常码 {code}",
                           time=e["time"], ver=ver, app=e["app"], code=e["exception"]))
        if len(events) > 3:
            lines.append(t("…共 {count} 次", count=len(events)))
        return "\n".join(lines) or t("未知")

    def _show_crash_detail(self, events: list[dict] | None = None) -> None:
        CrashDialog(self, events or self.health.recent_crashes, on_clear=self._clear_crash_history)

    def _clear_crash_history(self) -> None:
        """清空崩溃告警：重置检测游标 + 关闭状态栏红色告警。"""
        self.health.reset()
        self._crash_alert_active = False
        self._alert_label.configure(text="")
        self.set_log(t("已清空崩溃告警记录"))

    def _toggle_recover(self, enabled: bool) -> None:
        """自愈开关：开启 → 拉起独立守护进程；关闭 → 守护进程下轮自行退出。

        自愈由 core.crash_watchdog 常驻执行（与 GUI 生命周期解耦），
        关闭时无需杀进程，守护进程读到配置即退出。
        """
        self.config.set_setting("auto_recover_crash", enabled)
        if enabled:
            self.set_log(t("崩溃自愈已开启，正在启动守护进程…"))

            def spawn():
                ok, msg = crash_watchdog.spawn()
                if ok:
                    run_log.ok("recover", msg)
                else:
                    run_log.error("recover", t("自愈守护异常：{msg}", msg=msg))
                self._crash_queue.put(("wd", msg if ok else t("自愈守护异常：{msg}", msg=msg)))

            threading.Thread(target=spawn, daemon=True).start()
        else:
            self.set_log(t("崩溃自愈已关闭（守护进程将自动退出）"))
