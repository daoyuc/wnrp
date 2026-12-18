# -*- coding: utf-8 -*-
"""整套服务编排：一键启动 / 停止（各 PHP + Redis + [MySQL] + Nginx）。

顺序：
- 启动：PHP → Redis → MySQL → Nginx（先备好后端，最后开入口）；
- 停止：Nginx → PHP → Redis → MySQL（先关入口，再停后端）。

PHP 版本的启动范围（`php_scope`，见 PHP_SCOPES）：
- newest（默认，开机自启用）：只启动版本号最新的那个，避免登录时一次拉起全部版本；
- used：站点（nginx vhost）实际引用到的版本 + 最新版；
- active：跟随 cmd / 终端中 `php` 实际生效的版本（找不到则回落最新）；
- custom：只启动 PHP 页勾选了「开机自启」的版本（见 SETTING_AUTOSTART_VERSIONS）；
- all：全部版本（旧的「全部启动」行为，GUI 一键启动/CLI 默认仍用它）。
手动一键启动与停止始终覆盖全部 PHP（停止不受 scope 限制）。

每项独立 try/except，单项失败不影响后续，最终汇总为多行文本返回。

每项的成败都会写入全局运行日志（core.run_log），供「运行日志」页签查看。
"""
from . import crash_watchdog, run_log
from .i18n import t
from .php_scope import (
    PHP_SCOPE_ACTIVE,
    PHP_SCOPE_ALL,
    PHP_SCOPE_CUSTOM,
    PHP_SCOPE_NEWEST,
    PHP_SCOPE_USED,
    PHP_SCOPES,
    SETTING_AUTOSTART_VERSIONS,
    autostart_versions,
    scan_php_versions,
    scope_label,
    select_php_targets,
    set_autostart_versions,
)


def format_php_boot_preview(group, php_scope: str | None = None) -> str:
    """开机/启动时将拉起的 PHP 名单（设置页与 PHP 页共用一句）。

    custom 且未勾选（或勾选版本均不可用）时会回落「仅最新」——文案直接写出
    回落后的结果，避免用户以为「勾了却没启」或「空名单什么都不启」。
    """
    if group is None:
        return t("开机将启动：（当前无可用 PHP 版本）")
    scope = php_scope
    if not scope:
        cfg = getattr(getattr(group, "php_mgr", None), "config", None)
        raw = cfg.get_setting("autostart_php_scope", PHP_SCOPE_NEWEST) if cfg else PHP_SCOPE_NEWEST
        scope = raw if raw in PHP_SCOPES else PHP_SCOPE_NEWEST
    elif scope not in PHP_SCOPES:
        scope = PHP_SCOPE_NEWEST
    try:
        targets, _ = group.php_targets(php_scope=scope)
    except Exception:  # noqa: BLE001 —— 预览失败不拖垮设置页
        return t("开机将启动：（当前无可用 PHP 版本）")
    names = [getattr(v, "name", "") for v in targets if getattr(v, "name", "")]
    if not names:
        return t("开机将启动：（当前无可用 PHP 版本）")
    joined = "、".join(names)
    if scope == PHP_SCOPE_CUSTOM:
        cfg = getattr(getattr(group, "php_mgr", None), "config", None)
        checked = autostart_versions(cfg)
        if not checked:
            return t("开机将启动：{names}（未勾选，已回落仅最新）", names=joined)
        available = {getattr(v, "name", "") for v in (group.php_mgr.versions or [])}
        if not (set(checked) & available):
            return t("开机将启动：{names}（勾选版本不可用，已回落仅最新）", names=joined)
    return t("开机将启动：{names}", names=joined)


def boot_trigger_enabled(cfg) -> bool:
    """是否至少有一个「会真正触发启动」的开关处于开启状态。

    两个触发源互相独立，任一开启即可：
    - ``start_services_on_launch``：Gearbox 界面启动时自动启动全部服务；
    - 开机自启服务（Windows 启动目录里的 VBS，调用 ``--start-all``）。
    两者都关时，PHP 页勾选的「开机自启」名单不会在任何时机被执行。
    """
    if cfg is not None and cfg.get_setting("start_services_on_launch", False):
        return True
    try:
        from . import autostart

        return bool(autostart.services_enabled())
    except Exception:  # noqa: BLE001 —— 探测失败按「未开启」保守提示
        return False


def boot_preview_text(group, php_scope: str | None = None) -> str:
    """设置页 / PHP 页共用的「开机将启动」文案（在名单后补充触发状态）。

    名单正常但两个触发开关都关时，追加一句说明，避免用户看到「开机将启动：…」
    却什么都不会发生（这正是「勾选了开机自启却没自启」的常见原因）。
    占位文案（无版本 / 未扫描）不追加，避免与「尚未扫描」的状态混淆。
    """
    text = format_php_boot_preview(group, php_scope)
    placeholders = {t("开机将启动：（当前无可用 PHP 版本）"),
                    t("开机将启动：（扫描版本后显示）")}
    if text in placeholders:
        return text
    cfg = getattr(getattr(group, "php_mgr", None), "config", None)
    if boot_trigger_enabled(cfg):
        return text
    return text + t("（未生效：请在设置中开启「开机自动启动全部服务」或「启动 Gearbox 时自动启动全部服务」）")


def sync_crash_watch(names, watched: bool) -> None:
    """同步崩溃自愈守护进程（core.crash_watchdog）的看护名单。

    停止后**必须**解除看护：守护进程按「端口/进程失联」探测并自动拉起，若不同步
    名单，一键「全部停止」后 PHP 会被守护进程立刻拉回（真实故障：总览点
    「全部停止」→ 十几秒后各版本重新上线）。启动则反向登记，让崩溃自愈继续覆盖
    这些版本。

    失败只记一条警告：看护名单同步不了不能影响启停主流程。
    """
    picked = [str(n) for n in (names or []) if str(n)]
    if not picked:
        return
    try:
        if watched:
            for name in picked:
                crash_watchdog.watch_version(name)
        else:
            crash_watchdog.unwatch_many(picked)
    except Exception as e:  # noqa: BLE001
        run_log.warn("services", t("同步崩溃自愈看护失败：{err}", err=e))


class ServiceGroup:
    """把各 manager 组合成「一键启停」。"""

    def __init__(self, php_mgr, nginx_mgr, redis_mgr, mysql_mgr=None):
        self.php_mgr = php_mgr
        self.nginx_mgr = nginx_mgr
        self.redis_mgr = redis_mgr
        self.mysql_mgr = mysql_mgr

    # ------------------------------------------------------------------ #
    def _scan_php(self) -> list:
        """确保 PHP 版本已扫描并刷新运行状态（失败时保持现状），返回版本列表。"""
        return scan_php_versions(self.php_mgr)

    def _refresh(self) -> None:
        """刷新各服务状态（避免重复启停已运行的服务）。"""
        self._scan_php()
        try:
            if self.redis_mgr is not None:
                self.redis_mgr.get_status_all()
        except Exception:  # noqa: BLE001
            pass
        if self.mysql_mgr is not None:
            for inst in self.mysql_mgr.instances:
                try:
                    self.mysql_mgr.get_status(inst)
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------------ #
    # PHP 启动范围（委托 core.php_scope 单一实现）
    # ------------------------------------------------------------------ #
    def php_targets(self, php_scope: str = PHP_SCOPE_ALL,
                    php_names: list[str] | None = None) -> tuple[list, list]:
        """按策略挑出本次要启动的 PHP 版本，返回 (要启动, 被跳过)。"""
        return select_php_targets(self.php_mgr, php_scope, php_names)

    @staticmethod
    def _verb(action: str, ok_: bool) -> str:
        """日志措辞：启动/停止 + 成功/失败（action 为空时退化为操作成功/失败）。"""
        table = {
            ("start", True): t("启动成功"), ("start", False): t("启动失败"),
            ("stop", True): t("停止成功"), ("stop", False): t("停止失败"),
        }
        return table.get((action, ok_), t("操作成功") if ok_ else t("操作失败"))

    def _call(self, tag: str, fn, *args, action: str = "", on_ok=None) -> str:
        """调用单项服务操作：异常不外抛先转文本，结果写入全局运行日志。

        「自动启动 / 一键启停」时逐项记录 PHP / Redis / MySQL / Nginx
        各自成功还是失败，便于事后在「运行日志」页签定位是哪一项没起来。

        ``on_ok``：仅在该项**成功**后执行（如同步崩溃自愈看护）；回调自身抛错
        只记一条警告，不影响该项结果与后续项。
        """
        try:
            msg = fn(*args)
        except Exception as e:  # noqa: BLE001
            msg = f"{type(e).__name__}：{e}"
            run_log.error("services", f"{tag} {self._verb(action, False)}：{msg}")
        else:
            run_log.ok("services", f"{tag} {self._verb(action, True)}：{msg}")
            if on_ok is not None:
                try:
                    on_ok()
                except Exception as e:  # noqa: BLE001
                    run_log.warn("services", t("同步崩溃自愈看护失败：{err}", err=e))
        return f"{tag}：{msg}"

    # ------------------------------------------------------------------ #
    def start_all(self, php_scope: str = PHP_SCOPE_ALL,
                  php_names: list[str] | None = None) -> str:
        """启动整套服务；php_scope 决定启动哪些 PHP 版本（默认全部，兼容旧行为）。"""
        self._refresh()
        lines: list[str] = []

        targets, skipped = self.php_targets(php_scope, php_names)
        if targets:
            run_log.info("services", t("PHP 启动策略：{scope}（{names}）",
                                       scope=scope_label(php_scope),
                                       names="、".join(v.name for v in targets)))
        started: list[str] = []
        for v in targets:
            if getattr(v, "running", False):
                continue
            lines.append(self._call(f"PHP {v.name}", self.php_mgr.start, v, action="start",
                                    on_ok=lambda v=v: started.append(v.name)))
        sync_crash_watch(started, True)
        if skipped:
            # 明确写出「没启动哪些」，避免误判为启动失败
            lines.append(t("跳过 PHP 版本：{names}（策略：{scope}）",
                           names="、".join(v.name for v in skipped),
                           scope=scope_label(php_scope)))
        for inst in (self.redis_mgr.instances if self.redis_mgr else []):
            if getattr(inst, "running", False):
                continue
            lines.append(self._call(f"Redis {inst.name}", self.redis_mgr.start, inst,
                                    action="start"))
        if self.mysql_mgr is not None:
            for m in self.mysql_mgr.instances or []:
                if getattr(m, "running", False):
                    continue
                lines.append(self._call(f"MySQL {m.name}", self.mysql_mgr.start, m,
                                        action="start"))
        try:
            running, _ = self.nginx_mgr.get_status()
        except Exception:  # noqa: BLE001
            running = False
        if not running:
            lines.append(self._call("Nginx", self.nginx_mgr.start, action="start"))

        summary = "\n".join(lines) or t("所有服务均已在运行，无需启动")
        if not lines:
            run_log.info("services", summary)
        return summary

    def stop_all(self) -> str:
        """停止整套服务（始终覆盖全部 PHP，不受启动范围限制）。"""
        self._refresh()
        lines: list[str] = []

        try:
            running, _ = self.nginx_mgr.get_status()
        except Exception:  # noqa: BLE001
            running = False
        if running:
            lines.append(self._call("Nginx", self.nginx_mgr.stop, action="stop"))

        # 「全部停止」= 明确不要任何 PHP 运行：停止成功的与原本就没运行的，
        # 一律移出崩溃看护名单，否则守护进程会把它们逐个拉回（失联探测）。
        stopped: list[str] = []
        for v in self.php_mgr.versions or []:
            if not getattr(v, "running", False):
                stopped.append(v.name)
                continue
            lines.append(self._call(f"PHP {v.name}", self.php_mgr.stop, v, action="stop",
                                    on_ok=lambda v=v: stopped.append(v.name)))
        sync_crash_watch(stopped, False)
        for inst in (self.redis_mgr.instances if self.redis_mgr else []):
            if not getattr(inst, "running", False):
                continue
            lines.append(self._call(f"Redis {inst.name}", self.redis_mgr.stop, inst,
                                    action="stop"))
        if self.mysql_mgr is not None:
            for m in self.mysql_mgr.instances or []:
                if not getattr(m, "running", False):
                    continue
                lines.append(self._call(f"MySQL {m.name}", self.mysql_mgr.stop, m,
                                        action="stop"))

        summary = "\n".join(lines) or t("没有正在运行的服务")
        if not lines:
            run_log.info("services", summary)
        return summary
