# -*- coding: utf-8 -*-
"""站点配置渲染：文档根必须落成 nginx 正斜杠路径。

Windows 调用方可能直接传 os.path.join 的结果（`C:\\wnrp\\www\\app`）；
若原样写进配置，nginx 会把 `\\w` / `\\a` 当转义解析，站点直接打不开
（F9 Adminer 曾因此生成坏配置）。
"""
import unittest

from core.site_templates import TEMPLATE_MAP, TEMPLATES, render_config

WIN_PATH = r"C:\wnrp\www\app\public"

EXPECTED_KEYS = (
    "laravel", "wordpress", "thinkphp", "php", "static", "spa",
    "symfony", "codeigniter", "yii", "drupal", "hyperf", "slim",
    "typecho", "zblogphp", "emlog",
)
PHP_KEYS = (
    "laravel", "wordpress", "thinkphp", "php",
    "symfony", "codeigniter", "yii", "drupal", "slim",
    "typecho", "zblogphp", "emlog",
)
NO_PHP_KEYS = ("static", "spa", "hyperf")
ROOT_SUFFIX = {
    "laravel": "/public",
    "thinkphp": "/public",
    "symfony": "/public",
    "codeigniter": "/public",
    "slim": "/public",
    "yii": "/web",
    "drupal": "/web",
}


class RenderConfigPathTest(unittest.TestCase):
    def test_expected_template_keys_and_order(self):
        self.assertEqual([t["key"] for t in TEMPLATES], list(EXPECTED_KEYS))
        self.assertEqual(list(TEMPLATE_MAP), list(EXPECTED_KEYS))

    def test_php_and_root_suffix_flags(self):
        for key in PHP_KEYS:
            with self.subTest(template=key):
                self.assertTrue(TEMPLATE_MAP[key]["needs_php"], key)
        for key in NO_PHP_KEYS:
            with self.subTest(template=key):
                self.assertFalse(TEMPLATE_MAP[key]["needs_php"], key)
        for key, suffix in ROOT_SUFFIX.items():
            with self.subTest(template=key):
                self.assertEqual(TEMPLATE_MAP[key]["root_suffix"], suffix)
        for key in ("wordpress", "php", "static", "spa", "hyperf",
                    "typecho", "zblogphp", "emlog"):
            with self.subTest(template=key):
                self.assertEqual(TEMPLATE_MAP[key]["root_suffix"], "")

    def test_windows_docroot_normalized_for_every_template(self):
        for key in TEMPLATE_MAP:
            with self.subTest(template=key):
                text = render_config(key, server_name="app.test",
                                     docroot=WIN_PATH, port=9085)
                # 只查 root 指令行：nginx 配置里的 location 正则（\.php$）本就含反斜杠
                roots = [ln for ln in text.splitlines() if ln.strip().startswith("root ")]
                self.assertTrue(roots, "模板 %s 应生成 root 指令" % key)
                for line in roots:
                    self.assertNotIn("\\", line, "root 指令不应带反斜杠：%s" % line)
                self.assertIn('root "C:/wnrp/www/app/public"', text)

    def test_trailing_slash_stripped(self):
        text = render_config("php", server_name="app.test",
                             docroot="D:/www9/app/public/", port=9085)
        self.assertIn('root "D:/www9/app/public"', text)

    def test_placeholders_replaced(self):
        text = render_config("php", server_name="app.test other.test",
                             docroot="D:/www9/app/public", port=9085)
        self.assertNotIn("{{", text, "不应残留未替换的占位符")
        # 模板里 server_name 后是多个空格对齐，故用正则
        self.assertRegex(text, r"server_name\s+app\.test other\.test;")
        self.assertIn("fastcgi_pass 127.0.0.1:9085;", text)

    def test_every_template_renders_without_placeholders(self):
        for key in TEMPLATE_MAP:
            with self.subTest(template=key):
                text = render_config(key, server_name="app.test",
                                     docroot="D:/www9/app", port=9085)
                self.assertNotIn("{{", text, "模板 %s 不应残留占位符" % key)
                self.assertIn("listen       80;", text)

    def test_php_templates_include_fastcgi(self):
        for key in PHP_KEYS:
            with self.subTest(template=key):
                text = render_config(key, server_name="app.test",
                                     docroot="D:/www9/app", port=9085)
                self.assertIn("fastcgi_pass 127.0.0.1:9085;", text)
                self.assertIn("location ~ \\.php$", text)

    def test_hyperf_reverse_proxies_without_php_fpm(self):
        text = render_config("hyperf", server_name="app.test",
                             docroot="D:/www9/hyperf", port=None)
        self.assertIn("proxy_pass http://127.0.0.1:9501;", text)
        self.assertNotIn("fastcgi_pass", text)
        self.assertNotIn("{{php_block}}", text)


if __name__ == "__main__":
    unittest.main()
