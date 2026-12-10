# -*- coding: utf-8 -*-
"""窗口尺寸与定位工具。

统一按「屏幕可用工作区」收敛窗口初始尺寸并居中，最高准则是：
**窗口底部的操作按钮（右下角）必须始终可见**——不被 Dock / 任务栏 / 屏幕边缘遮挡。

用法（窗口内容构建完成后调用一次）::

    from .window_utils import fit_window
    fit_window(self, master, width=780, height=540, min_width=660, min_height=440)

配套约定：底部操作按钮栏请用 ``pack(side="bottom", fill="x")``，并且**先于**
内容区 pack。Tk 按 pack 顺序分配空腔，若按钮栏最后 pack，窗口被压小时
按钮会被挤出可视区域（即「右下角按钮被遮挡」）。
"""
import ctypes
import queue
import sys
import tkinter as tk

from core import run_log
from core.i18n import t

# 非 Windows 平台的保守预留（像素）：顶部面板/菜单栏、底部任务栏/Dock
_TOP_RESERVE = 28
_BOTTOM_RESERVE_MAC = 96    # macOS 菜单栏 25~37 + Dock 约 60~80，取保守值
_BOTTOM_RESERVE_LINUX = 64
_MIN_W = 320
_MIN_H = 240


def work_area(win: tk.Misc) -> tuple[int, int, int, int]:
    """返回屏幕可用工作区 ``(x, y, width, height)``。

    Windows 用 SPI_GETWORKAREA 取真实工作区（已排除任务栏）；
    macOS / Linux 在屏幕尺寸基础上保守预留顶部菜单栏与底部 Dock / 面板。
    """
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    if sys.platform.startswith("win"):
        rect = _win_work_area()
        if rect:
            return rect
        return 0, 0, sw, sh
    if sys.platform == "darwin":
        bottom = _BOTTOM_RESERVE_MAC
    else:
        bottom = _BOTTOM_RESERVE_LINUX
    # 小屏兜底：底部预留不超过屏幕高度的 1/3，避免可用区被压得没有意义
    bottom = min(bottom, max(0, sh // 3))
    return 0, _TOP_RESERVE, sw, max(_MIN_H, sh - _TOP_RESERVE - bottom)


def _win_work_area():
    """Windows：SPI_GETWORKAREA（已排除任务栏）；失败返回 None。"""
    try:
        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        r = _RECT()
        ok = ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)
        if ok and r.right > r.left and r.bottom > r.top:
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:  # noqa: BLE001
        pass
    return None


def rearm_poll(win, fn, interval_ms: int = 80) -> bool:
    """续排主线程轮询回调；窗口已销毁时安静放弃。

    弹窗 / 面板在 worker 仍在跑时被关掉后，``after`` 与 ``winfo_exists()`` 都会抛
    ``TclError``（Tcl 侧对象已随窗口销毁）。这类竞态若直接冒出 Tk 回调，会刷出
    无主语义的 TclError 噪音并中断轮询链，故统一走这里：返回是否成功续排。
    """
    try:
        if not win.winfo_exists():
            return False
        win.after(interval_ms, fn)
        return True
    except tk.TclError:
        return False


class QueueDrainer:
    """主线程安全消费 worker 队列的单一权威循环（遵守 ARCHITECTURE §3 drain 契约）。

    封装全部易错细节，消除各面板/对话框各自手写 ``_start_drain`` / ``_drain``：

    1. **幂等启动**：``active`` 守卫防止挂起两个循环抢同一队列、互相吞消息；
    2. **单条异常隔离**：处理某条消息抛错只记录日志（或走 ``on_error``），绝不打断续排；
    3. **隐藏页降频**：可见时按 ``active_ms``、不可见时按 ``idle_ms`` 轮询；
    4. **销毁自动撤回**：监听目标控件的 ``<Destroy>`` 立即 ``after_cancel`` 并置停，
       避免销毁竞态及关闭窗口后的 ``invalid command name`` 噪音。
    """

    def __init__(self, widget: tk.Misc, q: queue.Queue, on_item, *,
                 active_ms: int = 80, idle_ms: int = 400,
                 on_error=None, batch: bool = False, use_mapped: bool = True):
        self._widget = widget
        self._queue = q
        self._on_item = on_item
        self._active_ms = active_ms
        self._idle_ms = idle_ms
        self._on_error = on_error
        self._batch = batch
        self._use_mapped = use_mapped
        self.active = False
        self._after_id = None
        self._bound_destroy = False

    def start(self) -> None:
        """幂等启动常驻 drain 循环。"""
        if self.active:
            return
        if not self._bound_destroy:
            try:
                self._widget.bind("<Destroy>", self._on_destroy, add="+")
                self._bound_destroy = True
            except tk.TclError:
                return
        self.active = True
        try:
            self._after_id = self._widget.after(self._active_ms, self.step)
        except tk.TclError:
            self.active = False
            self._after_id = None

    def stop(self) -> None:
        """停止循环并取消未触发的 after 定时器。"""
        self.active = False
        aid, self._after_id = self._after_id, None
        if aid is not None:
            try:
                self._widget.after_cancel(aid)
            except tk.TclError:
                pass

    def _on_destroy(self, event) -> None:
        # <Destroy> 会冒泡到父控件：只有目标控件自身销毁时才停摆
        if getattr(event, "widget", None) is self._widget:
            self.stop()

    def _report_error(self, err: Exception) -> None:
        if self._on_error is not None:
            try:
                self._on_error(err)
                return
            except Exception:  # noqa: BLE001
                pass
        run_log.error("ui", t("内部错误：{err}", err=err))

    def step(self) -> None:
        """排空当前队列并续排下一轮（可由单测同步调用）。"""
        prev_id, self._after_id = self._after_id, None
        if prev_id is not None:
            try:
                self._widget.after_cancel(prev_id)
            except tk.TclError:
                pass
        try:
            if not self._widget.winfo_exists():
                self.active = False
                return
            if self._batch:
                items = []
                while True:
                    try:
                        items.append(self._queue.get_nowait())
                    except queue.Empty:
                        break
                if items:
                    try:
                        self._on_item(items)
                    except Exception as e:  # noqa: BLE001
                        self._report_error(e)
            else:
                while True:
                    try:
                        item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        self._on_item(item)
                    except Exception as e:  # noqa: BLE001 - 单条消息失败只丢这一条
                        self._report_error(e)
            delay = self._active_ms
            if self._use_mapped and not self._widget.winfo_ismapped():
                delay = self._idle_ms
            self._after_id = self._widget.after(delay, self.step)
        except tk.TclError:  # 窗口已销毁：排不了定时器，永久停摆
            self.active = False
            self._after_id = None


def fit_window(win, master=None, width=None, height=None,
               min_width=None, min_height=None, bias=3, margin=0):
    """按屏幕可用工作区收敛窗口尺寸并定位，返回最终 ``(w, h)``。

    参数：
    - ``width`` / ``height``：期望尺寸；``None`` 表示用窗口当前内容请求尺寸。
    - ``min_width`` / ``min_height``：期望最小尺寸，会被自动收敛到可用工作区内
      （否则用户无法把窗口缩小到「按钮可见」的尺寸）。
    - ``master``：定位参考窗口（在其内居中，垂直方向按 ``bias`` 略偏上）；
      ``None`` 表示相对屏幕居中。
    - ``margin``：与工作区边缘的安全留白。
    """
    win.update_idletasks()
    ax, ay, aw, ah = work_area(win)
    avail_w = max(_MIN_W, aw - 2 * margin)
    avail_h = max(_MIN_H, ah - 2 * margin)

    want_w = int(width or win.winfo_reqwidth())
    want_h = int(height or win.winfo_reqheight())
    w = min(want_w, avail_w)
    h = min(want_h, avail_h)
    if min_width:
        w = max(w, min(int(min_width), avail_w))
    if min_height:
        h = max(h, min(int(min_height), avail_h))

    # 参考窗口必须已映射（未映射时 winfo_rootx/width 不可信，会算出贴左上角的位置）
    if (master is not None and int(master.winfo_viewable()) == 1
            and int(master.winfo_width()) > 1):
        bx, by = master.winfo_rootx(), master.winfo_rooty()
        bw, bh = master.winfo_width(), master.winfo_height()
        x = bx + (bw - w) // 2
        y = by + (bh - h) // max(1, bias)
    else:
        x = ax + (aw - w) // 2
        y = ay + (ah - h) // max(1, bias)

    # 关键：把窗口整体 clamp 进工作区，保证底边不越过 Dock / 任务栏
    x = min(max(x, ax + margin), ax + margin + avail_w - w)
    y = min(max(y, ay + margin), ay + margin + avail_h - h)

    win.minsize(min(int(min_width or 0), w) or 1,
                min(int(min_height or 0), h) or 1)
    win.geometry(f"{w}x{h}+{x}+{y}")
    return w, h


def bind_context_menu(widget: tk.Misc, handler) -> None:
    """跨平台右键菜单绑定（Windows/Linux Button-3、macOS Button-2 与 Control+左键）。"""
    widget.bind("<Button-3>", handler)
    widget.bind("<Button-2>", handler)
    widget.bind("<Control-Button-1>", handler)

