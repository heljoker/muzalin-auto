# Подбор тем и интерфейс множественного выбора. Состояние сохраняет poll.py.
import datetime
import time
import uuid

import llm
import news
import prompts
import tg
import trends
from common import NL


def _topics_ok(data):
    items = data.get('topics') if isinstance(data, dict) else data
    return (isinstance(items, list) and len(items) >= 1 and
            all(isinstance(t, dict) and t.get('title') and t.get('angle') for t in items))


def _gather_trends(cfg):
    try:
        cat = cfg.get('trend_category') or None
        items = trends.fetch_trending(cfg['regions'], category=cat)
        if not items and cat:
            items = trends.fetch_trending(cfg['regions'])
        return trends.format_for_prompt(items) or 'none available'
    except Exception as e:
        from common import log
        log('Тренды недоступны:', repr(e)[:200])
        return 'none available'


def _gather_news(cfg):
    try:
        return news.fetch_news(cfg.get('news_feeds') or [], cfg.get('news_max_age_hours', 96))[:40]
    except Exception as e:
        from common import log
        log('Новости недоступны:', repr(e)[:200])
        return []


def _attach_source(topic, items):
    sid = topic.get('source_id')
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        sid = 0
    if 1 <= sid <= len(items):
        it = items[sid - 1]
        topic.update({'kind': 'news', 'source_url': it['link'], 'source_title': it['title'],
                      'source_summary': it['summary']})
    topic.pop('source_id', None)
    return topic


def offer_topics(kind, cfg, state):
    if state.get('current') or state.get('queue') or state.get('proposal'):
        tg.send('Сначала завершите текущую очередь. Новые темы пока не создаю.')
        return False
    items = _gather_news(cfg)
    seen = state.get('history', [])[-40:] + state.get('offered', [])[-30:]
    prompt = prompts.TOPICS.format(
        channel=cfg['channel_name'], niche=cfg['niche'],
        format_block=prompts.FORMAT_LONG if kind == 'long' else prompts.FORMAT_SHORT,
        trending=_gather_trends(cfg), news=news.format_for_prompt(items) or 'none available',
        history=NL.join(seen) or 'none yet')
    data = llm.ask_json(prompt, cfg, check=_topics_ok)
    raw = data['topics'] if isinstance(data, dict) else data
    topics = [_attach_source(t, items) for t in raw[:5]]
    proposal_id = uuid.uuid4().hex[:12]
    state['proposal'] = {'id': proposal_id, 'kind': kind, 'topics': topics, 'selected': [], 'created': time.time()}
    state['offered'] = (state.get('offered', []) + [t['title'] for t in topics])[-60:]
    lines = ['Выберите одну или несколько тем. Каждая выбранная тема станет отдельным роликом:', '']
    for i, topic in enumerate(topics):
        mark = ' [новинка]' if topic.get('kind') == 'news' else ''
        lines.append('%d. %s%s\n   %s' % (i + 1, topic['title'], mark, topic['angle']))
    buttons = [[{'text': '☐ ' + str(i + 1) + '. ' + t['title'][:38], 'callback_data': 'toggle:%s:%d' % (proposal_id, i)}]
               for i, t in enumerate(topics)]
    buttons += [[{'text': 'Создать выбранные ролики', 'callback_data': 'queue:' + proposal_id}],
                [{'text': 'Отменить выбор', 'callback_data': 'skip:' + proposal_id}]]
    tg.send(NL.join(lines), buttons)
    return True


def scheduled_kind(cfg, state, now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    s = cfg.get('schedule') or {}
    due = now.replace(hour=int(s.get('topics_hour_utc', 3)), minute=int(s.get('topics_minute_utc', 0)),
                      second=0, microsecond=0)
    if now < due or (now - due).total_seconds() > float(s.get('catchup_hours', 8)) * 3600:
        return None
    if state.get('sched_done') == now.date().isoformat():
        return None
    return 'long' if now.weekday() in (s.get('long_weekdays') or []) else 'short'


def run_scheduled(cfg, state, kind):
    state['sched_done'] = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if state.get('current') or state.get('queue') or state.get('proposal'):
        tg.send('Напоминание: сначала завершите текущий ролик или очередь. Новые темы не отправляю.')
        return False
    return offer_topics(kind, cfg, state)
