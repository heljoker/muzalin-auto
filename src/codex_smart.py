"""Cloud routing for the private production queue. Never shell out to a Mac."""
import base64
from urllib.parse import urlsplit

import art_bridge as art

# Model names are requests. Only an external executor can report actual routing.
PROFILES = {
    'quick': ('gpt-6-luna', 'low'),
    'routine': ('gpt-6.2-sol', 'low'),
    'code': ('gpt-6.2-sol', 'medium'),
    'visual': ('gpt-6.1-terra', 'medium'),
    'hard': ('gpt-6.3-astra', 'medium'),
    'critical': ('gpt-6.3-astra', 'high'),
}


def route(stage, kind):
    profile = {
        'draft': 'routine', 'edit': 'hard', 'write': 'critical',
        'voice': 'quick', 'motion': 'critical' if kind == 'long' else 'hard',
        'layers': 'visual', 'render': 'code', 'quality': 'visual', 'mix': 'quick',
    }[stage]
    model, effort = PROFILES[profile]
    return dict(stage=stage, profile=profile, requested=model, effort=effort)


def enabled(cfg):
    return cfg.get('codex_smart') is True


def request(job):
    raw = job.get('manual_script', '')
    draft = job.get('draft') or ('' if raw.startswith('[ПУСТОЙ ШАБЛОН') else raw)
    topic = {k: job['topic'][k] for k in ('kind', 'title', 'angle', 'source_url',
             'source_title', 'source_date', 'source_summary', 'visual_idea') if k in job['topic']}
    return dict(version=1, job_id=job['id'], revision=job['script_revision'],
                kind=job['kind'], topic=topic, draft=draft,
                route=route('edit' if draft else 'write', job['kind']))


def proof(answer, expected, actor):
    if (not isinstance(answer, dict) or answer.get('approved') is not True
            or answer.get('actor') != actor or answer.get('route') != expected
            or answer.get('model') != expected['requested']):
        raise ValueError('Ответ не соответствует назначенной роли или профилю')


def validate(req, answer, cfg):
    import editorial
    import pipeline
    import long_form
    proof(answer, req['route'], 'ChatGPT')
    if answer.get('request_digest') != art.digest(req) or answer.get('fact_checked') is not True:
        raise ValueError('Нет проверки фактов для этой версии')
    data = answer['draft']
    if not isinstance(data, dict) or len(art.canonical(data)) > 48000:
        raise ValueError('Неверный размер сценария')
    short = req['kind'] == 'short'
    if ('chapters' if short else 'scenes') in data:
        raise ValueError('Смешаны два формата')
    if short:
        errors = pipeline._edited_script_validation_errors(data, cfg['short'], cfg.get('tts_rate'))
        if errors:
            raise ValueError('; '.join(errors))
    elif not long_form.valid_edit(data):
        raise ValueError('Нарушена структура глав')
    lines = editorial.scenes(data)
    if not pipeline._script_roles_ok(lines) or len({s['narration'].strip().casefold() for s in lines}) != len(lines):
        raise ValueError('Проверьте роли и повторы')
    if not short:
        count = lambda seq: sum(len(s['narration'].split()) for s in seq)
        total = count(lines)
        pos = next(i for i,s in enumerate(lines) if s['role'] == 'mid_hook')
        if not 900 <= total <= 1650 or not .45 <= count(lines[:pos])/total <= .55:
            raise ValueError('Проверьте объём Long и середину')
    facts = answer.get('evidence')
    if not isinstance(facts, list) or not facts or len(facts) > 60:
        raise ValueError('Нет подтверждений')
    notes = []
    for item in facts:
        claim, url = item['claim'], item['url']
        parsed = urlsplit(url)
        if (not isinstance(claim,str) or not 5 <= len(claim.strip()) <= 280 or
                parsed.scheme != 'https' or not parsed.hostname or parsed.username or
                len(url) > 600 or any(c.isspace() for c in url)):
            raise ValueError('Недопустимый источник')
        notes.append(claim + ' — ' + url)
    topic = req['topic']
    if topic.get('kind') == 'news':
        ctx = pipeline.news_context(topic)
        pipeline._record_opening_evidence(data, topic, ctx)
        if topic['source_url'] not in data['description']:
            data['description'] += '\n\nSource: ' + topic['source_url']
        notes.extend(editorial.review(data, topic, ctx, cfg, generated=True))
    data['review_notes'] = ['ChatGPT · проверка фактов и редактура', *notes]
    if len(art.canonical(data)) > 44000:
        raise ValueError('Сократите редакторские заметки перед отправкой в worker')
    return data


def exchange(bridge, req, cfg):
    key = art.digest(req)
    if bridge.cancelled(dict(job_id=req['job_id'], draft_id=key)):
        return None
    root = '/contents/editor/' + key + '/'
    def read(name):
        return bridge._json(root+name, limit=art.CONTROL_BYTES, raw=True, missing=True)
    old = read('request.json')
    if old is None:
        bridge._call(root+'request.json', art.CONTROL_BYTES, method='PUT', payload={
            'message': 'Smart editor ' + key, 'content': base64.b64encode(art.canonical(req)).decode()})
        old = read('request.json')
    if old != req:
        raise art.BridgeError('Конфликт редакций')
    answer = read('review.json')
    if answer is None:
        return None
    try:
        draft = validate(req, answer, cfg)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        # A rejected answer may be repaired once per content revision. No script in commit logs.
        name = 'reject-' + art.digest(answer) + '.json'
        if read(name) is None:
            notice = dict(reason=str(error)[:800] if isinstance(error,ValueError) else 'Invalid response schema')
            bridge._call(root+name, art.CONTROL_BYTES, method='PUT', payload={
                'message': 'Smart editor ' + key, 'content': base64.b64encode(art.canonical(notice)).decode()})
        raise
    return dict(draft=draft, fact_notes=draft['review_notes'][1:],
                editor_receipt=dict(key=key, model=answer['model'], route=req['route'],
                                    draft=art.digest(draft), revision=req['revision']))


def reviewed(job):
    receipt = job.get('editor_receipt') or {}
    return (bool(job.get('draft')) and receipt.get('revision') == job.get('script_revision')
            and receipt.get('draft') == art.digest(job['draft']))


def worker_plan(job, mode, cfg):
    """Select the bounded local execution path and enforce its upstream handoff."""
    stage = 'mix' if mode == 'render' and job.get('mix_run') else mode
    if not enabled(cfg):
        return None
    if not art.enabled(cfg):
        raise ValueError('Требуется приватная очередь производства')
    plan = route(stage, job['kind'])
    if mode == 'voice' and not reviewed(job):
        raise ValueError('ChatGPT не проверил эту редакцию')
    if mode == 'render' and job.get('editor_receipt'):
        if not reviewed(job) or (job.get('art_request') or {}).get('motion_version',0) < 4:
            raise ValueError('Задание не соответствует проверенным материалам')
        receipt = job.get('art_receipt') or {}
        for role in ('layers','quality'):
            proof(receipt.get(role), route(role,job['kind']), 'Codex')
    return plan
