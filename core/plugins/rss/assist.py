"""本地可解释简报、证据问答与自然语言条件解析；不访问网络。"""
import re
from datetime import datetime
from . import engine
from ...i18n import t

_NUM = {'一': 1, '两': 2, '二': 2, '三': 3, '四': 4, '五': 5,
        '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}


def _tokens(text):
    words = re.findall(r'[a-z0-9_]{2,}', text.lower())
    words += re.findall(r'[\u4e00-\u9fff]{2,}', text)
    # 中文连续串切成 2-gram，便于在证据片段里匹配关键词。
    grams = []
    for chunk in re.findall(r'[\u4e00-\u9fff]{2,}', text):
        grams.extend(chunk[i:i + 2] for i in range(len(chunk) - 1))
    return list(dict.fromkeys(words + grams))


def local_brief(state, question='', now=None):
    evidence = state.get('evidence') or []
    software = state.get('software') or ''
    version = state.get('version') or ''
    stage = state.get('stage') or ''
    title = state.get('title') or ''
    sources, seen = [], set()
    for item in evidence:
        name = item.get('feed_title') or item.get('feed_url') or ''
        if name and name not in seen:
            seen.add(name)
            sources.append({'name': name, 'official': bool(item.get('official')),
                            'url': item.get('feed_url') or ''})
    if software and version:
        summary = t('{title}：{stage}，{sources} 个来源共 {articles} 篇报道。',
                    title=title, stage=engine.stage_label(stage) if stage else t('未知'),
                    sources=state.get('source_count', len(sources)),
                    articles=state.get('article_count', len(evidence)))
    else:
        summary = t('{title}：{sources} 个来源共 {articles} 篇报道。',
                    title=title, sources=state.get('source_count', len(sources)),
                    articles=state.get('article_count', len(evidence)))
    points = []
    if version:
        points.append(t('当前版本：{version}', version=version))
    if stage:
        points.append(t('当前阶段：{stage}', stage=engine.stage_label(stage)))
    if state.get('official_confirmed'):
        points.append(t('已有官方或项目来源确认'))
    if state.get('revisions'):
        points.append(t('原文修订次数：{n}', n=state['revisions']))
    for item in sorted(evidence, key=lambda e: e.get('published', 0), reverse=True)[:3]:
        points.append(f"{item.get('title', '')} — {item.get('feed_title', '')}")
    differences = []
    versions = sorted({str(e.get('version')) for e in evidence if e.get('version')})
    if len(versions) > 1:
        differences.append(t('不同来源提到版本：{values}', values=' / '.join(versions)))
    stages = sorted({str(e.get('stage')) for e in evidence if e.get('stage')})
    if len(stages) > 1:
        differences.append(t('不同来源处于不同阶段：{values}',
                             values=' / '.join(engine.stage_label(s) for s in stages)))
    answer = ''
    query = str(question or '').strip()
    if query:
        tokens = _tokens(query)
        scored = []
        for item in evidence:
            text = ' '.join(str(item.get(k) or '') for k in ('title', 'snippet', 'feed_title')).lower()
            score = sum(1 for token in tokens if token in text)
            if score:
                scored.append((score, item))
        if scored:
            best = sorted(scored, key=lambda pair: (pair[0], pair[1].get('published', 0)),
                          reverse=True)[:2]
            answer = '\n'.join(
                f"{item.get('title', '')} — {item.get('feed_title', '')}: "
                f"{item.get('snippet', '')}".strip() for _, item in best)
        else:
            answer = t('本地证据中没有找到与该问题直接相关的内容。')
    return {'summary': summary, 'key_points': points, 'answer': answer,
            'sources': sources, 'differences': differences}


def ai_prompt(brief, state, question=''):
    lines = [f"Event: {state.get('title', '')}",
             f"Version: {state.get('version', '')}",
             f"Stage: {state.get('stage', '')}",
             f"Summary: {brief.get('summary', '')}"]
    if brief.get('differences'):
        lines.append('Differences: ' + '; '.join(brief['differences']))
    lines.append('Evidence:')
    for item in (state.get('evidence') or [])[:8]:
        lines.append(f"- [{item.get('feed_title', '')}] {item.get('title', '')}: "
                     f"{item.get('snippet', '')}")
    if question:
        lines.append('Question: ' + str(question).strip())
    else:
        lines.append('Task: produce a short factual brief using only the evidence above.')
    return '\n'.join(lines)[:8000]


def parse_watch_text(text, now=None):
    raw = str(text or '').strip()
    lower = raw.lower()
    if not raw:
        raise ValueError(t('请输入追踪条件描述'))
    now = int(__import__('time').time()) if now is None else int(now)
    version = re.search(r'(?:版本|version|达到|至少|>=)\s*v?(\d+(?:\.\d+){0,2})', lower)
    if version and any(key in lower for key in ('版本', 'version', '达到', '至少', '>=')):
        return 'version_gte', version.group(1)
    if re.search(r'正式版|stable release|stable version|正式发布', lower):
        return 'stable_release', ''
    if re.search(r'修订|revision|改版|更正', lower):
        return 'new_revision', ''
    if re.search(r'实质变化|material change|重要变化', lower):
        return 'material_change', ''
    if re.search(r'确认|confirmed|confirm', lower):
        domain = re.search(r'([a-z0-9-]+(?:\.[a-z0-9-]+)+)', lower)
        return 'source_confirmed', domain.group(1) if domain else ''
    date = re.search(r'(\d{4}-\d{2}-\d{2})', raw)
    if date and re.search(r'提醒|再看|remind|later', lower):
        try:
            return 'remind_at', str(int(datetime.fromisoformat(date.group(1)).timestamp()))
        except ValueError:
            raise ValueError(t('提醒时间格式无效')) from None
    days = re.search(r'(\d+|一|两|二|三|四|五|六|七|八|九|十)\s*(天|日|周|星期|days?|weeks?)', lower)
    if days and re.search(r'后|提醒|再看|remind|later', lower):
        number = int(days.group(1)) if days.group(1).isdigit() else _NUM.get(days.group(1), 0)
        unit = days.group(2)
        count = number * (7 if unit in ('周', '星期') or 'week' in unit else 1)
        if count > 0:
            return 'remind_at', str(now + count * 86400)
    if re.search(r'明天|tomorrow', lower):
        return 'remind_at', str(now + 86400)
    raise ValueError(t('无法识别追踪条件，请使用结构化条件或更明确的说法'))
