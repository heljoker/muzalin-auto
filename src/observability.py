"""Small public diagnostics with no message, state, or provider payload fields."""
from contextvars import ContextVar
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from time import monotonic
from uuid import uuid4


_update = ContextVar('update_trace', default=None)
_TOKEN = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}')
_REVISION = re.compile(r'[a-f0-9]{40}')


def emit(stage, *, since=None, reason=None, attempt=None, next_seconds=None, key=None):
    if not _TOKEN.fullmatch(stage) or (reason is not None and not _TOKEN.fullmatch(reason)):
        return
    trace = _update.get()
    revision = os.getenv('GITHUB_SHA', '')
    event = dict(utc=datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                 stage=stage, revision=revision[:12] if _REVISION.fullmatch(revision) else 'local')
    if key is not None:
        event['correlation'] = sha256(str(key).encode()).hexdigest()[:12]
    elif trace:
        event['correlation'] = trace['id']
    if since is not None:
        event['duration_ms'] = round((monotonic() - since) * 1000, 2)
    if reason is not None:
        event['reason'] = reason
    if attempt is not None:
        event['attempt'] = int(attempt)
    if next_seconds is not None:
        event['next_check_seconds'] = round(next_seconds, 2)
    print('MUZALIN_EVENT', json.dumps(event, separators=(',', ':')), flush=True)


def start_update(received=None):
    return _update.set(dict(id=uuid4().hex[:12], received=monotonic() if received is None else received,
                            visible=False))


def end_update(token):
    _update.reset(token)


def start_operation(key):
    return _update.set(dict(id=sha256(str(key).encode()).hexdigest()[:12]))


def telegram_response(method):
    trace = _update.get()
    if trace is None or 'received' not in trace:
        return
    if method == 'answerCallbackQuery':
        emit('telegram_ack', since=trace['received'])
    elif method in {'sendMessage', 'sendDocument', 'sendVideo', 'editMessageText', 'editMessageReplyMarkup'}:
        if not trace['visible']:
            trace['visible'] = True
            emit('telegram_first_response', since=trace['received'])
