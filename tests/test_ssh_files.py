# -*- coding: utf-8 -*-
"""core/ssh_files：SFTP 浏览与受控写入（假 SFTP，不真连远端）。"""
from __future__ import annotations

import errno
import os
import stat as pystat
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n, ssh_files, ssh_manager


class _Attr:
    def __init__(self, name, mode, size=0, mtime=0, uid=0, gid=0):
        self.filename = name
        self.st_mode = mode
        self.st_size = size
        self.st_mtime = mtime
        self.st_uid = uid
        self.st_gid = gid


class FakeSftp:
    """内存 SFTP：路径 → (mode, bytes|None)；目录用 bytes=None。"""

    def __init__(self, tree=None):
        self.tree = dict(tree or {})
        self.closed = False
        self.puts = []
        self.gets = []
        self.mkdirs = []
        self.removes = []
        self.rmdirs = []

    def close(self):
        self.closed = True

    def listdir_attr(self, path):
        if path in (".", ""):
            path = "/"
        path = path.rstrip("/") or "/"
        if path not in self.tree:
            raise OSError(errno.ENOENT, "No such file", path)
        mode, _ = self.tree[path]
        if not pystat.S_ISDIR(mode):
            raise OSError(errno.ENOTDIR, "Not a directory", path)
        prefix = "/" if path == "/" else path.rstrip("/") + "/"
        out = []
        for key, (m, data) in self.tree.items():
            if key in ("/", path):
                continue
            if not key.startswith(prefix):
                continue
            rest = key[len(prefix):]
            if not rest or "/" in rest:
                continue
            out.append(_Attr(rest, m, size=len(data) if data is not None else 0))
        return out

    def stat(self, path):
        path = path.rstrip("/") or "/"
        if path == ".":
            path = "/"
        if path not in self.tree:
            raise OSError(errno.ENOENT, "No such file", path)
        mode, data = self.tree[path]
        return _Attr(os.path.basename(path) or path, mode,
                     size=len(data) if data is not None else 0)

    def open(self, path, mode="rb"):
        path = path.rstrip("/") or path
        if path not in self.tree or self.tree[path][1] is None:
            raise OSError(errno.ENOENT, "No such file", path)
        data = self.tree[path][1]

        class _FH:
            def __init__(self, blob):
                self._blob = blob
                self._pos = 0

            def read(self, n=-1):
                if n < 0:
                    chunk = self._blob[self._pos:]
                else:
                    chunk = self._blob[self._pos:self._pos + n]
                self._pos += len(chunk)
                return chunk

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return _FH(data)

    def get(self, remote, local):
        attr = self.stat(remote)
        mode, data = self.tree[remote.rstrip("/") or remote]
        if data is None:
            raise OSError(errno.EISDIR, "Is a directory", remote)
        with open(local, "wb") as f:
            f.write(data)
        self.gets.append((remote, local, attr.st_size))

    def put(self, local, remote):
        with open(local, "rb") as f:
            data = f.read()
        self.tree[remote] = (pystat.S_IFREG | 0o644, data)
        self.puts.append((local, remote, len(data)))

    def mkdir(self, path):
        path = path.rstrip("/") or path
        if path in self.tree:
            raise OSError(errno.EEXIST, "File exists", path)
        self.tree[path] = (pystat.S_IFDIR | 0o755, None)
        self.mkdirs.append(path)

    def remove(self, path):
        path = path.rstrip("/") or path
        if path not in self.tree or self.tree[path][1] is None:
            raise OSError(errno.ENOENT, "No such file", path)
        del self.tree[path]
        self.removes.append(path)

    def rmdir(self, path):
        path = path.rstrip("/") or path
        if path not in self.tree or not pystat.S_ISDIR(self.tree[path][0]):
            raise OSError(errno.ENOENT, "No such file", path)
        # 非空检查
        prefix = path.rstrip("/") + "/"
        for key in self.tree:
            if key.startswith(prefix) and key != path:
                raise OSError(errno.ENOTEMPTY, "Directory not empty", path)
        del self.tree[path]
        self.rmdirs.append(path)


class FakeClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


HOST = {"name": "demo", "host": "10.0.0.8", "port": 22, "user": "deploy",
        "auth": "password", "password": "x"}


class SshFilesTest(unittest.TestCase):
    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.sftp = FakeSftp({
            "/": (pystat.S_IFDIR | 0o755, None),
            "/home": (pystat.S_IFDIR | 0o755, None),
            "/home/deploy": (pystat.S_IFDIR | 0o755, None),
            "/home/deploy/a.txt": (pystat.S_IFREG | 0o644, b"hello\n"),
            "/home/deploy/big.bin": (pystat.S_IFREG | 0o644, b"x" * 100),
            "/home/deploy/sub": (pystat.S_IFDIR | 0o755, None),
        })
        self.client = FakeClient()

        def open_sftp(host, timeout=10.0, trust=False):
            return self.client, self.sftp

        self._patch = mock.patch.object(ssh_manager, "open_sftp", side_effect=open_sftp)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.addCleanup(lambda: _i18n.set_language(self._lang))

    def test_list_dir_sorted_dirs_first(self):
        res = ssh_files.list_dir(HOST, "/home/deploy", limit=10)
        self.assertTrue(res["ok"], res)
        names = [e["name"] for e in res["entries"]]
        self.assertEqual(names[0], "sub")
        self.assertIn("a.txt", names)
        self.assertFalse(res["truncated"])
        self.assertTrue(self.client.closed)
        self.assertTrue(self.sftp.closed)

    def test_list_dir_truncates(self):
        res = ssh_files.list_dir(HOST, "/home/deploy", limit=1, offset=0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 1)
        self.assertTrue(res["truncated"])
        self.assertEqual(res["total"], 3)

    def test_stat_and_cat(self):
        st = ssh_files.stat_path(HOST, "/home/deploy/a.txt")
        self.assertTrue(st["ok"])
        self.assertEqual(st["entry"]["type"], "file")
        self.assertEqual(st["entry"]["size"], 6)
        cat = ssh_files.read_text(HOST, "/home/deploy/a.txt")
        self.assertTrue(cat["ok"])
        self.assertEqual(cat["content"], "hello\n")
        self.assertFalse(cat["truncated"])

    def test_cat_truncates(self):
        cat = ssh_files.read_text(HOST, "/home/deploy/big.bin", max_bytes=10)
        self.assertTrue(cat["ok"])
        self.assertEqual(cat["read_bytes"], 10)
        self.assertTrue(cat["truncated"])

    def test_cat_rejects_directory(self):
        cat = ssh_files.read_text(HOST, "/home/deploy")
        self.assertFalse(cat["ok"])
        self.assertEqual(cat["error_kind"], "is_dir")

    def test_download_dry_run_and_real(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = os.path.join(tmp, "out.txt")
            dry = ssh_files.download(HOST, "/home/deploy/a.txt", local, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertFalse(os.path.exists(local))
            got = ssh_files.download(HOST, "/home/deploy/a.txt", local)
            self.assertTrue(got["ok"])
            with open(local, "rb") as f:
                self.assertEqual(f.read(), b"hello\n")

    def test_download_too_large(self):
        res = ssh_files.download(
            HOST, "/home/deploy/big.bin", "/tmp/x", max_bytes=10)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_kind"], "too_large")

    def test_upload_needs_yes_to_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = os.path.join(tmp, "new.txt")
            with open(local, "w", encoding="utf-8") as f:
                f.write("n")
            blocked = ssh_files.upload(HOST, local, "/home/deploy/a.txt")
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["error_kind"], "exists")
            dry = ssh_files.upload(HOST, local, "/home/deploy/a.txt", dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["exists"])
            ok = ssh_files.upload(HOST, local, "/home/deploy/a.txt", yes=True)
            self.assertTrue(ok["ok"])
            self.assertTrue(ok["overwrote"])

    def test_mkdir_and_rm_gates(self):
        dry = ssh_files.mkdir(HOST, "/home/deploy/newdir", dry_run=True)
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["dry_run"])
        self.assertEqual(self.sftp.mkdirs, [])
        mk = ssh_files.mkdir(HOST, "/home/deploy/newdir")
        self.assertTrue(mk["ok"])
        self.assertIn("/home/deploy/newdir", self.sftp.mkdirs)

        need = ssh_files.remove(HOST, "/home/deploy/a.txt")
        self.assertFalse(need["ok"])
        self.assertEqual(need["error_kind"], "need_confirm")
        preview = ssh_files.remove(HOST, "/home/deploy/a.txt", dry_run=True)
        self.assertTrue(preview["ok"])
        self.assertEqual(self.sftp.removes, [])
        gone = ssh_files.remove(HOST, "/home/deploy/a.txt", yes=True)
        self.assertTrue(gone["ok"])
        self.assertIn("/home/deploy/a.txt", self.sftp.removes)

    def test_host_key_not_trusted_surfaces(self):
        def boom(*a, **k):
            raise ssh_manager.HostKeyNotTrusted("10.0.0.8", "ssh-ed25519",
                                                "SHA256:abc")

        with mock.patch.object(ssh_manager, "open_sftp", side_effect=boom):
            res = ssh_files.list_dir(HOST, "/")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_kind"], "host_key")
        self.assertEqual(res["fingerprint"], "SHA256:abc")

    def test_bad_path_rejected(self):
        res = ssh_files.list_dir(HOST, "a\x00b")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_kind"], "bad_path")

    def test_not_found_errno(self):
        res = ssh_files.stat_path(HOST, "/no/such")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_kind"], "not_found")


class SshFileCliTest(unittest.TestCase):
    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(lambda: _i18n.set_language(self._lang))

    def test_parser_commands(self):
        import cli
        cases = {
            ("ssh", "file", "ls", "--host", "demo"): "ssh.file.ls",
            ("ssh", "file", "stat", "--host", "demo", "/tmp"): "ssh.file.stat",
            ("ssh", "file", "cat", "--host", "demo", "/tmp/a"): "ssh.file.cat",
            ("ssh", "file", "get", "--host", "demo", "/r", "/l"): "ssh.file.get",
            ("ssh", "file", "put", "--host", "demo", "/l", "/r"): "ssh.file.put",
            ("ssh", "file", "mkdir", "--host", "demo", "/d"): "ssh.file.mkdir",
            ("ssh", "file", "rm", "--host", "demo", "/f"): "ssh.file.rm",
        }
        for argv, expected in cases.items():
            with self.subTest(argv):
                ns = cli.build_parser().parse_args(list(argv))
                self.assertEqual(ns.command, expected)
                self.assertTrue(callable(ns.func))

    def test_rm_requires_yes_via_cli(self):
        import cli
        from cli_app import common as cli_common
        from core import ssh_store
        from tests.fakes import FakeConfig

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "ssh_hosts.json")
        env = mock.patch.dict(os.environ, {
            "PHPVM_SSH_HOSTS": path,
            "PHPVM_SSH_KNOWN_HOSTS": os.path.join(tmp.name, "known"),
            "PHPVM_SSH_KEY_DIR": os.path.join(tmp.name, "keys"),
        })
        env.start()
        self.addCleanup(env.stop)
        cfg = FakeConfig(settings={"ssh_snippets_builtin": 1})
        p = mock.patch.object(cli_common, "Config", return_value=cfg)
        p.start()
        self.addCleanup(p.stop)
        host, err = ssh_store.add_host({
            "name": "demo", "host": "10.0.0.8", "user": "deploy",
            "auth": "password", "password": "x"})
        self.assertEqual(err, "")
        ns = cli.build_parser().parse_args(
            ["ssh", "file", "rm", "--host", "demo", "/tmp/x"])
        result = cli.Result()
        with mock.patch("core.ssh_files.remove",
                        return_value={"ok": False, "error_kind": "need_confirm",
                                      "error": "need yes", "path": "/tmp/x",
                                      "target": "deploy@10.0.0.8"}):
            ns.func(ns, result)
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()
