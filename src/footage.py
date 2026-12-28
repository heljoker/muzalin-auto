# Поиск и скачивание видеоклипов на Pixabay (Pexels закрыл выдачу ключей).
import hashlib
import json
import os
import time
from pathlib import Path

import requests

from common import ROOT, log, increment_usage
from video_providers import VideoAsset, registry, validate_asset
from visual_terms import matches_subject_phrase, terms

HEADERS = {'User-Agent': 'muzalinAI-bot/1.0'}
CACHE_DIR = ROOT / '.cache' / 'pixabay'
CACHE_TTL = 24 * 60 * 60
_blocked_until = 0.0
_session = requests.Session()
_session.headers.update(HEADERS)

def _is_vertical(hit):
    v = hit['videos'].get('medium') or hit['videos'].get('small') or {}
    return v.get('height', 0) > v.get('width', 0)


def _cached_hits(query, key):
    global _blocked_until
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / (hashlib.sha256(query.casefold().encode('utf-8')).hexdigest() + '.json')
    try:
        cached = json.loads(cache_file.read_text(encoding='utf-8'))
        if time.time() - float(cached.get('saved_at', 0)) < CACHE_TTL and isinstance(cached.get('hits'), list):
            increment_usage('pixabay_cache_hits')
            return cached['hits']
    except (OSError, ValueError, TypeError):
        pass
    if not key or time.monotonic() < _blocked_until:
        return []
    increment_usage('pixabay_cache_misses')
    increment_usage('pixabay_api_requests')
    try:
        response = _session.get('https://pixabay.com/api/videos/', timeout=30,
                                params={'key': key, 'q': query[:100], 'per_page': 30, 'safesearch': 'true'})
        if response.status_code == 429:
            # Stop making uncached searches during this render's cooldown.
            try:
                cooldown = max(60, int(response.headers.get('Retry-After', '60')))
            except (ValueError, TypeError):
                cooldown = 60
            _blocked_until = time.monotonic() + cooldown
            log('Pixabay: лимит API; временно использую кеш и графические сцены.')
            return []
        if response.status_code in (401, 403):
            _blocked_until = float('inf')  # credentials/permission will not change in this worker
            log('Pixabay: нет доступа к API; использую кеш и графические сцены.')
            return []
        response.raise_for_status()
        hits = response.json().get('hits', [])
        if not isinstance(hits, list):
            raise ValueError('Invalid Pixabay response')
        try:
            cache_file.write_text(json.dumps({'saved_at': time.time(), 'hits': hits}), encoding='utf-8')
        except OSError:
            log('Не удалось сохранить кеш Pixabay.')
        return hits
    except Exception as exc:
        # A timeout/server failure should not be repeated for each subsequent scene.
        _blocked_until = time.monotonic() + 60
        log('Pixabay недоступен:', type(exc).__name__)
        return []

def find_clip(query, orientation, target_width, used, cfg=None, *, require_relevance=False, excluded=(), subject=None, subject_phrase=None):
    increment_usage('video_search_queries')
    video_cfg = (cfg or {}).get('video_sources') or {}
    provider_name = str(video_cfg.get('ai_provider') or os.environ.get('VIDEO_PROVIDER', '')).strip()
    provider = registry.get(provider_name) if video_cfg.get('ai_provider_enabled') is True and provider_name else None
    if video_cfg.get('ai_provider_enabled') is True and provider_name and provider is None:
        log('AI video provider %s не зарегистрирован; использую Pixabay.' % provider_name)
    # The optional provider interface has no independently checkable subject metadata.
    if provider and not subject:
        try:
            asset = provider.search(query, orientation, target_width, used)
            if asset and (asset.provider, str(asset.asset_id)) not in excluded:
                increment_usage('video_assets_found')
                return validate_asset(asset)
        except Exception as e:
            increment_usage('video_provider_fallbacks')
            log('AI video provider %s недоступен; переключаюсь на Pixabay: %s' % (provider_name, type(e).__name__))
    key = os.environ.get('PIXABAY_API_KEY', '')
    want_vertical = (orientation == 'portrait')
    # Не подставляем общий запрос technology: он быстро повторяет
    # нерелевантные кадры. При отсутствии точного/упрощённого результата — фон.
    query = str(query or '').strip()
    requested = terms(query) if require_relevance else set()
    for q in dict.fromkeys([query, ' '.join(query.split()[:2])]):
        if not q:
            continue
        hits = _cached_hits(q, key)
        # Клипы нужной ориентации вперёд (сортировка стабильная: порядок популярности внутри групп сохраняется)
        if require_relevance:
            scored = []
            for hit in hits:
                labels = str(hit.get('tags') or '')
                if subject_phrase and not matches_subject_phrase(subject_phrase, labels):
                    continue
                tags = terms(labels)
                if not subject or subject & tags:
                    scored.append((max(2, len(requested & tags)) if subject_phrase else len(requested & tags), hit))
            scored.sort(key=lambda entry: (-entry[0], _is_vertical(entry[1]) != want_vertical))
            minimum = min(2, max(1, len(requested)))
            hits = [h for score, h in scored if score >= minimum]
        else:
            hits.sort(key=lambda h: _is_vertical(h) != want_vertical)
        for h in hits:
            if str(h['id']) in used or ('pixabay', str(h['id'])) in excluded:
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
            return
        except (requests.RequestException, OSError) as exc:
            last = exc
            Path(path).unlink(missing_ok=True)
    # Count successful/failed downloads in the calling (main) thread.
    raise RuntimeError('Не удалось скачать клип: %s' % type(last).__name__)
