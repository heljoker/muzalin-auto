# Поиск и скачивание видеоклипов на Pixabay (Pexels закрыл выдачу ключей).
import requests

from common import env, log

HEADERS = {'User-Agent': 'muzalinAI-bot/1.0'}

def _is_vertical(hit):
    v = hit['videos'].get('medium') or hit['videos'].get('small') or {}
    return v.get('height', 0) > v.get('width', 0)

def find_clip(query, orientation, target_width, used):
    key = env('PIXABAY_API_KEY')
    want_vertical = (orientation == 'portrait')
    # Если по точному запросу пусто, пробуем упрощённый и общий
    for q in [query, ' '.join(query.split()[:2]), 'nature']:
        r = requests.get('https://pixabay.com/api/videos/', headers=HEADERS, timeout=30,
                         params={'key': key, 'q': q[:100], 'per_page': 30, 'safesearch': 'true'})
        if r.status_code != 200:
            log('Pixabay вернул', r.status_code, 'на запрос', q)
            continue
        hits = r.json().get('hits', [])
        # Клипы нужной ориентации вперёд (сортировка стабильная: порядок популярности внутри групп сохраняется)
        hits.sort(key=lambda h: _is_vertical(h) != want_vertical)
        for h in hits:
            if h['id'] in used:
                continue    # один и тот же клип дважды не берём
            vertical = _is_vertical(h)
            # Горизонтальный клип в вертикальном кадре сильно увеличивается: берём 4K (large), если он есть
            order = ['large', 'medium'] if (want_vertical and not vertical) else ['medium', 'large']
            for size in order:
                v = h['videos'].get(size) or {}
                if v.get('url') and v.get('width', 0) >= 960:
                    used.add(h['id'])
                    return v['url']
    return None

def download(url, path):
    with requests.get(url, headers=HEADERS, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(path, 'wb') as f:
            for chunk in r.iter_content(1024 * 256):
                f.write(chunk)

