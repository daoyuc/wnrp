"""只解析本地 OPML 中的订阅地址；不解析外部实体，不跟随 include。"""
import os
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat

from ...file_backup import set_secret_permissions
from ...i18n import t
from .fetcher import normalize_url

_MAX_SIZE = 4 * 1024 * 1024


def load(path):
    with Path(path).open('rb') as src:
        data = src.read(_MAX_SIZE + 1)
    if len(data) > _MAX_SIZE:
        raise ValueError('OPML exceeds 4 MiB')
    rows = []
    skipped = 0
    stack = []
    groups = []
    has_body = False

    def reject_dtd(*_):
        raise ValueError('OPML DTD not allowed')

    def start(name, attrs):
        nonlocal skipped, has_body
        name = name.lower()
        if not stack and name != 'opml':
            raise ValueError('Expected OPML')
        if len(stack) >= 64:
            raise ValueError('OPML nesting limit exceeded')
        stack.append(name)
        if stack == ['opml', 'body']:
            has_body = True
        if stack[:2] != ['opml', 'body'] or name != 'outline':
            return
        fields = {k.lower(): v.strip() for k, v in attrs.items()}
        label = (fields.get('title') or fields.get('text', ''))[:512]
        if 'xmlurl' not in fields:
            groups.append(label)
            return
        groups.append('')
        try:
            url = normalize_url(fields['xmlurl'])
        except ValueError:
            skipped += 1
        else:
            group = ' / '.join(filter(None, groups))
            if len(group) > 1024 or len(rows) >= 10000:
                raise ValueError('OPML group or subscription limit exceeded')
            rows.append((url, label, group))

    def end(_name):
        if stack[:2] == ['opml', 'body'] and stack[-1] == 'outline':
            groups.pop()
        stack.pop()

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = reject_dtd
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise ValueError(f'Invalid OPML: {exc}') from exc
    if not has_body:
        raise ValueError('Missing OPML body')
    return rows, skipped


def export(path, feeds, dry_run):
    target = Path(path)
    if target.suffix.lower() != '.opml' or not target.parent.is_dir():
        raise ValueError(t('请选择新的 .opml 文件，不覆盖已有文件。'))
    if os.path.lexists(target):
        raise FileExistsError(t('请选择新的 .opml 文件，不覆盖已有文件。'))
    root = ET.Element('opml', version='2.0')
    ET.SubElement(ET.SubElement(root, 'head'), 'title').text = 'Signal RSS'
    body = ET.SubElement(root, 'body')
    folders = {'': body}
    for feed in feeds:
        group = feed['group_name']
        if group not in folders:
            folders[group] = ET.SubElement(body, 'outline', text=group)
        ET.SubElement(folders[group], 'outline', type='rss', text=feed['title'],
                      title=feed['title'], xmlUrl=feed['url'])
    data = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    ET.fromstring(data)  # 写入前验证 XML，包括用户自定义标题里的非法字符
    if not dry_run:
        with target.open('xb') as dest:
            set_secret_permissions(str(target))
            dest.write(data)
    return {'count': len(feeds), 'path': str(target), 'dry_run': dry_run}
