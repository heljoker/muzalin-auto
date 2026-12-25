# Поиск и скачивание видеоклипов на Pixabay (Pexels закрыл выдачу ключей).
import os
import requests

from common import env, log
from video_providers import VideoAsset, registry, validate_asset

HEADERS = {'User-Agent': 'muzalinAI-bot/1.0'}
_session = requests.Session()
_session.headers.update(HEADERS)

def _is_vertical(hit):
    v = hit['videos'].get('medium') or hit['videos'].get('small') or {}
    return v.get('height', 0) > v.get('width', 0)

def find_clip(query, orientation, target_width, used):
    provider_name = os.environ.get('VIDEO_PROVIDER', '').strip()
    provider = registry.get(provider_name) if provider_name else None
    if provider:
        try:
            asset = provider.search(query, orientation, target_width, used)
            if asset:
                return validate_asset(asset)
        except Exception as e:
            log('AI video provider %s недоступен; переключаюсь на Pixabay: %r' % (provider_name, e)[:180])
    key = env('PIXABAY_API_KEY')
    want_vertical = (orientation == 'portrait')
    # Если по точному запросу пусто, пробуем упрощённый и общий
    for q in dict.fromkeys([query, ' '.join(query.split()[:2]), 'technology']):
        try:
            r = _session.get('https://pixabay.com/api/videos/', timeout=30,
                             params={'key': key, 'q': q[:100], 'per_page': 30, 'safesearch': 'true'})
        except requests.RequestException as e:
            log('Pixabay недоступен:', repr(e)[:120])
            continue
        if r.status_code != 200:
            log('Pixabay вернул', r.status_code, 'на запрос', q)
            continue
        hits = r.json().get('hits', [])
        # Клипы нужной ориентации вперёд (сортировка стабильная: порядок популярности внутри групп сохраняется)
        hits.sort(key=lambda h: _is_vertical(h) != want_vertical)
        for h in hits:
            if str(h['id']) in used:
                continue    # один и тот же клип дважды не берём
            vertical = _is_vertical(h)
            # Горизонтальный клип в вертикальном кадре сильно увеличивается: берём большой размер, если он есть
            order = ['large', 'medium'] if (want_vertical and not vertical) else ['medium', 'large']
            for size in order:
                v = h['videos'].get(size) or {}
                if v.get('url') and v.get('width', 0) >= 960:
                    used.add(str(h['id']))
                    return VideoAsset(v['url'], 'pixabay', str(h['id']), 'Pixabay Content License')
    return None

def download(url, path):
    last = None
    for _ in range(3):
        try:
            with _session.get(url, stream=True, timeout=180) as r:
                r.raise_for_status()
                with open(path, 'wb') as f:
                    for chunk in r.iter_content(1024 * 256):
                        f.write(chunk)
            return
        except requests.RequestException as e:
            last = e
    raise RuntimeError('Не удалось скачать клип: %r' % last)
