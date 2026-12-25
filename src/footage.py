# Поиск и скачивание видеоклипов на Pixabay (Pexels закрыл выдачу ключей).
import hashlib
import json
import os
import time
from pathlib import Path

import requests

from common import ROOT, env, log, increment_usage
from video_providers import VideoAsset, registry, validate_asset

HEADERS = {'User-Agent': 'muzalinAI-bot/1.0'}
CACHE_DIR = ROOT / '.cache' / 'pixabay'
CACHE_TTL = 24 * 60 * 60
_session = requests.Session()
_session.headers.update(HEADERS)

def _is_vertical(hit):
    v = hit['videos'].get('medium') or hit['videos'].get('small') or {}
    return v.get('height', 0) > v.get('width', 0)


def _cached_hits(query, key):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / (hashlib.sha256(query.casefold().encode('utf-8')).hexdigest() + '.json')
    try:
        cached = json.loads(cache_file.read_text(encoding='utf-8'))
        if time.time() - float(cached.get('saved_at', 0)) < CACHE_TTL and isinstance(cached.get('hits'), list):
            increment_usage('pixabay_cache_hits')
            return cached['hits']
    except (OSError, ValueError, TypeError):
        pass
    if not key:
        return []
    increment_usage('pixabay_cache_misses')
    increment_usage('pixabay_api_requests')
    try:
        response = _session.get('https://pixabay.com/api/videos/', timeout=30,
                                params={'key': key, 'q': query[:100], 'per_page': 30, 'safesearch': 'true'})
        response.raise_for_status()
        hits = response.json().get('hits', [])
        cache_file.write_text(json.dumps({'saved_at': time.time(), 'hits': hits}), encoding='utf-8')
        return hits
    except Exception as exc:
        log('Pixabay недоступен:', repr(exc)[:120])
        return []

def find_clip(query, orientation, target_width, used, cfg=None):
    increment_usage('video_search_queries')
    video_cfg = (cfg or {}).get('video_sources') or {}
    provider_name = str(video_cfg.get('ai_provider') or os.environ.get('VIDEO_PROVIDER', '')).strip()
    provider = registry.get(provider_name) if video_cfg.get('ai_provider_enabled') is True and provider_name else None
    if video_cfg.get('ai_provider_enabled') is True and provider_name and provider is None:
        log('AI video provider %s не зарегистрирован; использую Pixabay.' % provider_name)
    if provider:
        try:
            asset = provider.search(query, orientation, target_width, used)
            if asset:
                increment_usage('video_assets_found')
                return validate_asset(asset)
        except Exception as e:
            increment_usage('video_provider_fallbacks')
            log('AI video provider %s недоступен; переключаюсь на Pixabay: %r' % (provider_name, e)[:180])
    key = env('PIXABAY_API_KEY')
    want_vertical = (orientation == 'portrait')
    # Если по точному запросу пусто, пробуем упрощённый и общий
    for q in dict.fromkeys([query, ' '.join(query.split()[:2]), 'technology']):
        hits = _cached_hits(q, key)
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
                    increment_usage('video_assets_found')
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
            increment_usage('video_assets_downloaded')
            return
        except requests.RequestException as e:
            last = e
    increment_usage('video_asset_download_failures')
    raise RuntimeError('Не удалось скачать клип: %r' % last)
