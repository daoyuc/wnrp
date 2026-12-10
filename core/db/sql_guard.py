# -*- coding: utf-8 -*-
"""SQL 语句切分、分类与写操作守卫（纯函数，无 IO；facade / CLI / GUI 共用）。

分类结果决定一条语句能否进入写路径（ADR 47）：

- ``read``：SELECT / SHOW / DESCRIBE / EXPLAIN / PRAGMA / VALUES，以及不含 DML 的 WITH；
- ``write``：单条 INSERT / UPDATE / DELETE / REPLACE（含 ``WITH … DELETE`` 等形式）；
- ``forbidden``：多语句、DDL、SET / CALL / LOAD 等，以及 ``INTO OUTFILE`` 一类写文件语法；
- ``empty``：空白输入。

读路径（``facade.query_sql``）不依赖写判定，仍由只读连接兜底；这里只决定「写」能否开始。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from core.i18n import t

READ_HEADS = frozenset({
    "select", "show", "describe", "desc", "explain", "with", "pragma", "values",
})
WRITE_VERBS = frozenset({"insert", "update", "delete", "replace"})

# 注释 / 字符串 / 引号标识符：掩码后再做关键字判定，避免误伤字面量里的 where、; 等
# 注意：不把 MySQL 可执行注释 /*! ... */ 当成普通注释剥离，防止绕过守卫
_MASK_RE = re.compile(
    r"(?P<comment>--[^\n]*|#[^\n]*|/\*(?!!)[\s\S]*?\*/)"
    r"|(?P<quoted>'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"|`[^`]*`)"
)
_EXEC_COMMENT_OPEN_RE = re.compile(r"/\*!\d*|\*/")
_HEAD_RE = re.compile(r"[\s(]*([A-Za-z_]+)")
_WHERE_RE = re.compile(r"\bWHERE\b", re.I)
_WITH_DML_RE = re.compile(
    r"\b(INSERT\s+INTO|REPLACE\s+INTO|DELETE\s+FROM|UPDATE)\b", re.I)
_OUTFILE_RE = re.compile(r"\bINTO\s+(OUTFILE|DUMPFILE)\b", re.I)


def split_statements(sql: str) -> list[tuple[int, int, str]]:
    """按顶层分号切分 SQL，返回 ``[(start, end, stripped_sql), ...]``。

    正确忽略单/双引号字符串、反引号标识符、``--`` / ``#`` 单行注释与 ``/* */`` 块注释。
    """
    text = sql or ""
    n = len(text)
    out: list[tuple[int, int, str]] = []
    stmt_start = 0
    i = 0
    while i < n:
        ch = text[i]
        # 单行注释 -- 或 #
        if (ch == "-" and i + 1 < n and text[i + 1] == "-") or ch == "#":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        # 块注释 /* ... */（不跳过 MySQL 可执行注释 /*! ... */，使其内部语句参与分号切分）
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            if i + 2 < n and text[i + 2] == "!":
                i += 3
                continue
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        # 字符串 / 反引号标识符
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and quote != "`" and i + 1 < n:
                    i += 2
                    continue
                if c == quote:
                    if i + 1 < n and text[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        # 顶层分号
        if ch == ";":
            piece = text[stmt_start:i].strip()
            if piece:
                out.append((stmt_start, i, piece))
            stmt_start = i + 1
            i += 1
            continue
        i += 1

    tail = text[stmt_start:].strip()
    if tail:
        out.append((stmt_start, n, tail))
    return out


def mask_sql(sql: str) -> str:
    """注释换成空格、字符串与引号标识符换成 ``''``，便于做关键字判定。"""
    def _rep(m: re.Match) -> str:
        return " " if m.group("comment") is not None else "''"
    return _MASK_RE.sub(_rep, sql or "")


def first_keyword(sql: str) -> str:
    """首关键字（小写）；注释与前导括号会被跳过。"""
    m = _HEAD_RE.match(mask_sql(sql or ""))
    return m.group(1).lower() if m else ""


def has_executable_comment(sql: str) -> bool:
    """是否含 MySQL 可执行注释 ``/*! ... */``（字符串与普通注释之外）。"""
    return "/*!" in mask_sql(sql or "")


def writes_file(sql: str) -> bool:
    """是否含 ``INTO OUTFILE`` / ``INTO DUMPFILE``（服务端写文件，任何模式都禁止）。"""
    masked = _EXEC_COMMENT_OPEN_RE.sub(" ", mask_sql(sql or ""))
    return bool(_OUTFILE_RE.search(masked))


@dataclass(frozen=True)
class SqlClass:
    kind: str                 # empty / read / write / forbidden
    verb: str = ""            # 首关键字或 DML 动词（小写）
    reason: str = ""          # kind 为 forbidden / empty 时的用户可读说明
    statement: str = ""       # 单条语句原文（去首尾空白、不含结尾分号）
    needs_where: bool = False
    has_where: bool = False

    @property
    def is_write(self) -> bool:
        return self.kind == "write"

    @property
    def full_table(self) -> bool:
        """写语句会影响整张表（UPDATE / DELETE 且没有 WHERE）。"""
        return self.is_write and self.needs_where and not self.has_where

    def as_dict(self) -> dict:
        out = asdict(self)
        out["full_table"] = self.full_table
        return out


def classify_sql(sql: str) -> SqlClass:
    """把一段 SQL 归类；只做语法层判定，不触库。"""
    stmts = split_statements(sql or "")
    if not stmts:
        return SqlClass("empty", reason=t("请输入 SQL 语句"))
    if len(stmts) > 1:
        return SqlClass("forbidden", reason=t("一次只能执行一条语句（请逐条执行）"))
    statement = stmts[0][2]
    if writes_file(statement):
        return SqlClass("forbidden", statement=statement,
                        reason=t("禁止 INTO OUTFILE / DUMPFILE（服务端写文件）"))
    if has_executable_comment(statement):
        return SqlClass(
            "forbidden", verb="/*!", statement=statement,
            reason=t("不支持的语句类型：{verb}（读写模式仅允许 INSERT / UPDATE / DELETE / REPLACE）",
                     verb="/*!"),
        )
    masked = mask_sql(statement)
    m = _HEAD_RE.match(masked)
    head = m.group(1).lower() if m else ""
    if head == "with":
        dml = _WITH_DML_RE.search(masked)
        if dml is None:
            return SqlClass("read", verb="with", statement=statement)
        verb = dml.group(1).split()[0].lower()
        pos = dml.start()
    elif head in WRITE_VERBS:
        verb, pos = head, 0
    elif head in READ_HEADS:
        return SqlClass("read", verb=head, statement=statement)
    else:
        return SqlClass(
            "forbidden", verb=head, statement=statement,
            reason=t("不支持的语句类型：{verb}（读写模式仅允许 INSERT / UPDATE / DELETE / REPLACE）",
                     verb=(head or "?").upper()),
        )
    needs_where = verb in ("update", "delete")
    has_where = bool(_WHERE_RE.search(masked, pos)) if needs_where else True
    return SqlClass("write", verb=verb, statement=statement,
                    needs_where=needs_where, has_where=has_where)
