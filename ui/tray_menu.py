# -*- coding: utf-8 -*-
"""系统托盘动态菜单构建器（纯数据结构，平台无关，可直接单测）。"""
from core.i18n import t


def build_tray_menu(
    nginx_mgr,
    redis_mgr,
    mysql_mgr,
    php_mgr,
    *,
    is_normal_window: bool,
    on_all_services,
    on_withdraw,
    on_action,
) -> list[dict]:
    """按当前运行状态生成系统托盘动态菜单条目（PHP 版本 + Nginx + Redis + MySQL）。"""
    items: list[dict] = [
        {"type": "item", "label": t("全部启动服务"),
         "cmd": lambda: on_all_services("start")},
        {"type": "item", "label": t("全部停止服务"),
         "cmd": lambda: on_all_services("stop")},
        {"type": "sep"},
        {"type": "item", "label": t("隐藏到托盘"),
         "enabled": is_normal_window, "cmd": on_withdraw},
        {"type": "sep"},
    ]

    # Nginx 快捷操作
    try:
        running, pids = nginx_mgr.get_status()
    except Exception:  # noqa: BLE001
        running, pids = False, []
    if running:
        state_txt = t("状态：运行中 · PID {pid}", pid=pids[0]) if pids else t("状态：运行中")
    else:
        state_txt = t("状态：已停止")
    items.append({
        "type": "submenu",
        "label": "Nginx",
        "items": [
            {"type": "item", "label": state_txt, "enabled": False},
            {"type": "sep"},
            {"type": "item", "label": t("启动"), "enabled": not running,
             "cmd": lambda: on_action("nginx", "start")},
            {"type": "item", "label": t("停止"), "enabled": running,
             "cmd": lambda: on_action("nginx", "stop")},
            {"type": "item", "label": t("重载配置"), "enabled": running,
             "cmd": lambda: on_action("nginx", "reload")},
            {"type": "item", "label": t("配置检查"),
             "cmd": lambda: on_action("nginx", "test_config")},
        ],
    })

    # Redis 快捷启停（多实例时每个实例一个子菜单；模块停用时跳过）
    if redis_mgr is None:
        redis_insts = []
    else:
        try:
            redis_mgr.get_status_all()
        except Exception:  # noqa: BLE001
            pass
        redis_insts = redis_mgr.instances
    if redis_insts:
        for inst in redis_insts:
            if inst.running and inst.pids:
                r_state = t("状态：运行中 · PID {pids} · 端口 {port}",
                            pids=", ".join(map(str, inst.pids)), port=inst.port)
            elif inst.running:
                r_state = t("状态：运行中 · 端口 {port}", port=inst.port)
            else:
                r_state = t("状态：已停止 · 端口 {port}", port=inst.port)
            items.append({
                "type": "submenu",
                "label": f"Redis [{inst.name}]",
                "items": [
                    {"type": "item", "label": r_state, "enabled": False},
                    {"type": "sep"},
                    {"type": "item", "label": t("启动"), "enabled": not inst.running,
                     "cmd": lambda i=inst: on_action("redis", "start", i)},
                    {"type": "item", "label": t("停止"), "enabled": inst.running,
                     "cmd": lambda i=inst: on_action("redis", "stop", i)},
                    {"type": "item", "label": t("重启"),
                     "cmd": lambda i=inst: on_action("redis", "restart", i)},
                ],
            })
    else:
        items.append({"type": "item", "label": t("Redis：未发现实例"), "enabled": False})

    # MySQL 快捷启停（模块停用时跳过）
    mysql_insts = mysql_mgr.instances if mysql_mgr is not None else []
    if mysql_insts:
        for mi in mysql_insts:
            if mi.running and mi.pids:
                m_state = t("状态：运行中 · PID {pids} · 端口 {port}",
                            pids=", ".join(map(str, mi.pids)), port=mi.port)
            elif mi.running:
                m_state = t("状态：运行中 · 端口 {port}", port=mi.port)
            else:
                m_state = t("状态：已停止 · 端口 {port}", port=mi.port)
            items.append({
                "type": "submenu",
                "label": f"MySQL [{mi.name}]",
                "items": [
                    {"type": "item", "label": m_state, "enabled": False},
                    {"type": "sep"},
                    {"type": "item", "label": t("启动"), "enabled": not mi.running,
                     "cmd": lambda i=mi: on_action("mysql", "start", i)},
                    {"type": "item", "label": t("停止"), "enabled": mi.running,
                     "cmd": lambda i=mi: on_action("mysql", "stop", i)},
                    {"type": "item", "label": t("重启"),
                     "cmd": lambda i=mi: on_action("mysql", "restart", i)},
                ],
            })
    else:
        items.append({"type": "item", "label": t("MySQL：未发现实例"), "enabled": False})

    # 各 PHP 版本快捷启停（只读缓存，不在主线程同步扫描）
    for v in (php_mgr.versions or []):
        if v.running and v.pid:
            v_state = t("状态：运行中 · PID {pid} · 端口 {port}", pid=v.pid, port=v.port)
        elif v.running:
            v_state = t("状态：运行中 · 端口 {port}", port=v.port)
        else:
            v_state = t("状态：已停止 · 端口 {port}", port=v.port)
        display = f"（{v.display}）" if v.display else ""
        mark = "● " if v.running else ""
        items.append({
            "type": "submenu",
            "label": f"{mark}{v.name}{display}",
            "items": [
                {"type": "item", "label": v_state, "enabled": False},
                {"type": "sep"},
                {"type": "item", "label": t("启动"), "enabled": not v.running,
                 "cmd": lambda v=v: on_action(v, "start")},
                {"type": "item", "label": t("停止"), "enabled": v.running,
                 "cmd": lambda v=v: on_action(v, "stop")},
                {"type": "item", "label": t("重启"), "enabled": v.running,
                 "cmd": lambda v=v: on_action(v, "restart")},
            ],
        })
    return items
