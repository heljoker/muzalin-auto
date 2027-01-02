"""Cloud routing for the private production queue. Never shell out to a Mac."""
import base64
from copy import deepcopy
import json
import re
from urllib.parse import urlsplit

import art_bridge as art
import llm


class EditorRejected(ValueError):
    """Local validation feedback, safe to display to the operator."""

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


def _opening_source(opening, facts, topic, article=None):
    """Match the same quantity and unit in a claim and its short source excerpt."""
    from pipeline import _QUANTITY_PATTERN, _quantity_value

    def measured(text, match):
        value = _quantity_value(match.group())
        if value is None or value[1]:  # Percent is already part of the parsed quantity.
            return value
        tail = text[match.end():].lstrip()
        unit = re.match(r'(?:degrees?\s+|°\s*)(Celsius|Fahrenheit|[CF])\b', tail, re.I)
        if unit:
            return value, '°' + unit[1][0].upper()
        # Preserve SI case (mW vs MW), and require the same counted object.
        token = re.match(r'[\w°µ/²³]+', tail)
        return value, token[0] if token else ''

    opening = opening.strip()
    start = _QUANTITY_PATTERN.match(opening)
    expected = measured(opening, start) if start else None

    def supports(text):
        return any(measured(text, m) == expected and not text[:m.start()].rstrip().endswith(('-', '−'))
                   for m in _QUANTITY_PATTERN.finditer(text))

    if expected is not None:
        for item in facts:
            excerpt = item.get('excerpt')
            if not isinstance(excerpt, str) or not 8 <= len(excerpt.strip()) <= 240 or len(excerpt.split()) > 25:
                continue
            if article is not None and (item['url'] != topic['source_url'] or excerpt not in article):
                continue
            if supports(item['claim']) and supports(excerpt):
                return dict(source=item['url'], quantity=start.group(), excerpt=excerpt)
    raise ValueError('HOOK_EVIDENCE: укажите число и единицу хука в claim и дословной цитате excerpt из источника')


def validate(req, answer, cfg):
    import editorial
    import pipeline
    import long_form
    if not isinstance(answer, dict):
        raise ValueError('Ответ редактора должен быть объектом JSON')
    errors = []
    try:
        proof(answer, req['route'], 'ChatGPT')
    except ValueError as error:
        errors.append(str(error))
    if answer.get('request_digest') != art.digest(req):
        errors.append('request_digest: ответ относится к другой версии заявки')
    if answer.get('fact_checked') is not True:
        errors.append('fact_checked: нет проверки фактов для этой версии')
    data = deepcopy(answer.get('draft'))
    short = req['kind'] == 'short'
    if not isinstance(data, dict) or len(art.canonical(data)) > 48000:
        errors.append('Неверный размер сценария')
    elif ('chapters' if short else 'scenes') in data:
        errors.append('Смешаны два формата')
    elif short:
        errors.extend(pipeline._edited_script_validation_errors(data, cfg['short'], cfg.get('tts_rate')))
    elif not long_form.valid_edit(data):
        errors.append('Нарушена структура глав')
    if errors:
        raise ValueError('; '.join(errors))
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
        if not isinstance(item, dict) or not isinstance(item.get('url'), str):
            raise ValueError('Недопустимый источник')
        claim, url = item['claim'], item['url']
        parsed = urlsplit(url)
        if (not isinstance(claim,str) or not 5 <= len(claim.strip()) <= 280 or
                parsed.scheme != 'https' or not parsed.hostname or parsed.username or
                len(url) > 600 or any(c.isspace() for c in url)):
            raise ValueError('Недопустимый источник')
        notes.append(claim + ' — ' + url)
    topic = req['topic']
    article = None
    if topic.get('kind') == 'news':
        ctx = pipeline.news_context(topic)
        pipeline._record_opening_evidence(data, topic, ctx)
        article = json.loads(ctx[0].split('\n', 1)[1])['article_text']
        if topic['source_url'] not in data['description']:
            data['description'] += '\n\nSource: ' + topic['source_url']
        notes.extend(editorial.review(data, topic, ctx, cfg, generated=True))
    if cfg.get('editor_quantity_evidence') is True:
        data['opening_evidence'] = _opening_source(lines[0]['narration'], facts, topic, article)
    data['review_notes'] = ['ChatGPT · проверка фактов и редактура', *notes]
    if len(art.canonical(data)) > 44000:
        raise ValueError('Сократите редакторские заметки перед отправкой в worker')
    return data


def manual_result(req, answer, reason):
    data = answer.get('draft') if isinstance(answer, dict) and answer.get('request_digest') == art.digest(req) else None
    if not isinstance(data, dict):
        data = req.get('draft')
    if isinstance(data, dict):
        # Human-readable JSON retains all fields for manual correction.
        data = json.dumps(data, ensure_ascii=False, indent=2)
    if not isinstance(data, str) or not data.strip():
        data = '[ПУСТОЙ ШАБЛОН — ИИ НЕ ВЕРНУЛ СЦЕНАРИЙ]\nНазвание:\nПервый хук:\nОсновной текст:\nВторой хук:\nВопрос и CTA:'
    return dict(manual_script=data, manual_script_error=reason[:1200])


def exchange(bridge, req, cfg, *, expired=False):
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
        if expired:
            return manual_result(req, None, 'Редактор не ответил в отведённое время.')
        if cfg.get('studio_event_branch'):
            bridge.notify('editor', key)
        return None
    try:
        draft = validate(req, answer, cfg)
    except (ValueError, KeyError, TypeError, AttributeError, llm.DraftRejected) as error:
        # A rejected answer may be repaired once per content revision. No script in commit logs.
        revision = art.digest(answer)
        name = 'reject-' + revision + '.json'
        reason = str(error)[:1200] if isinstance(error, (ValueError, llm.DraftRejected)) else 'Некорректная схема ответа редактора'
        if read(name) is None:
            notice = dict(reason=reason)
            bridge._call(root+name, art.CONTROL_BYTES, method='PUT', payload={
                'message': 'Smart editor ' + key, 'content': base64.b64encode(art.canonical(notice)).decode()})
        if expired:
            return manual_result(req, answer, reason + '; превышено время ожидания редактора.')
        if cfg.get('studio_event_branch'):
            try:
                # repair() is idempotent and can recover a failed notification.
                bridge.repair('editor', key, revision, 'EDITOR_REJECTED')
            except art.BridgeError as exc:
                if str(exc) != 'REPAIR_LIMIT':
                    raise
                return manual_result(req, answer, reason)
        rejected = EditorRejected(reason)
        art.bind_rejected_response(rejected, key, answer)
        raise rejected from None
    except RuntimeError:
        if expired:
            return manual_result(req, answer, 'Не удалось проверить источник в отведённое время.')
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
    recovery = job.get('visual_recovery') is True
    if recovery and (job.get('kind') != 'short' or mode not in ('voice', 'render')
                     or job.get('art_receipt') or job.get('art_epoch')):
        raise ValueError('Recovery допустим только для Shorts без принятого каталога')
    if not enabled(cfg):
        return None
    if not art.enabled(cfg):
        raise ValueError('Требуется приватная очередь производства')
    plan = route(stage, job['kind'])
    if (mode == 'voice' or recovery) and not reviewed(job):
        raise ValueError('ChatGPT не проверил эту редакцию')
    if mode == 'render' and not recovery and job.get('editor_receipt'):
        if not reviewed(job) or (job.get('art_request') or {}).get('motion_version',0) < 4:
            raise ValueError('Задание не соответствует проверенным материалам')
        receipt = job.get('art_receipt') or {}
        for role in ('layers','quality'):
            proof(receipt.get(role), route(role,job['kind']), 'Codex')
    return plan
