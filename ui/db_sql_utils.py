# -*- coding: utf-8 -*-
"""SQLyog 风格 SQL 编辑器与结果集的纯逻辑工具（无 tkinter 依赖，便于单测）。

提供：
- 多语句按分号切分（跳过字符串与注释）及「光标所在语句」提取（F9）；
- 轻量 SQL 词法着色扫描（关键字 / 函数 / 字符串 / 注释 / 数字）；
- 轻量 SQL 格式化（大写关键字 + 主子句换行）；
- 常用 SQL 模板生成（SELECT / COUNT / INSERT / EXPLAIN / DDL）；
- 结果行导出与复制（TSV / JSON / INSERT / CSV）及列排序。
"""
from __future__ import annotations

import csv
import json
import re
from typing import Any, Sequence

from core.db.base import quote_ident

SQL_KEYWORDS: frozenset[str] = frozenset({
    "SELECT", "FROM", "WHERE", "AND", "OR", "NOT", "IN", "IS", "NULL",
    "AS", "ON", "USING", "JOIN", "INNER", "LEFT", "RIGHT", "OUTER", "CROSS",
    "FULL", "UNION", "ALL", "DISTINCT", "GROUP", "BY", "HAVING", "ORDER",
    "ASC", "DESC", "LIMIT", "OFFSET", "WITH", "RECURSIVE", "CASE", "WHEN",
    "THEN", "ELSE", "END", "BETWEEN", "LIKE", "REGEXP", "EXISTS", "TRUE",
    "FALSE", "SHOW", "DATABASES", "TABLES", "COLUMNS", "INDEX", "CREATE",
    "TABLE", "VIEW", "DATABASE", "DESCRIBE", "EXPLAIN", "PRAGMA", "VALUES",
    "INSERT", "INTO", "UPDATE", "SET", "DELETE", "DROP", "ALTER", "ADD",
    "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "UNIQUE", "DEFAULT", "ENGINE",
    "CHARSET", "COLLATE", "AUTO_INCREMENT", "COMMENT", "IF", "USE",
})

SQL_FUNCTIONS: frozenset[str] = frozenset({
    "COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE", "IFNULL", "NULLIF",
    "CONCAT", "GROUP_CONCAT", "SUBSTR", "SUBSTRING", "LENGTH", "CHAR_LENGTH",
    "LOWER", "UPPER", "TRIM", "LTRIM", "RTRIM", "REPLACE", "ROUND", "FLOOR",
    "CEIL", "ABS", "NOW", "CURDATE", "CURTIME", "DATE", "DATE_FORMAT",
    "DATETIME", "STRFTIME", "UNIX_TIMESTAMP", "FROM_UNIXTIME", "CAST",
    "CONVERT", "JSON_EXTRACT", "TYPEOF", "VERSION", "DATABASE",
})

# 单遍正则词法扫描：注释 > 字符串 > 数字 > 标识符
_TOKEN_RE = re.compile(
    r"(?P<comment>--[^\n]*|#[^\n]*|/\*[\s\S]*?\*/)"
    r"|(?P<string>'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\")"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
    r"|(?P<ident>\b[A-Za-z_][A-Za-z0-9_]*\b)"
)

# 格式化时在前面换行的主子句（长词组优先）
_CLAUSE_RE = re.compile(
    r"\b(INNER\s+JOIN|LEFT\s+OUTER\s+JOIN|RIGHT\s+OUTER\s+JOIN|"
    r"LEFT\s+JOIN|RIGHT\s+JOIN|CROSS\s+JOIN|FULL\s+JOIN|UNION\s+ALL|"
    r"GROUP\s+BY|ORDER\s+BY|"
    r"SELECT|FROM|WHERE|HAVING|LIMIT|OFFSET|JOIN|UNION|SET|VALUES)\b",
    re.IGNORECASE,
)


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
        # 块注释 /* ... */
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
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


def extract_statement_at(sql: str, cursor_offset: int) -> str:
    """提取光标位置所在的单条 SQL（SQLyog F9 行为）。

    - 光标落在某条语句范围内（含末尾分号）→ 返回该条；
    - 光标在两条语句之间的空白处 → 返回紧邻前一条；若在首条之前则返回首条。
    """
    stmts = split_statements(sql)
    if not stmts:
        return ""
    pos = max(0, min(int(cursor_offset), len(sql or "")))
    # 1) 光标落在 [start, end + 1] 内（end 是分号位置，允许光标紧贴分号后）
    for start, end, text in stmts:
        if start <= pos <= end + 1:
            return text
    # 2) 光标在空白处：取最后一个 start <= pos 的语句
    prev = ""
    for start, _end, text in stmts:
        if start <= pos:
            prev = text
        else:
            break
    return prev or stmts[0][2]


def tokenize_sql(sql: str) -> list[tuple[str, int, int]]:
    """扫描 SQL 返回 ``[(tag_name, start_char, end_char), ...]``。

    ``tag_name`` 取值：``comment`` / ``string`` / ``number`` / ``keyword`` / ``function``。
    """
    text = sql or ""
    tokens: list[tuple[str, int, int]] = []
    n = len(text)
    for m in _TOKEN_RE.finditer(text):
        kind = m.lastgroup
        start, end = m.start(), m.end()
        if kind in ("comment", "string", "number"):
            tokens.append((kind, start, end))
        elif kind == "ident":
            word = m.group(0).upper()
            if word in SQL_KEYWORDS:
                tokens.append(("keyword", start, end))
            elif word in SQL_FUNCTIONS:
                # 若紧跟 '(' 则明确高亮为函数
                j = end
                while j < n and text[j] in (" ", "\t"):
                    j += 1
                if j < n and text[j] == "(":
                    tokens.append(("function", start, end))
    return tokens


def format_sql(sql: str) -> str:
    """轻量 SQL 格式化：关键字大写 + 主子句分行（保留字符串与注释原样）。"""
    text = (sql or "").strip()
    if not text:
        return ""

    # 用占位符保护字符串和注释，防止改写其内容
    protected: list[str] = []

    def _stash(match: re.Match) -> str:
        idx = len(protected)
        protected.append(match.group(0))
        return f"__PHPVM_PROT_{idx}__"

    prot_re = re.compile(
        r"--[^\n]*|#[^\n]*|/\*[\s\S]*?\*/|'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\""
    )
    masked = prot_re.sub(_stash, text)

    # 折叠多余空白（保留分号后的换行）
    masked = re.sub(r"[ \t\r\n]+", " ", masked).strip()

    # 关键字大写
    def _upper_kw(match: re.Match) -> str:
        w = match.group(0)
        return w.upper() if w.upper() in SQL_KEYWORDS else w

    masked = re.sub(r"\b[A-Za-z_][A-Za-z0-9_]*\b", _upper_kw, masked)

    # 主子句前换行
    def _break_clause(match: re.Match) -> str:
        clause = re.sub(r"\s+", " ", match.group(0)).upper()
        return "\n" + clause

    masked = _CLAUSE_RE.sub(_break_clause, masked).lstrip("\n")
    # WHERE 里的 AND / OR 缩进换行
    masked = re.sub(r"\s+\b(AND|OR)\b\s+", r"\n  \1 ", masked)
    # 分号后换两行分隔多条语句
    masked = re.sub(r"\s*;\s*", ";\n\n", masked).strip()

    # 还原受保护片段
    for idx, orig in enumerate(protected):
        masked = masked.replace(f"__PHPVM_PROT_{idx}__", orig)
    return masked


def generate_sql(kind: str, table: str, *, database: str = "",
                 columns: Sequence[str] | None = None,
                 engine: str = "mysql") -> str:
    """按表名和引擎生成常用 SQL 模板。"""
    eng = (engine or "mysql").lower()
    qtbl = quote_ident(table, engine=eng)
    if database and eng == "mysql":
        fq = f"{quote_ident(database, engine=eng)}.{qtbl}"
    else:
        fq = qtbl

    col_list = [quote_ident(c, engine=eng) for c in (columns or ()) if c]
    if kind == "select":
        cols = ", ".join(col_list[:12]) if col_list else "*"
        return f"SELECT {cols}\nFROM {fq}\nLIMIT 100;"
    if kind == "count":
        return f"SELECT COUNT(*) AS total\nFROM {fq};"
    if kind == "insert":
        if col_list:
            cols = ", ".join(col_list)
            vals = ", ".join(["''"] * len(col_list))
            return f"-- 提示：当前面板为只读模式，此模板仅供复制使用\nINSERT INTO {fq} ({cols})\nVALUES ({vals});"
        return f"-- 提示：当前面板为只读模式，此模板仅供复制使用\nINSERT INTO {fq} ()\nVALUES ();"
    if kind == "explain":
        return f"EXPLAIN SELECT *\nFROM {fq}\nLIMIT 100;"
    if kind == "ddl":
        if eng == "sqlite":
            lit = "'" + table.replace("'", "''") + "'"
            return f"SELECT sql FROM sqlite_master WHERE name = {lit};"
        return f"SHOW CREATE TABLE {fq};"
    return f"SELECT * FROM {fq} LIMIT 100;"


def format_row_tsv(row: Sequence[Any]) -> str:
    return "\t".join("" if v is None else str(v) for v in row)


def format_row_json(columns: Sequence[str], row: Sequence[Any]) -> str:
    obj = {}
    for i, col in enumerate(columns):
        val = row[i] if i < len(row) else None
        obj[str(col)] = None if val == "NULL" else val
    return json.dumps(obj, ensure_ascii=False, indent=2)


def format_row_insert(table: str, columns: Sequence[str], row: Sequence[Any],
                      *, engine: str = "mysql") -> str:
    eng = (engine or "mysql").lower()
    tbl = quote_ident(table or "table_name", engine=eng)
    cols = ", ".join(quote_ident(c, engine=eng) for c in columns)
    vals: list[str] = []
    for i in range(len(columns)):
        v = row[i] if i < len(row) else None
        if v is None or v == "NULL":
            vals.append("NULL")
        else:
            s = str(v)
            if eng == "sqlite":
                vals.append("'" + s.replace("'", "''") + "'")
            else:
                vals.append("'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'")
    return f"INSERT INTO {tbl} ({cols}) VALUES ({', '.join(vals)});"


def export_rows_csv(path: str, columns: Sequence[str],
                    rows: Sequence[Sequence[Any]]) -> int:
    """导出结果集为 UTF-8 BOM CSV（Excel 打开不乱码），返回写入行数。"""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        if columns:
            writer.writerow(list(columns))
        for r in rows:
            writer.writerow(["" if v is None else v for v in r])
    return len(rows)


def sort_rows(rows: Sequence[Sequence[Any]], col_index: int,
              *, reverse: bool = False) -> list[list[Any]]:
    """按指定列对行排序：空/NULL 放末尾，数字按数值比较，其余按小写文本比较。"""
    non_null: list[list[Any]] = []
    nulls: list[list[Any]] = []
    for r in rows:
        item = list(r)
        val = item[col_index] if col_index < len(item) else None
        if val is None or val == "" or val == "NULL":
            nulls.append(item)
        else:
            non_null.append(item)

    def _key(item: list[Any]):
        val = item[col_index]
        s = str(val).strip()
        try:
            return (0, float(s), "")
        except ValueError:
            return (1, 0.0, s.lower())

    non_null.sort(key=_key, reverse=reverse)
    return non_null + nulls
