# Утренняя рассылка: тренды + свежие новости -> нейросеть -> 3 темы в Telegram.
# Запуск: python src/send_topics.py          (минутные ролики)
#         python src/send_topics.py long     (длинные, фаза 2)
import datetime
import sys
import time
from urllib.parse import urlparse

import llm
import news
import prompts
import tg
import trends
from common import NL, load_config, load_state, log, save_state

# Статусы, при которых уже что-то загружено или собирается: новые темы не шлём
BUSY = ('producing', 'await_approval', 'await_insert')

def main():
    kind = sys.argv[1] if len(sys.argv) > 1 else 'short'
    cfg = load_config()
    state = load_state()
    cur = state.get('current')
    if cur and cur['status'] in BUSY:
        if (time.time() - cur['created']) / 3600 < 36:
            tg.send('Напоминание: прошлая задача ждёт вас (статус: ' + cur['status'] + '). Новые темы не отправляю.')
            return
        tg.send('Прошлая задача висела больше 36 часов и закрыта. Если по ней уже есть приватное видео, удалите его в YouTube Studio вручную.')

    items = trends.fetch_trending(cfg['regions'])
    news_items = news.fetch_news(cfg.get('news_feeds') or [], cfg.get('news_max_age_hours', 96))[:40]
    if not news_items:
        log('Новостей нет: все темы будут базовыми')
    history = NL.join(state['history'][-40:]) or 'none yet'
    prompt = prompts.TOPICS.format(channel=cfg['channel_name'], niche=cfg['niche'],
                                   news=news.format_for_prompt(news_items) or 'none available',
                                   trending=trends.format_for_prompt(items), history=history)
    if kind == 'long':
        prompt = prompt.replace('vertical videos of about 65 seconds', 'horizontal videos of 6 to 10 minutes')
    try:
        data = llm.ask_json(prompt, cfg)
        topics = (data['topics'] if isinstance(data, dict) else data)[:3]
    except Exception as e:
        tg.send('Не удалось получить темы от ИИ: ' + str(e)[:600])
        return

    # Привязываем новинки к реальным новостям; всё, что привязать нельзя, становится базовой темой
    for t in topics:
        if t.get('kind') not in ('news', 'evergreen'):
            t['kind'] = 'evergreen'
        try:
            idx = int(t.get('source'))
        except (TypeError, ValueError):
            idx = 0
        if t['kind'] == 'news' and 1 <= idx <= len(news_items):
            it = news_items[idx - 1]
            t['source_url'], t['source_title'], t['source_summary'] = it['link'], it['title'], it['summary']
        else:
            t['kind'] = 'evergreen'
            t.pop('source_url', None)

    # В идентификатор входит время UTC: кнопки старой рассылки не спутаются с новой
    job_id = datetime.datetime.now(datetime.timezone.utc).strftime('%m%d%H%M') + '-' + kind
    state['current'] = {'id': job_id, 'kind': kind, 'status': 'await_topic', 'topics': topics, 'created': time.time()}
    label = 'длинный ролик' if kind == 'long' else 'минутный ролик'
    lines = ['Темы (' + label + '):', '']
    for i, t in enumerate(topics):
        tag = 'новинка' if t['kind'] == 'news' else 'база'
        host = urlparse(t['source_url']).netloc.replace('www.', '') if t.get('source_url') else ''
        lines.append(str(i + 1) + '. [' + tag + '] ' + t['title'] + NL + '   ' + t['angle'] +
                     ((NL + '   Источник: ' + host) if host else ''))
    buttons = [[{'text': str(i + 1) + '. ' + t['title'][:45], 'callback_data': 't:' + job_id + ':' + str(i)}]
               for i, t in enumerate(topics)]
    buttons.append([{'text': 'Пропустить', 'callback_data': 's:' + job_id}])
    tg.send(NL.join(lines), buttons)
    save_state(state)

if __name__ == '__main__':
    main()
