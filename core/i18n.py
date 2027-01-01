# -*- coding: utf-8 -*-
"""国际化（i18n）核心：语言探测 / 词条加载 / 翻译函数 t()。

约定
----
- 源码里的字符串字面量即 msgid（当前为简体中文原文，见各调用处 `t("…")`），
  zh_CN 不需要词条表（直接命中原文）；
  其余语言在 i18n/<lang>/*.json 提供 msgid -> msgstr 映射。
- 词条值支持 {kwarg} 占位：调用 `t("端口 {port} 已被占用", port=9000)`。
- 语言持久化在 config.json settings.lang；为空/None 时按系统 locale 探测：
  zh/zh_CN -> zh_CN，zh_TW/zh_HK/zh_MO -> zh_TW，ja -> ja，ko -> ko，
  es -> es，pt -> pt_BR，de -> de，fr -> fr，其余 -> en。
  其中 es / pt_BR / de / fr 需安装对应语言包（见 core/langpacks.py），
  未安装时回落到 en；内置语言始终可用。
- 运行中切换语言后需重启生效（切换只写入配置，不热更新）。
"""
import glob
import json
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
# i18n 资源根：<repo>/i18n（core/i18n.py 的上级即仓库根）
RESOURCE_DIR = os.path.join(os.path.dirname(_THIS_DIR), "i18n")

IS_WIN = sys.platform.startswith("win")

# 内置语言：code -> 以该语言自述的名称（随安装包分发，离线可用）
BUILTIN_LANGS: dict[str, str] = {
    "en": "English",
    "zh_CN": "简体中文",
    "zh_TW": "繁體中文",
    "ja": "日本語",
    "ko": "한국어",
}
# 兼容旧引用（内置语言）；完整可用列表（含已安装语言包）用 available_languages()
LANGS = BUILTIN_LANGS
# 内置语言的词条资源目录（zh_CN 直接回落原文，无需资源文件）
RESOURCE_LANGS = tuple(k for k in BUILTIN_LANGS if k != "zh_CN")


def available_languages() -> dict[str, str]:
    """当前可用语言：内置语言在前，其次是已安装的有效语言包（code -> 自述名）。"""
    result = dict(BUILTIN_LANGS)
    try:
        from . import langpack_store
        for meta in langpack_store.installed_meta():
            code = meta.get("code")
            name = meta.get("name")
            if isinstance(code, str) and isinstance(name, str) and code not in result:
                result[code] = name
    except Exception:  # noqa: BLE001 —— 语言包目录损坏不应拖垮界面语言列表
        pass
    return result


def is_builtin_language(code: str) -> bool:
    return code in BUILTIN_LANGS


def invalidate_language(code: str | None = None) -> None:
    """清除已加载词条缓存（安装/卸载语言包后调用；None 清空全部）。

    正在使用的语言表保留到重启，避免卸载当前语言包后进程内界面突然回退中文原文。
    """
    if code is None:
        _tables.clear()
    elif code != _current:
        _tables.pop(code, None)

# 运行时语言（由 set_language 覆盖；导入期先用系统探测）
_current: str = "zh_CN"
_tables: dict[str, dict[str, str]] = {}
# 调试：记录“非 zh 语言下未命中词条”的 msgid，供 coverage 检测
_missing: set[str] = set()


def detect_language() -> str:
    """按系统 locale 返回受支持的语言 code；未知一律回落到 en。"""
    raw = ""
    if IS_WIN:
        try:
            import ctypes

            # GetUserDefaultUILanguage 返回 LCID，映射常见语言
            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            table = {
                0x0404: "zh_TW", 0x0409: "en", 0x0411: "ja",
                0x0412: "ko", 0x0804: "zh_CN", 0x0C04: "zh_HK",
                0x1004: "zh_SG", 0x1404: "zh_MO",
                0x0C0A: "es", 0x080A: "es",
                0x0416: "pt_BR", 0x0816: "pt_BR",
                0x0407: "de", 0x040C: "fr",
            }
            code = table.get(lcid, "")
            if code:
                return _pick_available(_normalize(code))
        except Exception:
            pass
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var, "")
        if val:
            raw = val
            break
    if not raw:
        try:
            import locale

            raw = locale.getdefaultlocale()[0] or ""
        except Exception:
            raw = ""
    return _pick_available(_normalize(raw))


def _pick_available(code: str) -> str:
    """仅当对应语言包已安装（或内置）时采用，否则回落 en。"""
    return code if code in available_languages() else "en"


def _normalize(raw: str) -> str:
    """把 locale 字符串映射到受支持的 code（语言包未装时的回落由调用方处理）。"""
    if not raw:
        return "en"
    tag = raw.replace("-", "_").lower().split(".")[0].split("@")[0]
    base = tag.split("_")[0]
    if base == "zh":
        region = tag.split("_")[1] if "_" in tag else ""
        if region in ("tw", "hk", "mo"):
            return "zh_TW"
        return "zh_CN"
    if base == "ja":
        return "ja"
    if base == "ko":
        return "ko"
    if base == "es":
        return "es"
    if base == "pt":
        return "pt_BR"
    if base == "de":
        return "de"
    if base == "fr":
        return "fr"
    if base == "en":
        return "en"
    return "en"


def _resource_files(lang: str) -> list[str]:
    """返回 lang 的词条资源文件：目录 i18n/<lang>/ 下全部 *.json，或单文件。"""
    d = os.path.join(RESOURCE_DIR, lang)
    if os.path.isdir(d):
        return sorted(glob.glob(os.path.join(d, "*.json")))
    f = os.path.join(RESOURCE_DIR, lang + ".json")
    return [f] if os.path.exists(f) else []


def _load_table(lang: str) -> dict[str, str]:
    """加载并合并某语言全部词条文件；文件缺失/损坏时返回空表（不抛错）。"""
    merged: dict[str, str] = {}
    for f in _resource_files(lang):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, str):
                        merged[str(k)] = v
        except (OSError, json.JSONDecodeError):
            continue
    return merged


def load_language(lang: str) -> None:
    """把某语言的词条表载入缓存（语言不可用时回落 en）。"""
    global _current
    available = available_languages()
    if lang not in available:
        lang = "en"
    _current = lang
    if lang in _tables:
        return
    if lang == "zh_CN":
        _tables[lang] = {}
    elif lang in BUILTIN_LANGS:
        _tables[lang] = _load_table(lang)
    else:
        from . import langpack_store
        _tables[lang] = langpack_store.load_installed_table(lang)


def current_language() -> str:
    return _current


def set_language(lang: str) -> None:
    """程序启动时调用：按用户配置或系统探测设置语言。"""
    load_language(lang or detect_language())


def translate(msgid: str, **kwargs) -> str:
    """翻译 msgid；命中词条则按 kwargs 格式化；未命中回退原文（并记录缺失）。"""
    text = msgid
    if _current != "zh_CN":
        text = _tables.get(_current, {}).get(msgid)
        if text is None:
            _missing.add(msgid)
            text = msgid
    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            pass
    return text


# 便捷别名：core/ui 各模块统一 `from .i18n import t`
t = translate


def missing_keys() -> set[str]:
    """返回当前语言下未命中词条的 msgid 集合（供覆盖度检测）。"""
    return set(_missing)


def languages_available() -> dict[str, str]:
    return available_languages()


def format_bool(value: bool, true_text: str, false_text: str) -> str:
    return true_text if value else false_text


# 模块导入期即确定语言（进程级，便于命令行/后台线程使用）
set_language("")
