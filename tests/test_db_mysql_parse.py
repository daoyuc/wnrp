# -*- coding: utf-8 -*-
"""MySQL 读路径输出解析（mysql --batch，非 raw）：转义还原、CRLF、字节解码、错位即报错、argv 契约。

样例字节取自真实 mysql 8.4 客户端对 MySQL 5.7 的 ``--batch``（非 raw）输出：
反斜杠 / 换行 / 制表符 / NUL 被转义；裸 CR、退格、Ctrl-Z 原样输出；emoji 为原始 UTF-8。
"""
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n
from core.db.base import DriverError
from core.db.mysql_cli import MysqlCliDriver, _decode_output, _parse_batch, _unescape_batch

PROBE = (b'a\tb\tc\td\te\tf\tg\th\ti\tj\tk\nback\\\\slash\tl\\nx\tt\\ty\tcr\rlf\tnul\\0x\t'
         b'bs\x08z\tz\x1aw\t\\\\n\temoji \xf0\x9f\x98\x80\tq"q\ttrail\r\n')
PROBE_EXPECT = [
    "back\\slash", "l\nx", "t\ty", "cr\rlf", "nul\x00x", "bs\x08z", "z\x1aw",
    "\\n", "emoji \U0001F600", 'q"q', "trail\r",
]


class BatchParseTest(unittest.TestCase):
    def test_probe_output_round_trips(self):
        header, rows = _parse_batch(_decode_output(PROBE))
        self.assertEqual(header, list("abcdefghijk"))
        self.assertEqual(rows, [PROBE_EXPECT])

    def test_multiline_cell_stays_one_row(self):
        # 旧实现会把 "5\n12\tfake" 拆成两行并错位；现在必须是一行
        header, rows = _parse_batch("id\tnote\n5\tline1\\nline2\n12\treal\n")
        self.assertEqual(header, ["id", "note"])
        self.assertEqual(rows, [["5", "line1\nline2"], ["12", "real"]])

    def test_lf_output_keeps_cell_trailing_cr(self):
        # 类 Unix 输出：行尾只有 LF；单元格末尾的裸 CR 必须保留
        _h, rows = _parse_batch("a\tb\n1\tx\r\n")
        self.assertEqual(rows, [["1", "x\r"]])

    def test_crlf_output_strips_only_line_terminator(self):
        # Windows 文本模式：表头以 CR 结尾即为 CRLF 输出，只剥行尾一个 CR
        header, rows = _parse_batch("a\tb\r\n1\tx\r\r\n")
        self.assertEqual(header, ["a", "b"])
        self.assertEqual(rows, [["1", "x\r"]])

    def test_empty_string_and_null_are_kept_distinct_from_missing(self):
        _h, rows = _parse_batch("a\tb\n1\t\n2\tNULL\n")
        self.assertEqual(rows, [["1", ""], ["2", "NULL"]])

    def test_header_only_and_empty_output(self):
        self.assertEqual(_parse_batch("a\tb\n"), (["a", "b"], []))
        self.assertEqual(_parse_batch(""), ([], []))
        self.assertEqual(_parse_batch("   \n"), ([], []))

    def test_extra_column_is_an_error_not_silent_truncation(self):
        with self.assertRaises(DriverError) as cm:
            _parse_batch("a\tb\n1\tx\ty\n")
        self.assertEqual(cm.exception.kind, "parse")

    def test_short_row_is_an_error_not_silent_padding(self):
        with self.assertRaises(DriverError) as cm:
            _parse_batch("a\tb\n1\n")
        self.assertEqual(cm.exception.kind, "parse")


class UnescapeTest(unittest.TestCase):
    def test_known_escapes(self):
        self.assertEqual(_unescape_batch("\\0"), "\x00")
        self.assertEqual(_unescape_batch("\\n"), "\n")
        self.assertEqual(_unescape_batch("\\t"), "\t")
        self.assertEqual(_unescape_batch("\\r"), "\r")
        self.assertEqual(_unescape_batch("\\b"), "\b")
        self.assertEqual(_unescape_batch("\\Z"), "\x1a")

    def test_escaped_backslash_is_scanned_left_to_right(self):
        # 原值 ``\n``（反斜杠 + n）输出为 ``\\n``：必须还原成两个字符，而不是换行
        self.assertEqual(_unescape_batch("\\\\n"), "\\n")
        self.assertEqual(_unescape_batch("\\\\"), "\\")

    def test_unknown_escape_and_trailing_backslash_are_kept(self):
        self.assertEqual(_unescape_batch("a\\x"), "a\\x")
        self.assertEqual(_unescape_batch("trailing\\"), "trailing\\")

    def test_plain_text_untouched(self):
        self.assertEqual(_unescape_batch("plain text"), "plain text")


class DecodeTest(unittest.TestCase):
    def test_utf8_bytes_decode_including_4_byte(self):
        self.assertEqual(_decode_output(b"\xf0\x9f\x98\x80"), "\U0001F600")

    def test_empty_and_passthrough(self):
        self.assertEqual(_decode_output(None), "")
        self.assertEqual(_decode_output(b""), "")
        self.assertEqual(_decode_output("already str"), "already str")


class ExecContractTest(unittest.TestCase):
    """_exec_direct 的契约：batch 非 raw、连接后 SET NAMES、按字节读取、stderr 归类。"""

    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(_i18n.set_language, self._lang)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        from core import file_backup
        mock.patch.object(file_backup, "set_secret_permissions", return_value=True).start()
        mock.patch("core.db.mysql_cli.find_mysql_cli", return_value="/usr/bin/mysql").start()
        self.addCleanup(mock.patch.stopall)
        self.conn = {"id": "c1", "name": "shop", "engine": "mysql", "host": "127.0.0.1",
                     "port": 3306, "user": "root", "database": "shop", "access_mode": "readonly"}

    def _run(self, *, stdout=b"", stderr=b"", rc=0):
        proc = subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)
        return mock.patch("core.db.mysql_cli.subprocess.run", return_value=proc)

    def test_argv_is_batch_without_raw_and_sets_names(self):
        with self._run(stdout=b"a\n1\n") as run:
            res = MysqlCliDriver(self.conn)._exec("SELECT 1 AS a", expect_table=True)
        argv = run.call_args[0][0]
        self.assertIn("--batch", argv)
        self.assertNotIn("--raw", argv)
        self.assertIn("--init-command=SET NAMES utf8mb4", argv)
        self.assertNotIn("text", run.call_args.kwargs)  # 按字节读取，不走通用换行
        self.assertEqual(res.columns, ["a"])
        self.assertEqual(res.rows, [["1"]])

    def test_bare_cr_in_cell_survives_subprocess_capture(self):
        with self._run(stdout=b"a\tb\n1\tcr\rlf\n") as run:
            res = MysqlCliDriver(self.conn)._exec("SELECT 1", expect_table=True)
        self.assertEqual(res.rows, [["1", "cr\rlf"]])

    def test_access_denied_is_classified_as_auth(self):
        with self._run(stderr=b"ERROR 1045 (28000): Access denied for user 'root'", rc=1):
            with self.assertRaises(DriverError) as cm:
                MysqlCliDriver(self.conn)._exec("SELECT 1", expect_table=True)
        self.assertEqual(cm.exception.kind, "auth")


if __name__ == "__main__":
    unittest.main()
