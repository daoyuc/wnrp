# -*- coding: utf-8 -*-
"""语言包管理命令：列出 / 安装 / 更新 / 卸载可下载语言包。"""
from __future__ import annotations

from core import langpacks
from core.i18n import t
from . import common as c
from .common import COMMON, Result, _leaf


def _fail(r: Result, exc: langpacks.LangpackError) -> Result:
    extra = {"available": exc.available} if exc.available else {}
    return r.fail(str(exc), **extra)


def cmd_langpack_list(a, r: Result) -> Result:
    remote = bool(getattr(a, "remote", False))
    try:
        data = langpacks.status(remote=remote)
    except langpacks.LangpackError as e:
        return _fail(r, e)
    r.data = data
    r.say(t("内置语言：") + "、".join(
        f"{x['name']}（{x['code']}）" for x in data["builtin"]))
    if data["installed"]:
        r.say(t("已安装语言包："))
        for m in data["installed"]:
            r.say(f"  {m['code']:8s} {m['name']} · {m['version']}"
                  f" · {t('{n} 条词条', n=m['messages'])}")
    else:
        r.say(t("尚未安装任何语言包"))
    if "available" in data:
        r.say(t("可下载语言包："))
        for p in data["available"]:
            if p["installed"]:
                state = (t("可更新 {old} → {new}", old=p["installed_version"],
                           new=p["version"]) if p["update_available"]
                         else t("已安装 {version}", version=p["version"]))
            else:
                state = t("可下载 {version}", version=p["version"])
            r.say(f"  {p['code']:8s} {p['name']} · {state}")
    return r


def cmd_langpack_install(a, r: Result) -> Result:
    try:
        info = langpacks.install_pack(a.code, dry_run=bool(a.dry_run))
    except langpacks.LangpackError as e:
        return _fail(r, e)
    r.data = info
    if info.get("dry_run"):
        r.say(t("[dry-run] 将安装语言包：{name}（{code} {version}）",
                name=info["name"], code=info["code"], version=info["version"]))
        return r
    r.say(t("已安装语言包：{name}（{code} {version}）",
            name=info["name"], code=info["code"], version=info["version"]))
    r.note(t("可在设置页或「语言」菜单中选择该语言；切换后需重启 Gearbox 生效"))
    return r


def cmd_langpack_update(a, r: Result) -> Result:
    try:
        results = langpacks.update_packs(
            getattr(a, "code", None), dry_run=bool(a.dry_run))
    except langpacks.LangpackError as e:
        return _fail(r, e)
    r.data = {"dry_run": bool(a.dry_run), "results": results}
    if not results:
        r.say(t("没有已安装的语言包"))
        return r
    for item in results:
        status = item.get("status")
        if status == "up_to_date":
            r.say(t("已是最新：{name}（{code} {version}）",
                    name=item["name"], code=item["code"],
                    version=item.get("version", "")))
        elif status == "will_update":
            r.say(t("[dry-run] 将更新：{name}（{code} {old} → {new}）",
                    name=item["name"], code=item["code"],
                    old=item.get("installed_version", ""),
                    new=item.get("version", "")))
        elif status == "updated":
            r.say(t("已更新：{name}（{code} {old} → {new}）",
                    name=item["name"], code=item["code"],
                    old=item.get("previous_version", ""),
                    new=item.get("version", "")))
        elif status == "missing":
            r.say(t("目录中已无此语言包：{name}（{code}）",
                    name=item["name"], code=item["code"]))
    return r


def cmd_langpack_remove(a, r: Result) -> Result:
    dry_run = bool(a.dry_run)
    if not dry_run and not a.yes:
        return r.fail(t("卸载语言包需要 --yes 确认"))
    try:
        info = langpacks.remove_pack(a.code, dry_run=dry_run)
    except langpacks.LangpackError as e:
        return _fail(r, e)
    cfg = c.new_config()
    was_active = cfg.get_setting("lang") == a.code
    info["was_active"] = was_active
    if not dry_run and was_active:
        cfg.set_lang(None)
        info["language_reset"] = True
    r.data = info
    if dry_run:
        r.say(t("[dry-run] 将卸载语言包：{code}", code=a.code))
        return r
    r.say(t("已卸载语言包：{code}", code=a.code))
    if was_active:
        r.note(t("该语言包正在使用，已恢复为跟随系统；重启 Gearbox 后生效"))
    return r


def register(sub) -> None:
    g = sub.add_parser("langpack", help="语言包管理（下载 / 更新 / 卸载）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")

    p = _leaf(gs, "list", cmd_langpack_list, "langpack.list",
              "列出内置语言、已安装语言包（加 --remote 联网查看可下载目录）")
    p.add_argument("--remote", action="store_true",
                   help="联网读取语言包目录，显示可下载 / 可更新项")

    p = _leaf(gs, "install", cmd_langpack_install, "langpack.install",
              "下载并安装语言包（SHA-256 校验后写入数据目录）")
    p.add_argument("code", help="语言代码，如 es / pt_BR / de / fr")
    p.add_argument("--dry-run", action="store_true", help="只报告将安装哪一版，不下载")

    p = _leaf(gs, "update", cmd_langpack_update, "langpack.update",
              "更新已安装语言包（省略 code 更新全部）")
    p.add_argument("code", nargs="?", default=None, help="只更新某个已安装语言包")
    p.add_argument("--dry-run", action="store_true", help="只报告将更新哪些语言包")

    p = _leaf(gs, "remove", cmd_langpack_remove, "langpack.remove",
              "卸载已安装语言包（需 --yes；内置语言不可卸载）")
    p.add_argument("code", help="语言代码")
    p.add_argument("--dry-run", action="store_true", help="只报告将卸载哪个语言包")
    p.add_argument("--yes", action="store_true", help="确认卸载")
