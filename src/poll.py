# Опрос Telegram и обработка кнопок. Запускается GitHub Actions каждые ~10 минут.
import traceback

import pipeline
import send_topics
import tg
import yt
from common import BTN_LONG, BTN_SHORT, NL, env, load_config, load_state, log, save_state

def watch_url(job):
    base = 'https://youtube.com/watch?v=' if job.get('kind') == 'long' else 'https://youtube.com/shorts/'
    return base + job['video_id']

def on_callback(cb, cfg, state):
    # Принимаем кнопки только из вашего чата
    if str(cb['message']['chat']['id']) != str(env('TELEGRAM_CHAT_ID')):
        return
    tg.answer_callback(cb['id'])
    parts = cb['data'].split(':')
    act, job_id = parts[0], parts[1]
    job = state.get('current')
    if not job or job['id'] != job_id:
        tg.send('Эта кнопка устарела: сейчас активна другая задача.')
        return

    if act == 't' and job['status'] == 'await_topic':
        job['topic'] = job['topics'][int(parts[2])]
        job['status'] = 'producing'
        save_state(state)
        tg.send('Принято: ' + job['topic']['title'] + NL + 'Собираю, это займёт 10-25 минут.')
        try:
            pipeline.produce(job, cfg)
        except Exception:
            job['status'] = 'failed'
            tg.send('Ошибка сборки:' + NL + traceback.format_exc()[-1500:])
    elif act == 's' and job['status'] == 'await_topic':
        job['status'] = 'skipped'
        tg.send('Пропущено. Следующие темы придут по расписанию.')
    elif act == 'a' and job['status'] == 'await_approval':
        try:
            after = yt.publish(job['video_id'])
        except Exception:
            tg.send('Не удалось опубликовать:' + NL + traceback.format_exc()[-1200:])
            return
        if after == 'public':
            job['status'] = 'published'
            state['history'].append(job['topic']['title'])
            tg.send('Опубликовано: ' + watch_url(job))
            tg.send('Подпись для TikTok и Instagram (скопируйте). Видео возьмите из превью выше: в Telegram на телефоне откройте его, три точки, Сохранить в галерею. В TikTok включите метку AI-generated.' + NL + NL + job['title'] + NL + NL + job['description'])
        else:
            tg.send('YouTube оставил видео в статусе ' + after + ' вместо public. Скорее всего, проект API ограничен приватным режимом: см. раздел 14, пункт 2. Опубликуйте это видео вручную в YouTube Studio.')
    elif act == 'r' and job['status'] == 'await_approval':
        yt.delete(job['video_id'])
        job['status'] = 'rejected'
        state['history'].append(job['topic']['title'])    # чтобы тема не вернулась
        tg.send('Ролик удалён с YouTube.')
    else:
        tg.send('Кнопка не подходит к текущему статусу (' + job['status'] + ').')

def on_message(msg, cfg, state):
    if str(msg['chat']['id']) != str(env('TELEGRAM_CHAT_ID')):
        return
    text = (msg.get('text') or '').strip()
    job = state.get('current')
    if text.startswith('/start') or text.startswith('/menu'):
        tg.send_menu('Кнопки принудительного запуска включены. Нажмите одну из них: темы придут в течение 10-20 минут.')
    elif text == BTN_SHORT or text.startswith('/short'):
        tg.send('Принято: запускаю подбор тем для шортса.')
        if send_topics.offer_topics('short', cfg, state):
            save_state(state)
    elif text == BTN_LONG or text.startswith('/long'):
        tg.send('Принято: запускаю подбор тем для длинного видео.')
        if send_topics.offer_topics('long', cfg, state):
            save_state(state)
    elif text.startswith('/reset'):
        if job and job['status'] in ('await_topic', 'producing', 'await_approval', 'await_insert'):
            job['status'] = 'cancelled'
            tg.send('Текущая задача сброшена. Если видео уже загружено на YouTube, оно осталось приватным: удалите его в Studio.')
        else:
            tg.send('Сбрасывать нечего.')
    elif text.startswith('/status'):
        tg.send('Статус: ' + (job['status'] if job else 'нет активной задачи'))
    elif text.startswith('/insert') or text.startswith('/noinsert'):
        # Только для длинных роликов (раздел 13): ваша вставка и запуск сборки
        if job and job.get('kind') == 'long' and job['status'] == 'await_insert':
            insert = text[len('/insert'):].strip() if text.startswith('/insert') else ''
            job['status'] = 'producing'
            save_state(state)
            tg.send('Принято, собираю длинный ролик. Это может занять 30-60 минут.')
            try:
                import long_form
                long_form.render(job, cfg, insert)
            except Exception:
                job['status'] = 'failed'
                tg.send('Ошибка сборки:' + NL + traceback.format_exc()[-1500:])
        else:
            tg.send('Сейчас нет длинного ролика, ожидающего вставки.')
def main():
    cfg = load_config()
    state = load_state()
    job = state.get('current')
    if job and job['status'] == 'producing':
        # В начале запуска такого статуса быть не должно: прошлый запуск оборвался
        job['status'] = 'failed'
        tg.send('Прошлая сборка оборвалась (сбой или таймаут). Дождитесь следующих тем.')
    for u in tg.get_updates(state.get('tg_offset', 0)):
        state['tg_offset'] = u['update_id'] + 1
        try:
            if 'callback_query' in u:
                on_callback(u['callback_query'], cfg, state)
            elif 'message' in u:
                on_message(u['message'], cfg, state)
        except Exception:
            log(traceback.format_exc())
        save_state(state)
    save_state(state)

if __name__ == '__main__':
    main()

