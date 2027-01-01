"""可选 OpenAI 兼容 AI 适配器；默认关闭，仅显式调用且配置后联网。"""
import json
import os
import urllib.request
from urllib.parse import urlsplit

from ...i18n import t

MAX_RESPONSE = 1024 * 1024


def complete(prompt, settings):
    if not settings or not settings.get('enabled'):
        raise ValueError(t('AI 增强未启用，请在设置中启用并配置 endpoint 与 model'))
    endpoint = str(settings.get('endpoint') or '').strip()
    model = str(settings.get('model') or '').strip()
    if not endpoint or not model:
        raise ValueError(t('AI 增强缺少 endpoint 或 model'))
    try:
        parts = urlsplit(endpoint)
        if (parts.scheme not in ('http', 'https') or not parts.hostname
                or parts.username is not None or parts.password is not None):
            raise ValueError
    except ValueError:
        raise ValueError(t('AI endpoint 必须是有效的 HTTP(S) 地址')) from None
    try:
        timeout = float(settings.get('timeout') or 20)
    except (TypeError, ValueError):
        timeout = 20.0
    timeout = max(5.0, min(120.0, timeout))
    payload = {
        'model': model,
        'messages': [
            {'role': 'system',
             'content': t('你是本地 RSS 阅读助手。只依据提供的证据回答，不要编造；信息不足时明确说明。')},
            {'role': 'user', 'content': str(prompt or '')[:8000]},
        ],
        'temperature': 0.2,
        'stream': False,
    }
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    key = os.environ.get('PHPVM_RSS_AI_KEY', '').strip()
    if key:
        headers['Authorization'] = 'Bearer ' + key
    request = urllib.request.Request(
        endpoint, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers=headers, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except Exception:  # noqa: BLE001 - 不把包含凭据或内网的原始异常写入界面
        raise ValueError(t('AI 增强调用失败')) from None
    if len(raw) > MAX_RESPONSE:
        raise ValueError(t('AI 响应过大'))
    try:
        data = json.loads(raw.decode('utf-8'))
        content = data['choices'][0]['message']['content'].strip()
        if not content:
            raise ValueError
        return content[:8000]
    except Exception:
        raise ValueError(t('AI 返回格式无效')) from None
