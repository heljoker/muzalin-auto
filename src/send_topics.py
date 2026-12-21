# Рассылка тем: по расписанию (python src/send_topics.py [long]) и по кнопкам из poll.py.
import datetime
import sys
import time

import llm
import prompts
import tg
import trends
from common import NL, load_config, load_state, save_state

# Статусы, при которых уже что-то загружено или собирается: новые темы не шлём
BUSY = ('producing', 'await_approval', 'await_insert')

def offer_topics(kind, cfg, state):
    # Возвращает True, если темы отправлены. Состояние сохраняет вызывающий код.
    cur = state.get('current')
    if cur and cur['status'] in BUSY:
        if (time.time() - cur['created']) / 3600 < 36:
            tg.send('Сейчас занято: прошлая задача ждёт вас (статус: ' + cur['status'] + ').' + NL +
                    'Завершите её кнопками или отправьте /reset, чтобы сбросить (приватное видео на YouTube при этом не удаляется).')
            return False
        tg.send('Прошлая задача висела больше 36 часов и закрыта. Если по ней уже есть приватное видео, удалите его в YouTube Studio вручную.')

    items = trends.fetch_trending(cfg['regions'])
    history = NL.join(state['history'][-40:]) or 'none yet'
    prompt = prompts.TOPICS.format(channel=cfg['channel_name'], niche=cfg['niche'],
                                   trending=trends.format_for_prompt(items), history=history)
    if kind == 'long':
        prompt = prompt.replace('vertical videos of about 65 seconds', 'horizontal videos of 6 to 10 minutes')
    try:
        data = llm.ask_json(prompt, cfg)
        topics = (data['topics'] if isinstance(data, dict) else data)[:3]
    except Exception as e:
        tg.send('Не удалось получить темы от ИИ: ' + str(e)[:600])
        return False

    # В идентификатор входит время UTC: кнопки старой рассылки не спутаются с новой
    job_id = datetime.datetime.now(datetime.timezone.utc).strftime('%m%d%H%M') + '-' + kind
    state['current'] = {'id': job_id, 'kind': kind, 'status': 'await_topic', 'topics': topics, 'created': time.time()}
    label = 'длинный ролик' if kind == 'long' else 'минутный ролик'
    lines = ['Темы (' + label + '):', '']
    for i, t in enumerate(topics):
        lines.append(str(i + 1) + '. ' + t['title'] + NL + '   ' + t['angle'])
    buttons = [[{'text': str(i + 1) + '. ' + t['title'][:45], 'callback_data': 't:' + job_id + ':' + str(i)}]
               for i, t in enumerate(topics)]
    buttons.append([{'text': 'Пропустить', 'callback_data': 's:' + job_id}])
    tg.send(NL.join(lines), buttons)
    return True

def main():
    kind = sys.argv[1] if len(sys.argv) > 1 else 'short'
    cfg = load_config()
    state = load_state()
    cur = state.get('current')
    if cur and cur['status'] in BUSY and (time.time() - cur['created']) / 3600 < 36:
        # Для расписания оставляем прежнее короткое напоминание
        tg.send('Напоминание: прошлая задача ждёт вас (статус: ' + cur['status'] + '). Новые темы не отправляю.')
        return
    if offer_topics(kind, cfg, state):
        save_state(state)

if __name__ == '__main__':
    main()
