"""One explicit YouTube schedule update, with read-only reconciliation."""
import datetime as dt
import os
import re

from google.auth.transport.requests import AuthorizedSession

import yt


VIDEOS = 'https://www.googleapis.com/youtube/v3/videos'
CLOCK = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-](?:0\d|1[0-4]):[0-5]\d)')


def allowed():
    return os.environ.get('MUZALIN_PRIVATE_ONLY') != '1'


def normalize_time(value, *, future=False):
    if not isinstance(value, str) or not CLOCK.fullmatch(value) or value.endswith('-00:00'):
        raise ValueError('ISO 8601 с явным часовым поясом, например 2027-01-05T18:30:00+07:00')
    try:
        stamp = dt.datetime.fromisoformat(value).astimezone(dt.timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError('Некорректная дата или время') from error
    if future and stamp - dt.datetime.now(dt.timezone.utc) < dt.timedelta(minutes=5):
        raise ValueError('Выберите время минимум через 5 минут')
    return stamp.isoformat(timespec='seconds').replace('+00:00', 'Z')


def _checked_id(video_id):
    if not allowed():
        raise RuntimeError('Планирование отключено в режиме приватной приёмки')
    if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        raise ValueError('Некорректный YouTube ID')


def _status(session, video_id):
    response = session.get(VIDEOS, params={'part': 'status', 'id': video_id},
                           timeout=(5, 15), allow_redirects=False)
    if response.status_code != 200:
        raise RuntimeError('YouTube не вернул статус видео')
    items = response.json().get('items', [])
    if len(items) != 1 or items[0].get('id') != video_id:
        raise RuntimeError('Не удалось подтвердить точный ID')
    return items[0]['status']


def _matches(status, publish_at):
    if status.get('privacyStatus') != 'private' or not status.get('publishAt'):
        return False
    try:
        # YouTube can return fractional seconds even when the request changes whole seconds.
        actual = dt.datetime.fromisoformat(status['publishAt'])
        return actual.tzinfo is not None and actual == dt.datetime.fromisoformat(publish_at)
    except (ValueError, TypeError):
        return False


def is_scheduled(video_id, publish_at):
    _checked_id(video_id)
    publish_at = normalize_time(publish_at)
    with AuthorizedSession(yt._credentials(), max_refresh_attempts=0, refresh_timeout=5) as session:
        return _matches(_status(session, video_id), publish_at)


def schedule(video_id, publish_at, *, synthetic_disclosure):
    _checked_id(video_id)
    publish_at = normalize_time(publish_at, future=True)
    with AuthorizedSession(yt._credentials(), max_refresh_attempts=0, refresh_timeout=5) as session:
        old = _status(session, video_id)
        if _matches(old, publish_at):
            return True
        if old.get('privacyStatus') != 'private' or old.get('publishAt'):
            raise RuntimeError('Видео должно быть приватным и без другого расписания')
        writable = ('license', 'embeddable', 'publicStatsViewable', 'selfDeclaredMadeForKids',
                    'containsSyntheticMedia')
        status = {key: old[key] for key in writable if key in old}
        if 'selfDeclaredMadeForKids' not in status and 'madeForKids' in old:
            status['selfDeclaredMadeForKids'] = old['madeForKids']
        status.setdefault('containsSyntheticMedia', synthetic_disclosure is True)
        schedule_time = normalize_time(publish_at, future=True)
        status.update(privacyStatus='private', publishAt=schedule_time)
        response = session.put(VIDEOS, params={'part': 'status'},
                               json={'id': video_id, 'status': status},
                               timeout=(5, 15), max_allowed_time=25, allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError('YouTube не подтвердил запись расписания')
        return _matches(_status(session, video_id), publish_at)
