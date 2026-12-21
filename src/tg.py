# Тонкая обёртка над Telegram Bot API.
import json

import requests

from common import env, log

def _url(method):
    return 'https://api.telegram.org/bot' + env('TELEGRAM_BOT_TOKEN') + '/' + method

def call(method, **params):
    r = requests.post(_url(method), data=params, timeout=60)
    data = r.json()
    if not data.get('ok'):
        raise RuntimeError('Telegram ' + method + ': ' + str(data)[:300])
    return data['result']

def _markup(buttons):
    return json.dumps({'inline_keyboard': buttons})

def send(text, buttons=None):
    params = {'chat_id': env('TELEGRAM_CHAT_ID'), 'text': text[:4000], 'disable_web_page_preview': 'true'}
    if buttons:
        params['reply_markup'] = _markup(buttons)
    return call('sendMessage', **params)

def _send_file(method, field, path, caption, buttons=None):
    params = {'chat_id': env('TELEGRAM_CHAT_ID'), 'caption': caption[:1000]}
    if method == 'sendVideo':
        params['supports_streaming'] = 'true'
    if buttons:
        params['reply_markup'] = _markup(buttons)
    with open(path, 'rb') as f:
        r = requests.post(_url(method), data=params, files={field: f}, timeout=600)
    data = r.json()
    if not data.get('ok'):
        raise RuntimeError('Telegram ' + method + ': ' + str(data)[:300])
    return data['result']

def send_video(path, caption, buttons=None):
    return _send_file('sendVideo', 'video', path, caption, buttons)

def send_document(path, caption):
    return _send_file('sendDocument', 'document', path, caption)

def get_updates(offset):
    # timeout=0: просто забрать накопленное и выйти (сервера у нас нет)
    return call('getUpdates', offset=offset, timeout=0,
                allowed_updates=json.dumps(['callback_query', 'message']))

def answer_callback(callback_id, text=''):
    # Убирает «часики» на кнопке. Если нажатие старше ~минуты, Telegram откажет: не страшно
    try:
        call('answerCallbackQuery', callback_query_id=callback_id, text=text)
    except Exception as e:
        log('answerCallback пропущен:', repr(e)[:150])

def send_menu(text):
    # Постоянная клавиатура внизу чата: остаётся, пока вы её не скроете
    from common import BTN_SHORT, BTN_LONG
    kb = {'keyboard': [[{'text': BTN_SHORT}, {'text': BTN_LONG}]],
          'resize_keyboard': True, 'is_persistent': True}
    return call('sendMessage', chat_id=env('TELEGRAM_CHAT_ID'), text=text, reply_markup=json.dumps(kb))
