# -*- coding: utf-8 -*-
"""常用 Web 应用 nginx vhost 模板库（供「新建站点」向导生成配置）。

每个模板是一份可直接落盘的 server 配置文本，内含占位 token：
  {{server_name}}   server_name（域名，可多个，空格分隔）
  {{docroot}}       文档根目录（nginx 正斜杠写法）
  {{port}}          FastCGI 端口（来自所选 PHP 版本）
  {{php_block}}     由渲染器按 needs_php 注入的 PHP 处理 location

渲染使用 token 替换而非 str.format —— nginx 配置本身含大量花括号，不会冲突。

fastcgi 参数直接内联（不依赖 include fastcgi_params），保证任意 nginx
布局下 nginx -t 均可通过，且不要求用户环境存在公共 fastcgi 片段。
"""
import re
import time

from . import site_quotas

# 模板中的 listen 80（HTTPS 变体会把它替换为 listen 443 ssl）
_RE_LISTEN80 = re.compile(r"^\s*listen\s+80\s*;.*$", re.M)

_PHP_LOCATION = r"""    location ~ \.php$ {
        try_files $uri =404;
        fastcgi_param  QUERY_STRING       $query_string;
        fastcgi_param  REQUEST_METHOD     $request_method;
        fastcgi_param  CONTENT_TYPE       $content_type;
        fastcgi_param  CONTENT_LENGTH     $content_length;
        fastcgi_param  SCRIPT_NAME        $fastcgi_script_name;
        fastcgi_param  REQUEST_URI        $request_uri;
        fastcgi_param  DOCUMENT_URI       $document_uri;
        fastcgi_param  DOCUMENT_ROOT      $document_root;
        fastcgi_param  SERVER_PROTOCOL    $server_protocol;
        fastcgi_param  REQUEST_SCHEME     $scheme;
        fastcgi_param  HTTPS              $https if_not_empty;
        fastcgi_param  GATEWAY_INTERFACE  CGI/1.1;
        fastcgi_param  SERVER_SOFTWARE    nginx/$nginx_version;
        fastcgi_param  REMOTE_ADDR        $remote_addr;
        fastcgi_param  REMOTE_PORT        $remote_port;
        fastcgi_param  SERVER_ADDR        $server_addr;
        fastcgi_param  SERVER_PORT        $server_port;
        fastcgi_param  SERVER_NAME        $server_name;
        fastcgi_param  REDIRECT_STATUS    200;
        fastcgi_param  SCRIPT_FILENAME    $document_root$fastcgi_script_name;
        fastcgi_index index.php;
{{php_value}}        fastcgi_pass {{fastcgi_pass}};
    }
"""


#: 模板目录（顺序即向导中的展示顺序）
TEMPLATES = [
    {
        "key": "laravel",
        "name": "Laravel",
        "summary": "Laravel 5.x ~ 12.x：root 指向 /public，支持前端控制器与静态资源长缓存，"
                   "并禁止访问 .env/.git 等点文件。",
        "hint": "项目目录请选择 Laravel 项目根（包含 artisan / public 的目录），工具会自动把文档根拼为 <项目>/public。",
        "needs_php": True,
        "root_suffix": "/public",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Laravel 前端控制器
    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    # 拦截点文件（.env / .git / .env.example 等），放行 /.well-known
    location ~ /\.(?!well-known).* {
        deny all;
    }

    # 编译产物 / 静态资源长缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public, immutable";
    }

{{php_block}}
}
""",
    },
    {
        "key": "wordpress",
        "name": "WordPress",
        "summary": "WordPress 固定链接伪静态（pretty permalink）、静态资源缓存、"
                   "并禁止 wp-content/uploads 目录被当成 PHP 执行（安全加固）。",
        "hint": "项目目录请选择 WordPress 安装目录（含 wp-config.php / wp-content 的目录），文档根即该目录。",
        "needs_php": True,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # WordPress 固定链接（伪静态）
    location / {
        try_files $uri $uri/ /index.php?$args;
    }

    # 安全加固：禁止直接访问 wp-config.php
    location ~* ^/wp-config\.php$ {
        deny all;
    }

    # 安全加固：uploads 下文件不作为 PHP 执行
    location ~* /wp-content/uploads/.*\.(php|php\d)$ {
        deny all;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "thinkphp",
        "name": "ThinkPHP",
        "summary": "ThinkPHP 5 / 6 / 8（入口在 public）：伪静态交给 index.php，支持 PATHINFO / 模块化 URL。",
        "hint": "项目目录请选择 ThinkPHP 项目根（含 public 的目录），工具自动把文档根拼为 <项目>/public。\n"
                "若为 ThinkPHP 3.x（入口在项目根），请改用「通用 PHP（无框架）」模板。",
        "needs_php": True,
        "root_suffix": "/public",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # ThinkPHP 入口伪静态：不存在的路径统一交给 index.php 解析
    location / {
        if (!-e $request_filename) {
            rewrite ^(.*)$ /index.php?s=$1 last;
        }
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 7d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "php",
        "name": "通用 PHP（无框架）",
        "summary": "无框架 / 自带路由的纯 PHP 站点：静态资源缓存 + 不存在路径回退 index.php。",
        "hint": "文档根即所选项目目录（不自动拼子目录）。适合 TP3、原生 PHP、以及入口就在项目根的老项目。",
        "needs_php": True,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php index.html index.htm;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # 前端控制器式入口：不存在路径回退 index.php
    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 7d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "static",
        "name": "静态站点",
        "summary": "纯静态站点 / 文档目录：不经过 PHP，未命中文件返回 404。",
        "hint": "无需选择 PHP 版本；文档根即所选目录。",
        "needs_php": False,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.html index.htm;
    charset utf-8;

    location / {
        try_files $uri $uri/ =404;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public";
    }
}
""",
    },
    {
        "key": "spa",
        "name": "前端 SPA（history 路由回退）",
        "summary": "Vue / React 等打包产物：未命中路由回退到 index.html，注释示例了 /api 反向代理写法。",
        "hint": "文档根请选择前端构建产物目录（dist / build / public，含 index.html）。",
        "needs_php": False,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.html;
    charset utf-8;

    # history 路由：非文件请求一律回退 index.html
    location / {
        try_files $uri $uri/ /index.html;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf|map)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public, immutable";
    }

    # 前后端分离：把 /api 代理到后端（按需取消注释并修改地址）
    # location /api/ {
    #     proxy_pass http://127.0.0.1:8000;
    #     proxy_set_header Host $host;
    #     proxy_set_header X-Real-IP $remote_addr;
    # }
}
""",
    },
    {
        "key": "symfony",
        "name": "Symfony",
        "summary": "Symfony 4.x ~ 7.x：root 指向 /public，前端控制器回退 index.php，"
                   "并禁止访问 .env/.git 等点文件。",
        "hint": "项目目录请选择 Symfony 项目根（包含 public/index.php 的目录），工具会自动把文档根拼为 <项目>/public。\n"
                "Symfony 2/3 入口在 web/，请改选 web 目录后改用「通用 PHP（无框架）」模板。",
        "needs_php": True,
        "root_suffix": "/public",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Symfony 前端控制器
    location / {
        try_files $uri /index.php$is_args$args;
    }

    # 拦截点文件（.env / .git 等），放行 /.well-known
    location ~ /\.(?!well-known).* {
        deny all;
    }

    # 编译产物 / 静态资源长缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public, immutable";
    }

{{php_block}}
}
""",
    },
    {
        "key": "codeigniter",
        "name": "CodeIgniter",
        "summary": "CodeIgniter 4：root 指向 /public，伪静态回退 index.php，并禁止访问点文件。",
        "hint": "项目目录请选择 CodeIgniter 4 项目根（包含 public 的目录），工具自动把文档根拼为 <项目>/public。\n"
                "若为 CodeIgniter 3（入口在项目根），请改用「通用 PHP（无框架）」模板。",
        "needs_php": True,
        "root_suffix": "/public",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php index.html index.htm;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # CodeIgniter 前端控制器
    location / {
        try_files $uri $uri/ /index.php$is_args$args;
    }

    # 拦截点文件（.env / .git / .htaccess 等），放行 /.well-known
    location ~ /\.(?!well-known).* {
        deny all;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 7d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "yii",
        "name": "Yii",
        "summary": "Yii 2 基础模板：root 指向 /web，伪静态回退 index.php，"
                   "并禁止 /assets 下的 PHP 被执行。",
        "hint": "项目目录请选择 Yii 2 基础模板的项目根（包含 web 的目录），工具自动把文档根拼为 <项目>/web。\n"
                "高级模板请直接选择 frontend/web 或 backend/web，并改用「通用 PHP（无框架）」模板。",
        "needs_php": True,
        "root_suffix": "/web",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Yii 前端控制器
    location / {
        try_files $uri $uri/ /index.php$is_args$args;
    }

    # 安全加固：assets 下文件不作为 PHP 执行
    location ~ ^/assets/.*\.php$ {
        deny all;
    }

    # 拦截点文件，放行 /.well-known
    location ~ /\.(?!well-known).* {
        deny all;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 7d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "drupal",
        "name": "Drupal",
        "summary": "Drupal 8+：干净 URL 回退 index.php；Composer 安装默认把文档根拼为 /web。",
        "hint": "Composer 安装请选择项目根（包含 web 的目录），工具自动把文档根拼为 <项目>/web。\n"
                "传统压缩包安装（入口在项目根）请改用「通用 PHP（无框架）」模板。",
        "needs_php": True,
        "root_suffix": "/web",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Drupal 干净 URL
    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    # 拦截点文件，放行 /.well-known
    location ~ /\.(?!well-known).* {
        deny all;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "hyperf",
        "name": "Hyperf",
        "summary": "Hyperf 协程框架：nginx 反代到本机 9501，不走 PHP-FPM。"
                   "需先启动 Hyperf 进程。",
        "hint": "文档根选 Hyperf 项目目录即可；请先在项目里执行 php bin/hyperf.php start（默认监听 9501）。\n"
                "本模板不选择 PHP-FPM 端口，请求全部反代到 127.0.0.1:9501。",
        "needs_php": False,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Hyperf HTTP 服务（默认 9501）；请先启动 php bin/hyperf.php start
    location / {
        proxy_pass http://127.0.0.1:9501;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
""",
    },
    {
        "key": "slim",
        "name": "Slim",
        "summary": "Slim 4：root 指向 /public，前端控制器回退 index.php。",
        "hint": "项目目录请选择 Slim 项目根（包含 public/index.php 的目录），工具会自动把文档根拼为 <项目>/public。",
        "needs_php": True,
        "root_suffix": "/public",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Slim 前端控制器
    location / {
        try_files $uri /index.php$is_args$args;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 7d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "typecho",
        "name": "Typecho",
        "summary": "Typecho 博客：伪静态回退 index.php，禁止直接下载 usr 下的数据库与备份，"
                   "并禁止 uploads 目录执行 PHP。",
        "hint": "项目目录请选择 Typecho 安装目录（含 index.php / usr 的目录），文档根即该目录。",
        "needs_php": True,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php index.html;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Typecho 永久链接：不存在的路径交给 index.php
    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    # 安全加固：禁止直接下载 SQLite 库与备份
    location ~ ^/usr/(.+\.db$|backups/) {
        deny all;
    }

    # 安全加固：uploads 下文件不作为 PHP 执行
    location ~* /usr/uploads/.*\.(php|php\d)$ {
        deny all;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "zblogphp",
        "name": "Z-BlogPHP",
        "summary": "Z-BlogPHP 博客：伪静态回退 index.php，并禁止 zb_users 上传/缓存目录执行 PHP。",
        "hint": "项目目录请选择 Z-BlogPHP 安装目录（含 index.php / zb_users 的目录），文档根即该目录。\n"
                "伪静态需在后台「插件 → 静态化选项」中开启。",
        "needs_php": True,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php index.html;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # Z-BlogPHP 伪静态
    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    # 安全加固：上传 / 缓存目录不作为 PHP 执行
    location ~* ^/zb_users/(upload|cache)/.*\.(php|php\d)$ {
        deny all;
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
    {
        "key": "emlog",
        "name": "emlog",
        "summary": "emlog 博客：不存在的路径 rewrite 到 index.php，静态资源缓存。",
        "hint": "项目目录请选择 emlog 安装目录（含 index.php 的目录），文档根即该目录。\n"
                "伪静态需在后台设置中开启。",
        "needs_php": True,
        "root_suffix": "",
        "body": r"""server {
    listen       80;
    server_name  {{server_name}};

    root "{{docroot}}";
    index index.php index.html index.htm;
    charset utf-8;
    client_max_body_size 50m;
    keepalive_timeout 65;

    # emlog 伪静态（官方 nginx 规则）
    location / {
        if (!-e $request_filename) {
            rewrite ^/(.*)$ /index.php last;
        }
    }

    # 静态资源缓存
    location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|webp|woff2?|eot|ttf)$ {
        expires 30d;
        access_log off;
        add_header Cache-Control "public";
    }

{{php_block}}
}
""",
    },
]

TEMPLATE_MAP: dict[str, dict] = {t["key"]: t for t in TEMPLATES}


def https_listen_block(ssl_cert: str, ssl_key: str) -> str:
    """HTTPS 的 listen 指令块（与模板默认的 ``listen 80`` 互换）。"""
    return (
        "    listen 443 ssl;\n"
        "    http2 on;\n"
        f"    ssl_certificate     {ssl_cert};\n"
        f"    ssl_certificate_key {ssl_key};\n"
    )


def apply_https(body: str, ssl_cert: str, ssl_key: str) -> str:
    """把 ``body`` 中第一处 ``listen 80`` 换成 HTTPS 指令块（其余结构原样保留）。

    供「新建站点」（渲染 HTTPS 变体）与「既有站点启用 HTTPS」共用：后者直接对
    已存在的 server 块调用，因此用户手改过的 location / 规则都会被保留。
    """
    if not (ssl_cert and ssl_key):
        return body
    out = _RE_LISTEN80.sub(https_listen_block(ssl_cert, ssl_key).rstrip("\n"),
                           body, count=1)
    if "listen 443" not in out:
        out = https_listen_block(ssl_cert, ssl_key) + out
    return out


_QUOTA_MARK = "phpvm 资源配额"
_QUOTA_END = "phpvm 配额结束"


def strip_quota(text: str) -> str:
    """移除此前注入的配额块与 PHP_VALUE 行（保留用户其它手工配置）。

    配额块有明确的起止标记，避免把后面同样四空格缩进的 ``listen`` / ``root``
    误当成配额指令删掉。
    """
    out: list[str] = []
    skipping = False
    for line in text.splitlines():
        if _QUOTA_MARK in line:
            skipping = True
            continue
        if skipping:
            if _QUOTA_END in line:
                skipping = False
            continue
        if re.match(r"^\s*fastcgi_param\s+PHP_VALUE\b", line):
            continue
        out.append(line)
    result = "\n".join(out) + ("\n" if text.endswith("\n") else "")
    return re.sub(r"\n{3,}", "\n\n", result)


def inject_quota(text: str, quota: dict, site_key: str) -> str:
    """就地注入 / 替换配额指令：先清旧块，再把新指令插到 server 块首。

    与 :func:`render_config` 共用，保证「建站时带配额」与「事后改配额」生成
    完全一致的指令块；就地改而非重渲染，避免覆盖用户手写的 location 规则。
    """
    body = strip_quota(text)
    directives = site_quotas.active_directives(quota or {}, site_key)
    if not directives:
        return body
    block = "    # " + _QUOTA_MARK + "（软限制；见 site quota 命令）\n" + "".join(
        f"    {name} {value};\n" for name, value in directives) \
        + "    # " + _QUOTA_END + "\n"
    match = re.search(r"(?m)^[ \t]*server[ \t]*\{[ \t]*$", body)
    if not match:
        return body
    return body[:match.end()] + "\n" + block.rstrip("\n") \
        + body[match.end():]


def fastcgi_pass_target(*, port: int | None = None, socket: str = "") -> str:
    """拼 nginx ``fastcgi_pass`` 目标：优先 unix socket，否则 TCP 端口。"""
    sock = (socket or "").strip()
    if sock:
        return sock if sock.startswith("unix:") else f"unix:{sock}"
    if port:
        return f"127.0.0.1:{int(port)}"
    return ""


def render_config(key: str, *, server_name: str, docroot: str,
                  port: int | None, ssl_cert: str = "", ssl_key: str = "",
                  quota: dict | None = None, site_key: str = "",
                  socket: str = "") -> str:
    """渲染完整 vhost 配置文件文本。

    server_name：已格式化的域名串（空格分隔，可含通配符）
    docroot    ：文档根；Windows 反斜杠会在此统一转正斜杠
                 （nginx 会把 ``\\w``/``\\a`` 当转义，写进配置就成坏路径）
    port       ：FastCGI TCP 端口（与 socket 二选一；PHP 模板必填其一）
    socket     ：PHP-FPM unix socket 路径（Linux 发行版常见）
    ssl_cert / ssl_key：非空时生成 HTTPS 变体（listen 443 ssl + 证书指令）
    quota / site_key：非空时把软限制指令（limit_rate / limit_req / limit_conn /
                 client_max_body_size / PHP_VALUE）注入 server 块与 php location
    """
    meta = TEMPLATE_MAP[key]
    body = meta["body"]
    if meta["needs_php"]:
        body = body.replace("{{php_block}}", _PHP_LOCATION)

    if ssl_cert and ssl_key:
        # 模板默认 listen 80 → 换成 443 ssl（保留模板其余结构）
        body = apply_https(body, ssl_cert, ssl_key)

    # 资源配额（软限制）——注入到 server 块首，php 层限制走 PHP_VALUE 占位
    body = inject_quota(body, quota or {}, site_key)
    php_value = site_quotas.php_value_directive(quota or {})
    body = body.replace("{{php_value}}", php_value)

    fcgi = fastcgi_pass_target(port=port, socket=socket)
    replacements = {
        "server_name": server_name.strip(),
        # 统一正斜杠：调用方可能直接传 os.path.join 的结果（Windows 下是反斜杠），
        # 不转换会生成 root "C:\wnrp\..." 这类被 nginx 当转义解析的坏配置
        "docroot": docroot.strip().replace("\\", "/").rstrip("/"),
        "port": str(port) if port else "",
        "fastcgi_pass": fcgi,
    }
    for token, value in replacements.items():
        body = body.replace("{{%s}}" % token, value)

    # 若 PHP 模板缺后端却仍残留占位（异常），给出显式注释便于发现
    if "{{port}}" in body:
        body = body.replace("{{port}}", "0  # 未选择 PHP 版本")
    if "{{fastcgi_pass}}" in body:
        body = body.replace("{{fastcgi_pass}}", "127.0.0.1:0  # 未选择 PHP 版本")
    if "{{php_value}}" in body:
        body = body.replace("{{php_value}}", "")
    stamp = time.strftime("%Y-%m-%d %H:%M")
    meta_name = meta["name"]
    return (
        "# ============================================================\n"
        f"# {meta_name} · 由 phpvm「新建站点」生成 · {stamp}\n"
        "# 可手动修改本文件；改后执行「配置检查(nginx -t)」并「平滑重载」。\n"
        "# ============================================================\n"
        + body
    )
