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


def _ports(config):
    if config is not None and hasattr(config, 'ports'):
        return dict(config.ports)
    path = Path(default_config_path())
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(raw, dict) and isinstance(raw.get('ports'), dict):
            return {str(k): int(v) for k, v in raw['ports'].items()}
    except (OSError, ValueError, TypeError):
        pass
    return dict(DEFAULT_PORTS)


def local_context(config=None):
    """返回已安装/已配置 PHP 版本；绝不判断运行状态，避免误报影响结论。"""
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
    return {'php_versions': versions}


def match_event(event, context):
    """仅把同 major.minor 系列的 PHP 事件标记为环境相关。"""
    if not context or not event:
        return []
    software = str(event.get('software') or '').strip().lower()
    version = str(event.get('version') or '').strip()
    if software != 'php' or not version:
        return []
    match = re.match(r'(\d+)(?:\.(\d+))?', version)
    if not match:
        return []
    major = match.group(1)
    minor = match.group(2)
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
    return exact or broad
