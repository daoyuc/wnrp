# -*- coding: utf-8 -*-
"""可下载语言包架构测试：目录校验、安装/卸载、词条加载与回退。"""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from core import app_paths, i18n, langpacks


def _write_json(path: str, data) -> None:
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def _make_pack(code="es", name="Español", version="1.0.0",
               messages=None) -> dict:
    return {
        "schema": 1,
        "code": code,
        "name": name,
        "version": version,
        "min_app": "1.0.0",
        "messages": messages or {"语言包": "Paquetes de idioma",
                                 "你好": "Hola"},
    }


def _make_source(root: str, pack: dict) -> tuple[str, str]:
    """在临时目录写出语言包与目录，返回 (index_path, pack_path)。"""
    pack_path = os.path.join(root, pack["code"] + ".json")
    _write_json(pack_path, pack)
    with open(pack_path, "rb") as f:
        raw = f.read()
    index = {
        "schema": 1,
        "packs": [{
            "code": pack["code"],
            "name": pack["name"],
            "version": pack["version"],
            "file": pack["code"] + ".json",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size": len(raw),
            "description": "test pack",
        }],
    }
    index_path = os.path.join(root, "index.json")
    _write_json(index_path, index)
    return index_path, pack_path


class LangPackTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(app_paths, "_data_dir", self._tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)

        lang = i18n.current_language()
        self.addCleanup(i18n.set_language, lang)

    @property
    def root(self) -> str:
        return self._tmp.name


class CatalogTest(LangPackTestBase):
    def test_load_catalog_normalizes_entries(self):
        idx, _ = _make_source(self.root, _make_pack())
        entries = langpacks.load_catalog(idx)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["code"], "es")
        self.assertEqual(e["name"], "Español")
        self.assertEqual(e["version"], "1.0.0")
        self.assertEqual(len(e["sha256"]), 64)
        self.assertGreater(e["size"], 0)

    def test_rejects_traversal_filename(self):
        idx = os.path.join(self.root, "index.json")
        _write_json(idx, {"schema": 1, "packs": [{
            "code": "es", "name": "Español", "version": "1.0.0",
            "file": "../evil.json", "sha256": "0" * 64, "size": 1,
        }]})
        with self.assertRaises(langpacks.LangpackError):
            langpacks.load_catalog(idx)

    def test_rejects_builtin_code_and_duplicates(self):
        idx = os.path.join(self.root, "index.json")
        entry = {"code": "en", "name": "English", "version": "1.0.0",
                 "file": "en.json", "sha256": "0" * 64, "size": 1}
        _write_json(idx, {"schema": 1, "packs": [entry]})
        with self.assertRaises(langpacks.LangpackError):
            langpacks.load_catalog(idx)
        entry["code"] = "es"
        _write_json(idx, {"schema": 1, "packs": [entry, entry]})
        with self.assertRaises(langpacks.LangpackError):
            langpacks.load_catalog(idx)


class InstallTest(LangPackTestBase):
    def test_install_activate_and_remove(self):
        idx, _ = _make_source(self.root, _make_pack())
        info = langpacks.install_pack("es", index_url=idx)
        self.assertTrue(info["installed"])
        self.assertEqual(info["version"], "1.0.0")
        self.assertTrue(os.path.isfile(info["path"]))

        self.assertIn("es", i18n.available_languages())
        self.assertEqual(i18n.available_languages()["es"], "Español")
        i18n.load_language("es")
        self.assertEqual(i18n.current_language(), "es")
        self.assertEqual(i18n.t("语言包"), "Paquetes de idioma")

        removed = langpacks.remove_pack("es")
        self.assertTrue(removed["removed"])
        self.assertFalse(os.path.exists(info["path"]))
        self.assertNotIn("es", i18n.available_languages())

    def test_checksum_mismatch_leaves_nothing(self):
        idx, _ = _make_source(self.root, _make_pack())
        with io.open(idx, encoding="utf-8") as fh:
            data = json.load(fh)
        data["packs"][0]["sha256"] = "0" * 64
        _write_json(idx, data)
        with self.assertRaises(langpacks.LangpackError):
            langpacks.install_pack("es", index_url=idx)
        self.assertFalse(os.path.exists(
            os.path.join(self.root, "langpacks", "installed", "es.json")))

    def test_dry_run_does_not_write(self):
        idx, _ = _make_source(self.root, _make_pack())
        info = langpacks.install_pack("es", index_url=idx, dry_run=True)
        self.assertTrue(info["dry_run"])
        self.assertFalse(os.path.exists(
            os.path.join(self.root, "langpacks", "installed", "es.json")))

    def test_rejects_builtin_language_override(self):
        with self.assertRaises(langpacks.LangpackError):
            langpacks.install_pack("en", index_url="http://invalid")

    def test_rejects_newer_min_app(self):
        pack = _make_pack()
        pack["min_app"] = "999.0.0"
        idx, _ = _make_source(self.root, pack)
        with self.assertRaises(langpacks.LangpackError):
            langpacks.install_pack("es", index_url=idx)

    def test_remove_requires_installed(self):
        with self.assertRaises(langpacks.LangpackError):
            langpacks.remove_pack("es")

    def test_update_replaces_pack(self):
        idx, _ = _make_source(self.root, _make_pack(version="1.0.0"))
        langpacks.install_pack("es", index_url=idx)
        _make_source(self.root, _make_pack(
            version="1.1.0", messages={"语言包": "Paquete de idioma"}))
        preview = langpacks.update_packs(index_url=idx, dry_run=True)
        self.assertEqual(preview[0]["status"], "will_update")
        self.assertEqual(preview[0]["installed_version"], "1.0.0")
        result = langpacks.update_packs(index_url=idx)
        self.assertEqual(result[0]["status"], "updated")
        self.assertEqual(result[0]["version"], "1.1.0")
        i18n.invalidate_language("es")
        i18n.load_language("es")
        self.assertEqual(i18n.t("语言包"), "Paquete de idioma")


class CoreIntegrationTest(LangPackTestBase):
    def test_config_accepts_installed_pack(self):
        from core.config import Config

        idx, _ = _make_source(self.root, _make_pack())
        langpacks.install_pack("es", index_url=idx)
        cfg = Config(os.path.join(self.root, "config.json"))
        cfg.set_lang("es")
        self.assertEqual(cfg.get_lang(), "es")
        langpacks.remove_pack("es")
        self.assertNotEqual(cfg.get_lang(), "es")

    def test_normalize_locale_mapping(self):
        self.assertEqual(i18n._normalize("es-ES"), "es")
        self.assertEqual(i18n._normalize("pt_BR.UTF-8"), "pt_BR")
        self.assertEqual(i18n._normalize("pt-PT"), "pt_BR")
        self.assertEqual(i18n._normalize("de_DE"), "de")
        self.assertEqual(i18n._normalize("fr_FR"), "fr")

    def test_missing_pack_falls_back_to_english(self):
        self.assertNotIn("fr", i18n.available_languages())
        i18n.load_language("fr")
        self.assertEqual(i18n.current_language(), "en")

    def test_status_remote_lists_available(self):
        idx, _ = _make_source(self.root, _make_pack())
        data = langpacks.status(remote=True, index_url=idx)
        self.assertEqual([x["code"] for x in data["available"]], ["es"])
        self.assertFalse(data["available"][0]["installed"])


class LangPackCliTest(LangPackTestBase):
    def _run(self, argv):
        from cli_app import main as cli_main

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(argv)
        payload = json.loads(buf.getvalue())
        return rc, payload

    def test_cli_list_install_dry_run_and_remove(self):
        idx, pack_path = _make_source(self.root, _make_pack())
        with mock.patch.dict(os.environ, {"PHPVM_LANGPACK_INDEX": idx}):
            rc, payload = self._run(["langpack", "list", "--remote", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["command"], "langpack.list")
            self.assertEqual(payload["data"]["available"][0]["code"], "es")

            rc, payload = self._run(["langpack", "install", "es", "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(payload["data"]["dry_run"])
            self.assertFalse(os.path.exists(
                os.path.join(self.root, "langpacks", "installed", "es.json")))

            rc, payload = self._run(["langpack", "install", "es", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(payload["data"]["installed"])

            rc, payload = self._run(["langpack", "remove", "es", "--json"])
            self.assertEqual(rc, 1)
            self.assertFalse(payload["ok"])
            self.assertIn("--yes", payload["data"]["error"])

            rc, payload = self._run(["langpack", "remove", "es", "--yes", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(payload["data"]["removed"])
            self.assertFalse(os.path.exists(os.path.join(self.root, 'langpacks', 'installed', 'es.json')))


if __name__ == "__main__":
    unittest.main()
