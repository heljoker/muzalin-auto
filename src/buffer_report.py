"""Read-only planning from Telegram job receipts."""
from collections import Counter
import datetime as dt
import re


UTC = dt.timezone.utc


def _saved_time(value):
    if type(value) not in (int, float) or not value > 0:
        return None
    try:
        return dt.datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _publish_time(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', value):
        return None
    try:
        return dt.datetime.fromisoformat(value)
    except ValueError:
        return None


def _classify(job, now, stopped):
    if job.get('kind') not in ('short', 'long'):
        return 'unknown', None
    intent = job.get('schedule_intent')
    if intent is not None and not isinstance(intent, dict):
        return 'unknown', None
    intent = intent or {}
    if intent.get('phase') == 'sending' or job.get('status') == 'dispatch_uncertain':
        return 'uncertain', None
    if stopped or job.get('status') in ('stopped_by_user', 'cancelled', 'dispatch_confirmed_not_started'):
        return 'stopped', None
    if not isinstance(job.get('video_id'), str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', job['video_id']):
        return 'unknown', None
    decision = job.get('publication_decision')
    if job.get('status') == 'await_ready' and not decision:
        return 'review', None
    confirmed = _saved_time(job.get('completed_at'))
    if job.get('status') != 'completed' or not confirmed or confirmed > now:
        return 'unknown', None
    if decision == 'kept_private':
        private_at = _saved_time(job.get('private_decision_at'))
        if private_at and private_at <= confirmed and not intent:
            return 'reserve', private_at
    elif decision == 'scheduled':
        when = _publish_time(intent.get('publish_at'))
        nonce = intent.get('nonce')
        if (intent.get('phase') == 'scheduled' and intent.get('video_id') == job['video_id']
                and job.get('claims_for') == job['video_id'] and isinstance(nonce, str)
                and re.fullmatch(r'[a-f0-9]{12}', nonce) and when and when > confirmed):
            return ('scheduled' if when > now else 'elapsed'), when
    elif decision == 'published' and not intent:
        return 'published', None
    return 'unknown', None


def format_buffer(state, days, now=None):
    now = (now or dt.datetime.now(UTC)).astimezone(UTC)
    start = now.date()
    end = start + dt.timedelta(days=days)
    dates = [start + dt.timedelta(days=offset) for offset in range(days)]
    current = state.get('current')
    entries = [(current, bool((state.get('control') or {}).get('stopped')))]
    for name in ('completed', 'legacy_jobs'):
        entries.extend((job, False) for job in state.get(name, []) or [])

    videos, scheduled_confirmations = {}, {}
    groups = Counter()
    for job, stopped in entries:
        if not isinstance(job, dict):
            continue
        category, timestamp = _classify(job, now, stopped)
        video_id = job.get('video_id')
        if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
            groups[category] += 1
            continue
        videos.setdefault(video_id, set()).add((category, job.get('kind') if category != 'unknown' else None,
                                               timestamp))
        if category == 'scheduled':
            confirmation = _saved_time(job['completed_at'])
            scheduled_confirmations[video_id] = max(confirmation, scheduled_confirmations.get(video_id, confirmation))

    reserve, calendar = Counter(), Counter()
    recent, upcoming = [], []
    for video_id, receipts in videos.items():
        # Conflicting records do not establish a usable reserve or calendar slot.
        if len(receipts) == 1:
            category, kind, timestamp = next(iter(receipts))
        elif len({(category, kind) for category, kind, _ in receipts}) == 1 and all(
                category == 'reserve' for category, _, _ in receipts):
            category, kind, timestamp = max(receipts, key=lambda receipt: receipt[2])
        else:
            groups['conflict'] += 1
            continue
        groups[category] += 1
        if category == 'reserve':
            reserve[kind] += 1
            recent.append((timestamp, video_id))
        elif category == 'scheduled' and start <= timestamp.date() < end:
            calendar[timestamp.date(), kind] += 1
            upcoming.append((timestamp, video_id, kind))

    short_need = sum(max(0, 3 - calendar[day, 'short']) for day in dates)
    weeks = [dates[offset:offset + 7] for offset in range(0, days, 7)]
    long_need = sum(max(0, 2 - sum(calendar[day, 'long'] for day in week)) for week in weeks)
    rows = [f'Буфер UTC, {days} суток · {start:%d.%m}–{dates[-1]:%d.%m}',
            'По сохранённым записям. Статусы в YouTube могли измениться.',
            f'Цель: Shorts {days * 3} · Long {2 * len(weeks)}',
            f"Приватный запас: Shorts {reserve['short']} · Long {reserve['long']}",
            f"Подтверждено в окне: Shorts {sum(calendar[d, 'short'] for d in dates)} · "
            f"Long {sum(calendar[d, 'long'] for d in dates)}",
            f'Не назначено в календаре: Shorts {short_need} · Long {long_need}',
            f"Дефицит с учётом запаса: Shorts {max(0, short_need - reserve['short'])} · "
            f"Long {max(0, long_need - reserve['long'])}"]
    for week in weeks:
        longs = sum(calendar[d, 'long'] for d in week)
        rows.append(f'Long {week[0]:%d.%m}–{week[-1]:%d.%m}: {longs}/2 · не назначено {max(0, 2 - longs)}')
        for day in week:
            short = calendar[day, 'short']
            rows.append(f"{day:%d.%m} · Shorts {short}/3 (не назначено {max(0, 3 - short)}) · Long {calendar[day, 'long']}")
    if recent:
        timestamp, video_id = max(recent)
        rows.append(f'Последнее подтверждение приватности: {timestamp:%d.%m %H:%M} UTC · {video_id}')
    if upcoming:
        timestamp, video_id, kind = min(upcoming)
        confirmed = scheduled_confirmations[video_id]
        rows.append(f'Ближайшее расписание: {timestamp:%d.%m %H:%M} UTC · {video_id} ({kind}). '
                    f'Подтверждено {confirmed:%d.%m %H:%M} UTC')
    rows.extend([f"На проверке {groups['review']} · остановлено {groups['stopped']} · "
                 f"неопределённо {groups['uncertain']} · не подтверждено {groups['unknown']} · конфликт {groups['conflict']}",
                 f"Прошедшее расписание, сверить в Studio: {groups['elapsed']} · "
                 f"будущее вне окна: {groups['scheduled'] - len(upcoming)}"])
    return '\n'.join(rows)
