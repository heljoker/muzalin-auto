# YouTube: загрузка как приватное, публикация, удаление.
import json
import os
import time
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from common import NL, env, log
import final_archive

def _credentials():
    return Credentials(None, refresh_token=env('YT_REFRESH_TOKEN'),
                        token_uri='https://oauth2.googleapis.com/token',
                        client_id=env('YT_CLIENT_ID'), client_secret=env('YT_CLIENT_SECRET'),
                        scopes=['https://www.googleapis.com/auth/youtube'])


def client():
    return build('youtube', 'v3', credentials=_credentials(), cache_discovery=False)

def studio_url(video_id):
    return 'https://studio.youtube.com/video/' + video_id + '/edit'

def _clean(text):
    return str(text).replace('<', '').replace('>', '')

def upload(path, script, cfg, long_description=None, job_id=None, receipt_path=None, duration_seconds=None):
    youtube = client()
    title = _clean(script['title'])[:100]
    description = _clean(long_description or script['description']) + NL + NL + 'AI-assisted narration. Stock footage: Pixabay.'
    tags, total = [], 0
    for t in script.get('tags', []):
        t = _clean(t)[:30]
        if total + len(t) > 400:
            break
        tags.append(t)
        total += len(t) + 1
    if job_id:
        marker = recovery_tag(job_id)
        if marker not in tags and total + len(marker) <= 400:
            tags.append(marker)
            total += len(marker) + 1
    status = {'privacyStatus': 'private', 'selfDeclaredMadeForKids': False}
    if cfg.get('synthetic_disclosure', True):
        status['containsSyntheticMedia'] = True
    body = {'snippet': {'title': title, 'description': description, 'tags': tags,
                        'categoryId': str(cfg.get('category_id', '22'))},
            'status': status}

    uploaded_hash = None
    if receipt_path and (final_archive.configured(cfg) or final_archive.mode() != 'OFF'):
        try:
            uploaded_hash = final_archive.digest(Path(path))
        except OSError:
            log('Не удалось проверить хеш мастер-файла для архива')

    def attempt(b):
        media = MediaFileUpload(str(path), mimetype='video/mp4', resumable=True, chunksize=8 * 1024 * 1024)
        req = youtube.videos().insert(part='snippet,status', body=b, media_body=media)
        resp, fails = None, 0
        while resp is None:
            try:
                _, resp = req.next_chunk()
            except HttpError as e:
                # Временные сбои сервера YouTube: повторяем кусок, загрузка возобновляемая
                if e.resp.status in (500, 502, 503, 504) and fails < 5:
                    fails += 1
                    time.sleep(2 ** fails)
                    continue
                raise
        return resp

    try:
        upload_result = attempt(body)
    except HttpError as e:
        # Если API не знает поля про синтетический контент, повторяем без него
        if e.resp.status == 400 and 'containsSyntheticMedia' in str(e):
            log('API не принял containsSyntheticMedia, загружаю без него')
            body['status'].pop('containsSyntheticMedia')
            upload_result = attempt(body)
        else:
            raise
    video_id = upload_result['id']
    if receipt_path:
        receipt = {
            'video_id': video_id,
            'job_id': str(job_id or ''),
            'title': title,
            'seconds': round(float(duration_seconds), 2) if duration_seconds is not None else None,
            'uploaded_at': time.time(),
            'privacy_status': 'private',
            'recovery_tag': marker if job_id else None,
        }
        if uploaded_hash:
            receipt['uploaded_sha256'] = uploaded_hash
            receipt['verified_private'] = (upload_result.get('status') or {}).get('privacyStatus') == 'private'
        target = Path(receipt_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + '.tmp')
        try:
            temp.write_text(json.dumps(receipt, ensure_ascii=False), encoding='utf-8')
            os.replace(temp, target)
        except OSError as exc:
            log('Не удалось сохранить upload receipt; ID видео:', video_id, repr(exc))
            try:
                temp.unlink()
            except OSError:
                pass
    return video_id

def recovery_tag(job_id):
    return 'mza_job_' + ''.join(ch for ch in str(job_id).lower() if ch.isalnum())[:20]


def find_upload_by_job(job_id):
    """Best-effort lookup for a private upload when the worker artifact was lost.

    A missing search result is NOT proof that no upload happened: YouTube indexing
    can lag. Callers must fail closed and must not automatically upload again.
    """
    marker = recovery_tag(job_id)
    youtube = client()
    channels = youtube.channels().list(part='id', mine=True).execute().get('items', [])
    if not channels:
        raise RuntimeError('Не удалось определить YouTube channelId для восстановления загрузки')
    channel_id = channels[0]['id']
    response = youtube.search().list(part='id,snippet', channelId=channel_id,
                                     q=marker, type='video', maxResults=10).execute()
    ids = list(dict.fromkeys(item.get('id', {}).get('videoId') for item in response.get('items', [])
                             if item.get('id', {}).get('videoId')))
    if len(ids) > 1:
        raise RuntimeError('Найдено несколько видео с маркером задания %s; автоматический выбор запрещён' % marker)
    if not ids:
        return None
    items = youtube.videos().list(part='snippet,status,contentDetails', id=ids[0]).execute().get('items', [])
    if not items:
        return None
    item = items[0]
    if item.get('status', {}).get('privacyStatus') != 'private':
        raise RuntimeError('Найденное видео задания не приватное; требуется ручная проверка')
    return {'video_id': ids[0], 'title': item.get('snippet', {}).get('title', ''),
            'privacy_status': item.get('status', {}).get('privacyStatus')}


def publish(video_id):
    if os.environ.get("MUZALIN_PRIVATE_ONLY") == "1":
        raise RuntimeError("Публикация отключена в режиме приватной приёмки.")
    youtube = client()
    items = youtube.videos().list(part='status', id=video_id).execute().get('items', [])
    if not items:
        raise RuntimeError('Видео не найдено на YouTube (удалено вручную?)')
    old = items[0]['status']
    # update заменяет весь блок status, поэтому переносим прежние значения
    st = {k: old[k] for k in ('embeddable', 'license', 'publicStatsViewable', 'containsSyntheticMedia') if k in old}
    st['privacyStatus'] = 'public'
    st['selfDeclaredMadeForKids'] = False
    youtube.videos().update(part='status', body={'id': video_id, 'status': st}).execute()
    after = youtube.videos().list(part='status', id=video_id).execute()['items'][0]['status']
    return after['privacyStatus']    # ожидаем 'public'; 'private' = проект API ограничен (раздел 14)


def ensure_private(video_id):
    """Confirm that a video is private; restore private status if an earlier publish response was lost."""
    youtube = client()
    items = youtube.videos().list(part='status', id=video_id).execute().get('items', [])
    if not items:
        raise RuntimeError('Видео не найдено на YouTube')
    old = items[0]['status']
    if old.get('privacyStatus') != 'private':
        status = {k: old[k] for k in ('embeddable', 'license', 'publicStatsViewable',
                                      'containsSyntheticMedia') if k in old}
        status['privacyStatus'] = 'private'
        status['selfDeclaredMadeForKids'] = False
        youtube.videos().update(part='status', body={'id': video_id, 'status': status}).execute()
    after = youtube.videos().list(part='status', id=video_id).execute().get('items', [])
    if not after:
        raise RuntimeError('Не удалось проверить приватность видео после изменения')
    return after[0]['status'].get('privacyStatus')


def delete(video_id):
    client().videos().delete(id=video_id).execute()

