# Рассылка тем: по расписанию (из цикла poll.py), по кнопкам и вручную: python src/send_topics.py [short|long]
import datetime
import sys
import time

import llm
import news
import prompts
import tg
import trends
from common import NL, load_config, load_state, log, save_state

# Статусы, при которых уже что-то загружено или собирается: новые темы не шлём
BUSY = ('producing', 'await_approval', 'await_insert')
STALE_HOURS = 36

def is_busy(state):
    cur = state.get('current')
    return bool(cur and cur['status'] in BUSY and (time.time() - cur['created']) / 3600 < STALE_HOURS)

def _topics_ok(data):
    items = data.get('topics') if isinstance(data, dict) else data
    return (isinstance(items, list) and len(items) >= 1 and
            all(isinstance(t, dict) and t.get('title') and t.get('angle') for t in items))

def _gather_trends(cfg):
    # Тренды только как подсказка: любая ошибка не должна ломать рассылку
    try:
        cat = cfg.get('trend_category') or None
        items = trends.fetch_trending(cfg['regions'], category=cat)
        if not items and cat:
            items = trends.fetch_trending(cfg['regions'])
        return trends.format_for_prompt(items) or 'none available'
    except Exception as e:
        log('Тренды недоступны:', repr(e)[:200])
        return 'none available'

def _gather_news(cfg):
    try:
        items = news.fetch_news(cfg.get('news_feeds') or [], cfg.get('news_max_age_hours', 96))[:40]
    except Exception as e:
        log('Новости недоступны:', repr(e)[:200])
        items = []
    return items

def _attach_source(topic, items):
    # source_id -> статья-источник; без неё тема считается вечнозелёной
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
    # Возвращает True, если темы отправлены. Состояние сохраняет вызывающий код.
    cur = state.get('current')
    if cur and cur['status'] in BUSY:
        if is_busy(state):
            tg.send('Сейчас занято: прошлая задача ждёт вас (статус: ' + cur['status'] + ').' + NL +
                    'Завершите её кнопками или отправьте /reset, чтобы сбросить (приватное видео на YouTube при этом не удаляется).')
            return False
        tg.send('Прошлая задача висела больше %d часов и закрыта. Если по ней уже есть приватное видео, удалите его в YouTube Studio вручную.' % STALE_HOURS)

    items = _gather_news(cfg)
    seen = state['history'][-40:] + state.get('offered', [])[-30:]
    prompt = prompts.TOPICS.format(
        channel=cfg['channel_name'], niche=cfg['niche'],
        format_block=prompts.FORMAT_LONG if kind == 'long' else prompts.FORMAT_SHORT,
        trending=_gather_trends(cfg), news=news.format_for_prompt(items) or 'none available',
        history=NL.join(seen) or 'none yet')
    try:
        data = llm.ask_json(prompt, cfg, check=_topics_ok)
        topics = [_attach_source(t, items) for t in (data['topics'] if isinstance(data, dict) else data)[:3]]
    except Exception as e:
        tg.send('Не удалось получить темы от ИИ: ' + str(e)[:600])
        return False

    # В идентификатор входит время UTC: кнопки старой рассылки не спутаются с новой
    job_id = datetime.datetime.now(datetime.timezone.utc).strftime('%m%d%H%M') + '-' + kind
    state['current'] = {'id': job_id, 'kind': kind, 'status': 'await_topic', 'topics': topics, 'created': time.time()}
    state['offered'] = (state.get('offered', []) + [t['title'] for t in topics])[-60:]
    label = 'длинный ролик' if kind == 'long' else 'минутный ролик'
    lines = ['Темы (' + label + '):', '']
    for i, t in enumerate(topics):
        mark = ' [новинка]' if t.get('kind') == 'news' else ''
        lines.append(str(i + 1) + '. ' + t['title'] + mark + NL + '   ' + t['angle'])
    buttons = [[{'text': str(i + 1) + '. ' + t['title'][:45], 'callback_data': 't:' + job_id + ':' + str(i)}]
               for i, t in enumerate(topics)]
    buttons.append([{'text': 'Пропустить', 'callback_data': 's:' + job_id}])
    tg.send(NL.join(lines), buttons)
    return True

def scheduled_kind(cfg, state, now=None):
    # Какой формат пора предложить по расписанию (None, если сегодня уже отправляли или время не пришло)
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
    # Утренняя рассылка: если прошлая задача ещё ждёт вас, только напоминаем
    state['sched_done'] = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if is_busy(state):
        tg.send('Напоминание: прошлая задача ждёт вас (статус: ' + state['current']['status'] + '). Новые темы не отправляю.')
        return False
    return offer_topics(kind, cfg, state)

def main():
    kind = sys.argv[1] if len(sys.argv) > 1 else 'short'
    if kind not in ('short', 'long'):
        raise SystemExit('Формат должен быть short или long')
    cfg = load_config()
    state = load_state()
    if is_busy(state):
        tg.send('Напоминание: прошлая задача ждёт вас (статус: ' + state['current']['status'] + '). Новые темы не отправляю.')
        return
    if offer_topics(kind, cfg, state):
        save_state(state)

if __name__ == '__main__':
    main()
