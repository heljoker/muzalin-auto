# Бот: слушает Telegram и обрабатывает кнопки. Запускается GitHub Actions.
# Режим цикла (POLL_MINUTES > 0): один запуск работает несколько часов и держит «долгий опрос» Telegram,
# поэтому кнопки срабатывают за секунды, а утренняя рассылка идёт по внутреннему расписанию.
# Режим одного прохода (POLL_MINUTES не задана или 0): забрать накопленное и выйти.
import os
import time
import traceback

import common
import pipeline
import send_topics
import tg
import yt
from common import BTN_LONG, BTN_SHORT, NL, env, load_config, load_state, log, save_state

LONG_POLL_SECONDS = 25
PULL_EVERY_SECONDS = 600
ACTIVE = ('await_topic', 'producing', 'await_approval', 'await_insert')

_stop = False    # команда /restart: выйти из цикла, GitHub сразу запустит новый запуск с актуальным кодом

def watch_url(job):
    base = 'https://youtube.com/watch?v=' if job.get('kind') == 'long' else 'https://youtube.com/shorts/'
    return base + job['video_id']

def _produce(job, cfg, state, fn, *args):
    # Общая обёртка длинных операций: статус и состояние сохраняются до и после, ошибка уходит в Telegram
    job['status'] = 'producing'
    save_state(state)
    common.persist('state: сборка')
    try:
        fn(job, cfg, *args)
    except Exception:
        job['status'] = 'failed'
        log(traceback.format_exc())
        tg.send('Ошибка сборки:' + NL + traceback.format_exc()[-1500:])

def on_callback(cb, cfg, state):
    # Принимаем кнопки только из вашего чата
    if str(cb['message']['chat']['id']) != str(env('TELEGRAM_CHAT_ID')):
        return
    tg.answer_callback(cb['id'])
    parts = (cb.get('data') or '').split(':')
    if len(parts) < 2:
        return
    act, job_id = parts[0], parts[1]
    job = state.get('current')
    if not job or job['id'] != job_id:
        tg.send('Эта кнопка устарела: сейчас активна другая задача.')
        return

    if act == 't' and job['status'] == 'await_topic':
        try:
            job['topic'] = job['topics'][int(parts[2])]
        except (IndexError, ValueError):
            tg.send('Не удалось определить выбранную тему.')
            return
        tg.send('Принято: ' + job['topic']['title'] + NL + 'Собираю, это займёт 10-25 минут.')
        _produce(job, cfg, state, pipeline.produce)
    elif act == 's' and job['status'] == 'await_topic':
        job['status'] = 'skipped'
        tg.send('Пропущено. Нужны другие темы: нажмите кнопку внизу или дождитесь утра.')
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
            tg.send('YouTube оставил видео в статусе ' + after + ' вместо public. Скорее всего, проект API ограничен приватным режимом. Опубликуйте это видео вручную в YouTube Studio.')
    elif act == 'r' and job['status'] == 'await_approval':
        try:
            yt.delete(job['video_id'])
        except Exception:
            tg.send('Не удалось удалить видео на YouTube (возможно, уже удалено). Проверьте YouTube Studio.' + NL + traceback.format_exc()[-600:])
        job['status'] = 'rejected'
        state['history'].append(job['topic']['title'])    # чтобы тема не вернулась
        tg.send('Ролик отклонён.')
    else:
        tg.send('Кнопка не подходит к текущему статусу (' + job['status'] + ').')

def _offer(kind, cfg, state):
    tg.send('Принято: подбираю темы (' + ('длинное видео' if kind == 'long' else 'шортс') + ').')
    if send_topics.offer_topics(kind, cfg, state):
        save_state(state)

def on_message(msg, cfg, state):
    global _stop
    if str(msg['chat']['id']) != str(env('TELEGRAM_CHAT_ID')):
        return
    text = (msg.get('text') or '').strip()
    job = state.get('current')
    if text.startswith('/start') or text.startswith('/menu'):
        tg.send_menu('Кнопки принудительного запуска включены. Нажмите одну из них, темы придут через несколько секунд.')
    elif text == BTN_SHORT or text.startswith('/short'):
        _offer('short', cfg, state)
    elif text == BTN_LONG or text.startswith('/long'):
        _offer('long', cfg, state)
    elif text.startswith('/reset'):
        if job and job['status'] in ACTIVE:
            job['status'] = 'cancelled'
            tg.send('Текущая задача сброшена. Если видео уже загружено на YouTube, оно осталось приватным: удалите его в Studio.')
        else:
            tg.send('Сбрасывать нечего.')
    elif text.startswith('/status'):
        tg.send('Статус: ' + (job['status'] if job else 'нет активной задачи'))
    elif text.startswith('/restart'):
        tg.send('Перезапускаю бота: через 1-2 минуты он снова будет на связи, код и настройки обновятся.')
        _stop = True
    elif text.startswith('/insert') or text.startswith('/noinsert'):
        # Только для длинных роликов: ваша вставка и запуск сборки
        if job and job.get('kind') == 'long' and job['status'] == 'await_insert':
            insert = text[len('/insert'):].strip() if text.startswith('/insert') else ''
            tg.send('Принято, собираю длинный ролик. Это может занять 30-60 минут.')
            import long_form
            _produce(job, cfg, state, long_form.render, insert)
        else:
            tg.send('Сейчас нет длинного ролика, ожидающего вставки.')

def handle(u, cfg, state):
    try:
        if 'callback_query' in u:
            on_callback(u['callback_query'], cfg, state)
        elif 'message' in u:
            on_message(u['message'], cfg, state)
    except Exception:
        log(traceback.format_exc())

def main():
    minutes = float(os.environ.get('POLL_MINUTES') or 0)
    loop = minutes > 0
    deadline = time.time() + minutes * 60
    cfg = load_config()
    state = load_state()
    job = state.get('current')
    if job and job['status'] == 'producing':
        # В начале запуска такого статуса быть не должно: прошлый запуск оборвался
        job['status'] = 'failed'
        tg.send('Прошлая сборка оборвалась (сбой или таймаут). Нажмите кнопку внизу, чтобы получить новые темы.')
        save_state(state)
    fingerprint = common.code_fingerprint()
    last_pull = time.time()
    failures = 0

    while True:
        cfg = load_config()    # правки config.yaml подхватываются без перезапуска
        kind = send_topics.scheduled_kind(cfg, state)
        if kind:
            try:
                send_topics.run_scheduled(cfg, state, kind)
            except Exception:
                log(traceback.format_exc())
            save_state(state)
            common.persist('state: утренние темы')
        try:
            updates = tg.get_updates(state.get('tg_offset', 0), LONG_POLL_SECONDS if loop else 0)
            failures = 0
        except Exception as e:
            failures += 1
            log('Telegram getUpdates:', repr(e)[:200])
            if not loop or failures >= 20:
                raise
            time.sleep(min(5 * failures, 60))
            continue
        for u in updates:
            state['tg_offset'] = u['update_id'] + 1
            handle(u, cfg, state)
            save_state(state)
        if updates:
            common.persist()
        if not loop or _stop or time.time() >= deadline:
            break
        if time.time() - last_pull > PULL_EVERY_SECONDS:
            last_pull = time.time()
            common.pull_latest()
            if common.code_fingerprint() != fingerprint:
                log('Код обновился: перезапуск цикла')
                break
    save_state(state)
    common.persist()

if __name__ == '__main__':
    main()
