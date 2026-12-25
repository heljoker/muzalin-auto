# Подбор тем, семантическая защита от повторов и управление постоянным реестром.
import datetime
import difflib
import re
import time
import unicodedata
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


def _normalise(value):
    value = unicodedata.normalize('NFKD', str(value or '').casefold())
    value = ''.join(c for c in value if not unicodedata.combining(c))
    tokens = re.findall(r'[a-z0-9]+', value)
    tokens = ['wifi' if token in ('wi', 'fi') else token for token in tokens]
    tokens = [token[:-1] if len(token) > 5 and token.endswith('s') else token for token in tokens]
    return ' '.join(tokens)


def _registry(state):
    registry = state.setdefault('topic_registry', [])
    # Миграция старых завершённых тем: history — темы, по которым уже запускалась работа.
    legacy_used = list(state.get('history', []))
    current = state.get('current') or {}
    worker = state.get('worker') or {}
    current_started = current.get('generation_started') is not False or (
        worker.get('job_id') and worker.get('job_id') == current.get('id') and worker.get('run_id'))
    if current.get('topic') and current_started:
        legacy_used.append(current['topic'])
    for job in state.get('queue', []):
        if job.get('topic') and job.get('generation_started') is True:
            legacy_used.append(job['topic'])
    for job in state.get('legacy_jobs', []):
        # Новые задания, остановленные до своей очереди, ещё не считаются использованными.
        if job.get('topic') and job.get('generation_started') is not False:
            legacy_used.append(job['topic'])
    for value in legacy_used:
        topic = value if isinstance(value, dict) else {'title': str(value), 'angle': ''}
        key = _normalise(topic.get('title'))
        if not key:
            continue
        existing = next((x for x in registry if isinstance(x, dict) and _normalise(x.get('title')) == key), None)
        if existing:
            existing['status'] = 'used'
            if topic.get('angle') and not existing.get('angle'):
                existing['angle'] = str(topic['angle'])
            existing['updated'] = time.time()
        else:
            registry.append({'title': str(topic.get('title')), 'angle': str(topic.get('angle', '')),
                             'status': 'used', 'source': 'legacy_history', 'updated': time.time()})
    return registry


def set_topic_status(state, topic, status):
    if status not in ('used', 'deferred', 'rejected'):
        raise ValueError('Недопустимый статус темы: ' + str(status))
    registry = _registry(state)
    key = _normalise(topic.get('title'))
    for item in registry:
        if _normalise(item.get('title')) == key:
            item.update({'title': topic.get('title', item.get('title', '')),
                         'angle': topic.get('angle', item.get('angle', '')),
                         'status': status, 'updated': time.time()})
            return
    registry.append({'title': topic.get('title', ''), 'angle': topic.get('angle', ''),
                     'status': status, 'updated': time.time()})


def _is_fuzzy_duplicate(topic, blocked):
    candidate = _normalise(topic.get('title'))
    if not candidate:
        return True
    for item in blocked:
        old = _normalise(item.get('title') if isinstance(item, dict) else item)
        if not old:
            continue
        if candidate == old or difflib.SequenceMatcher(None, candidate, old).ratio() >= 0.78:
            return True
        a, b = set(candidate.split()), set(old.split())
        if len(a) >= 3 and len(b) >= 3 and len(a & b) / max(1, min(len(a), len(b))) >= 0.75:
            return True
    return False


def _semantic_duplicates(topics, blocked, cfg):
    if not topics or (len(topics) < 2 and not blocked):
        return set()
    # История хранится целиком. Для LLM-сверки разбиваем её на небольшие пакеты,
    # чтобы рост реестра не приводил к переполнению контекста.
    batches = [blocked[i:i + 60] for i in range(0, len(blocked), 60)] or [[]]
    duplicates = set()
    candidates = NL.join('%d. %s | %s' % (i, t.get('title', ''), t.get('angle', ''))
                         for i, t in enumerate(topics))
    for batch in batches:
        lines = []
        for i, item in enumerate(batch):
            title = item.get('title', '') if isinstance(item, dict) else str(item)
            angle = item.get('angle', '') if isinstance(item, dict) else ''
            lines.append('%d. %s | %s' % (i + 1, title, angle))
        prompt = (
            'You are a strict semantic duplicate detector for a technology video channel. '
            'For each candidate, decide whether it substantially repeats the same underlying subject, claim, '
            'device, technology, event, or explanatory angle as ANY item in the permanent blocked list. '
            'Different wording is still a duplicate. Also detect duplicates among candidates themselves; '
            'when two candidates repeat each other, mark the later candidate index. A broad category match alone is not enough; require the same core subject/angle. '
            'Return JSON only: {"duplicates":[candidate_index,...]}. If uncertain, classify as duplicate. '
            'BLOCKED USED/REJECTED TOPICS:\n' + (NL.join(lines) or 'none') + '\nCANDIDATES:\n' + candidates
        )
        def valid(data):
            return isinstance(data, dict) and isinstance(data.get('duplicates'), list) and all(
                isinstance(x, int) and 0 <= x < len(topics) for x in data['duplicates'])
        # Fail closed: an unavailable semantic guard blocks this offer rather than risking a repeat.
        result = llm.ask_json(prompt, cfg, temperature=0.0, max_tokens=1000, check=valid)
        duplicates.update(result['duplicates'])
    return duplicates


def _proposal_buttons(proposal):
    selected = set(proposal.get('selected', []))
    resolved = set(proposal.get('resolved', []))
    buttons = []
    for i, topic in enumerate(proposal['topics']):
        if i in resolved:
            continue
        buttons.append([{'text': ('☑ ' if i in selected else '☐ ') + str(i + 1) + '. ' + topic['title'][:38],
                         'callback_data': 'toggle:%s:%d' % (proposal['id'], i)}])
    n = len(selected)
    buttons += [[{'text': '⏳ Отложить выбранные (' + str(n) + ')', 'callback_data': 'defer:' + proposal['id']}],
                [{'text': '🚫 Отклонить выбранные (' + str(n) + ')', 'callback_data': 'reject:' + proposal['id']}],
                [{'text': '▶ Начать генерацию (' + str(n) + ')', 'callback_data': 'queue:' + proposal['id']}],
                [{'text': 'Отменить список', 'callback_data': 'skip:' + proposal['id']}]]
    return buttons


def offer_topics(kind, cfg, state):
    if state.get('current') or state.get('queue') or state.get('proposal'):
        tg.send('Сначала завершите текущую очередь. Новые темы пока не создаю.')
        return False
    items = _gather_news(cfg)
    registry = _registry(state)
    blocked = [x for x in registry if x.get('status') in ('used', 'rejected')]
    history_titles = [x.get('title', '') for x in blocked]
    prompt = prompts.TOPICS.format(
        channel=cfg['channel_name'], niche=cfg['niche'],
        format_block=prompts.FORMAT_LONG if kind == 'long' else prompts.FORMAT_SHORT,
        trending=_gather_trends(cfg), news=news.format_for_prompt(items) or 'none available',
        history=NL.join(history_titles[-60:]) or 'none yet')
    data = llm.ask_json(prompt, cfg, check=_topics_ok)
    raw = data['topics'] if isinstance(data, dict) else data
    topics = [_attach_source(t, items) for t in raw[:5]]
    # Exact/fuzzy checks first, semantic model check second. Never silently fall back to unchecked topics.
    fuzzy = [t for t in topics if not _is_fuzzy_duplicate(t, blocked)]
    semantic_dupes = _semantic_duplicates(fuzzy, blocked, cfg)
    filtered = [t for i, t in enumerate(fuzzy) if i not in semantic_dupes]
    # Also remove duplicates generated within this same batch.
    unique = []
    for topic in filtered:
        if not _is_fuzzy_duplicate(topic, unique):
            unique.append(topic)
    if not unique:
        tg.send('Новых тем без повторов не найдено. Запросите темы позже: история использованных и отклонённых тем сохранена.')
        return False
    proposal_id = uuid.uuid4().hex[:12]
    state['proposal'] = {'id': proposal_id, 'kind': kind, 'topics': unique, 'selected': [],
                         'resolved': [], 'created': time.time()}
    # Keep legacy offered list for backward compatibility, without truncation.
    state.setdefault('offered', []).extend(t['title'] for t in unique)
    lines = ['Выберите темы и отметьте действие для выбранных:', '']
    for i, topic in enumerate(unique):
        mark = ' [новость]' if topic.get('kind') == 'news' else ''
        lines.append('%d. %s%s\n   %s' % (i + 1, topic['title'], mark, topic['angle']))
    tg.send(NL.join(lines), _proposal_buttons(state['proposal']))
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
