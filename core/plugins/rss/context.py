"""只读本地环境上下文：不启动进程、不调用系统服务、不写配置。"""
import glob
import json
import os
import re
from pathlib import Path

from ...config import DEFAULT_PORTS, WNRP_ROOT, default_config_path


def _series(name):
    match = re.fullmatch(r'php(\d)(\d)?', name or '', re.I)
    if not match:
        return ''
    return f'{match.group(1)}.{match.group(2)}' if match.group(2) else match.group(1)


def _installed_names():
    names = set()
    for folder in glob.glob(os.path.join(WNRP_ROOT, 'php*')):
        base = os.path.basename(folder)
        if not os.path.isdir(folder):
            continue
        if any(os.path.isfile(os.path.join(folder, exe))
               for exe in ('php-cgi.exe', 'php-cgi', 'php.exe', 'php')):
            names.add(base)
    return names


def _raw_config(config):
    if config is not None and hasattr(config, 'get_setting'):
        try:
            settings = config.get_setting('plugin_settings', {})
            if isinstance(settings, dict):
                return {'ports': getattr(config, 'ports', {}), 'settings': {'plugin_settings': settings}}
        except Exception:  # noqa: BLE001 - 只读探测失败时回退文件
            pass
    path = Path(default_config_path())
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _ports(config):
    raw = _raw_config(config)
    ports = raw.get('ports')
    if isinstance(ports, dict) and ports:
        try:
            return {str(k): int(v) for k, v in ports.items()}
        except (TypeError, ValueError):
            pass
    return dict(DEFAULT_PORTS)


def _project_paths(config):
    raw = _raw_config(config)
    settings = raw.get('settings') if isinstance(raw.get('settings'), dict) else {}
    plugins = settings.get('plugin_settings') if isinstance(settings.get('plugin_settings'), dict) else {}
    rss = plugins.get('rss') if isinstance(plugins.get('rss'), dict) else {}
    paths = rss.get('projects') if isinstance(rss.get('projects'), list) else []
    return [str(p) for p in paths if isinstance(p, str) and p.strip()][:50]


def _projects(config):
    projects = []
    for raw_path in _project_paths(config):
        try:
            root = Path(raw_path).expanduser()
            manifest = root / 'composer.json'
            if not root.is_dir() or not manifest.is_file() or manifest.stat().st_size > 1024 * 1024:
                continue
            data = json.loads(manifest.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                continue
            names = set()
            for section in ('require', 'require-dev'):
                deps = data.get(section)
                if isinstance(deps, dict):
                    names.update(str(k).lower() for k in deps if isinstance(k, str) and '/' in k)
            if names:
                projects.append({'path': str(root), 'packages': sorted(names)[:500]})
        except (OSError, ValueError, TypeError):
            continue
    return projects


def ai_settings(config=None):
    defaults = {'enabled': False, 'endpoint': '', 'model': '', 'timeout': 20}
    raw = _raw_config(config)
    settings = raw.get('settings') if isinstance(raw.get('settings'), dict) else {}
    plugins = settings.get('plugin_settings') if isinstance(settings.get('plugin_settings'), dict) else {}
    rss = plugins.get('rss') if isinstance(plugins.get('rss'), dict) else {}
    ai = rss.get('ai') if isinstance(rss.get('ai'), dict) else {}
    out = dict(defaults)
    for key in defaults:
        if key in ai:
            out[key] = ai[key]
    return out


def local_context(config=None):
    """返回已安装/已配置 PHP 版本与授权项目依赖；绝不判断运行状态或写文件。"""
    installed = _installed_names()
    ports = _ports(config)
    names = sorted(installed | set(ports))
    versions = []
    for name in names:
        series = _series(name)
        if not series:
            continue
        versions.append({
            'name': name,
            'series': series,
            'port': ports.get(name),
            'installed': name in installed,
        })
    return {'php_versions': versions, 'projects': _projects(config)}


def match_event(event, context):
    """把同系列 PHP 版本和授权项目依赖标记为环境相关。"""
    if not context or not event:
        return []
    reasons = []
    software = str(event.get('software') or '').strip().lower()
    version = str(event.get('version') or '').strip()
    if software == 'php' and version:
        match = re.match(r'(\d+)(?:\.(\d+))?', version)
        if match:
            major, minor = match.group(1), match.group(2)
            exact, broad = [], []
            for item in context.get('php_versions', []):
                if not item.get('installed', False):
                    continue
                series = str(item.get('series') or '')
                if not series:
                    continue
                local = series.split('.')
                if local[0] != major:
                    continue
                if len(local) > 1:
                    if minor is not None and local[1] != minor:
                        continue
                    exact.append({
                        'code': 'local_php_series', 'series': series,
                        'name': item.get('name', ''),
                    })
                else:
                    broad.append({
                        'code': 'local_php_series', 'series': series,
                        'name': item.get('name', ''),
                    })
            reasons.extend(exact or broad)
    if software and software != 'php':
        normalized = software.replace(' ', '/')
        for project in context.get('projects', []):
            for package in project.get('packages', []):
                parts = str(package).lower().split('/')
                if len(parts) != 2:
                    continue
                if normalized in (package.lower(), parts[0], parts[1],
                                  f'{parts[0]}/{parts[1]}'):
                    reasons.append({
                        'code': 'project_dependency',
                        'package': package,
                        'project': project.get('path', ''),
                    })
                    break
    return reasons
