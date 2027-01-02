# Тонкая обёртка над Telegram Bot API.
import json
import time

import requests
import observability
from progress_panel import MissingMessage

from common import BTN_LONG, BTN_SHORT, BTN_STOP, BTN_RESTART, env, log

_session = requests.Session()
_update_session = requests.Session()
_deferred_deletes = {}


class RateLimited(RuntimeError):
    def __init__(self, method, seconds):
        super().__init__('Telegram %s: HTTP 429' % method)
        self.seconds = seconds

def _url(method):
    return 'https://api.telegram.org/bot' + env('TELEGRAM_BOT_TOKEN') + '/' + method

def _post(method, timeout, data=None, files=None, tries=3):
    # URL содержит токен бота. Не передаём текст исключения или тело ответа в логи.
    last = None
    for attempt in range(tries):
        wait = 2 * (attempt + 1)
        try:
            session = _update_session if method == 'getUpdates' else _session
            r = session.post(_url(method), data=data, files=files, timeout=timeout)
            body = r.json()
        except (requests.RequestException, ValueError) as exc:
            last = type(exc).__name__
        else:
            if body.get('ok'):
                observability.telegram_response(method)
                return body['result']
            last = 'HTTP %d' % r.status_code
            if method == 'editMessageText' and r.status_code == 400:
                reason = str(body.get('description', '')).lower()
                if 'message is not modified' in reason:
                    return True
                if 'message to edit not found' in reason or "message can't be edited" in reason:
                    raise MissingMessage('Telegram status unavailable')
            if r.status_code == 429:
                try:
                    delay = int((body.get('parameters') or {}).get('retry_after', 5))
                except (TypeError, ValueError):
                    delay = 5
                if method in ('answerCallbackQuery', 'deleteMessage', 'editMessageText'):
                    raise RateLimited(method, max(1, delay + 1))
                time.sleep(min(max(1, delay + 1), 60))
                continue
            if r.status_code < 500:
                raise RuntimeError('Telegram %s: %s' % (method, last))
        # После последней попытки сразу возвращаем управление координатору.
        if attempt + 1 < tries:
            time.sleep(wait)
    raise RuntimeError('Telegram %s не отвечает: %s' % (method, last))

def call(method, **params):
    if method == 'editMessageText':
        return _post(method, 5, data=params, tries=1)
    return _post(method, 60, data=params)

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
    last = None
    for _ in range(2):    # файл при повторе открываем заново
        with open(path, 'rb') as f:
            try:
                r = _session.post(_url(method), data=params, files={field: f}, timeout=600)
                data = r.json()
            except (requests.RequestException, ValueError) as e:
                last = type(e).__name__
                continue
        if data.get('ok'):
            observability.telegram_response(method)
            return data['result']
        raise RuntimeError('Telegram %s: HTTP %d' % (method, r.status_code))
    raise RuntimeError('Telegram ' + method + ' не отвечает: ' + str(last))

def send_video(path, caption, buttons=None):
    return _send_file('sendVideo', 'video', path, caption, buttons)

def send_document(path, caption):
    return _send_file('sendDocument', 'document', path, caption)

def get_updates(offset, timeout=0):
    # timeout=0: забрать накопленное и выйти. timeout>0: «долгий опрос», Telegram держит
    # соединение до события, поэтому бот реагирует на кнопки почти мгновенно.
    return _post('getUpdates', timeout + 30, data={
        'offset': offset, 'timeout': timeout,
        'allowed_updates': json.dumps(['callback_query', 'message'])})

def answer_callback(callback_id, text=''):
    # Убирает «часики» на кнопке. Если нажатие старше ~минуты, Telegram откажет: не страшно
    try:
        _post('answerCallbackQuery', 15, data={'callback_query_id': callback_id, 'text': text}, tries=1)
    except Exception as e:
        log('answerCallback пропущен:', repr(e)[:150])

def send_menu(text):
    # Постоянная клавиатура внизу чата: остаётся, пока вы её не скроете
    kb = {'keyboard': [[{'text': BTN_SHORT}, {'text': BTN_LONG}],
                     [{'text': BTN_STOP}, {'text': BTN_RESTART}]],
          'resize_keyboard': True, 'is_persistent': True, 'input_field_placeholder': 'Выберите действие'}
    return call('sendMessage', chat_id=env('TELEGRAM_CHAT_ID'), text=text, reply_markup=json.dumps(kb))


def delete_notice(message_id, *, retry=True):
    # Cleanup is best effort. Telegram can refuse expired messages.
    try:
        _post('deleteMessage', 4, data={'chat_id': env('TELEGRAM_CHAT_ID'),
                                         'message_id': message_id}, tries=1)
    except RateLimited as exc:
        if retry and len(_deferred_deletes) < 32:
            _deferred_deletes[(env('TELEGRAM_CHAT_ID'), message_id)] = time.monotonic() + exc.seconds
    except Exception as exc:
        log('Пропуск очистки Telegram', type(exc).__name__)


def retry_notice_cleanup():
    # One due action per coordinator pass, without sleeping or guessing message IDs.
    for key, due in list(_deferred_deletes.items()):
        if time.monotonic() >= due:
            del _deferred_deletes[key]
            if key[0] == env('TELEGRAM_CHAT_ID'):
                delete_notice(key[1], retry=False)
            break
