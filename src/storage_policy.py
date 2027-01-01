"""Read-only quota, retention and media reports over verified manifest entries."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from io import BytesIO
import re

# Days, with a conservative upper bound for each class by default.
DAYS = {'temporary': 1, 'preview': 3, 'image': 14, 'final': 30}


def _expired(row, now, days):
    category = row.get('retention_class')
    if (category not in DAYS or row.get('active') is not False
            or row.get('pinned') or row.get('recovery_required') is not False
            or row.get('verification_status') != 'verified'):
        return False
    field = {'temporary': 'creation_time', 'preview': 'approved_at'}.get(category, 'completed_at')
    try:
        start = datetime.fromisoformat(row[field].replace('Z', '+00:00'))
        return start + timedelta(days=days[category]) <= now
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


def report(quota, rows, *, now=None, retention=None):
    """Use total account usage including trash. Unknown limits remain unknown."""
    now = now or datetime.now(timezone.utc)
    days = {**DAYS, **(retention or {})}
    for key, value in days.items():
        if key not in DAYS or not isinstance(value, int) or value < 1:
            raise ValueError('Invalid retention period')
    result = {key: int(quota[key]) if quota.get(key) is not None else None
              for key in ('limit', 'usage', 'usageInDrive', 'usageInDriveTrash')}
    limit, usage = result['limit'], result['usage']
    free = percent = jobs_left = None
    level = 'unknown'
    if limit and usage is not None:
        free = max(0, limit - usage)
        percent = 100 * usage / limit
        level = next(label for boundary, label in (
            (95, 'critical'), (85, 'restrict'), (75, 'cleanup'),
            (60, 'forecast'), (0, 'normal')) if percent >= boundary)

    # A shared or versioned reference can veto a candidate. Count physical bytes once.
    files = defaultdict(list)
    for row in rows:
        if row.get('file_id'):
            files[row['file_id']].append(row)
    candidates = []
    candidate_bytes = 0
    sizes = defaultdict(int)
    completed = set()
    for file_id, refs in files.items():
        if all(_expired(r, now, days) for r in refs):
            candidates.append(file_id)
            candidate_bytes += int(refs[0]['byte_size'])
        for row in refs:
            if row.get('completed_at') and row.get('verification_status') == 'verified':
                sizes[row['job_id']] += int(row['byte_size'])
                if row.get('retention_class') == 'final':
                    completed.add(row['job_id'])
                break
    total = sum(sizes[job] for job in completed)
    if total and free is not None:
        jobs_left = free * len(completed) // total
    return dict(result, free=free, percent=percent, level=level, jobs_left=jobs_left,
                dry_run=True, candidates=candidates, candidate_bytes=candidate_bytes)


def dhash(image_bytes):
    """64-bit horizontal difference hash for review hints only."""
    from PIL import Image, ImageOps
    with Image.open(BytesIO(image_bytes)) as image:
        gray = ImageOps.exif_transpose(image).convert('L').resize((9, 8), Image.Resampling.LANCZOS)
        pixels = gray.load()
        value = 0
        for y in range(8):
            for x in range(8):
                value = (value << 1) | (pixels[x, y] > pixels[x + 1, y])
        return f'{value:016x}'


def catalog(rows, threshold=6):
    """Return advisory pairs with Drive IDs. Never reject or mutate an asset."""
    if not isinstance(threshold, int) or not 0 <= threshold <= 64:
        raise ValueError('Expected Hamming distance in [0,64]')
    assets, duplicates, similar = [], [], []
    exact, visual, seen = {}, [], set()
    for row in rows:
        key = row['file_id']
        if key in seen:
            continue
        seen.add(key)
        asset = {field: row.get(field) for field in (
            'file_id', 'asset_id', 'source', 'description', 'sha256', 'perceptual_hash',
            'style', 'theme', 'creation_time', 'job_id', 'verification_status', 'usage_terms')}
        assets.append(asset)
        sha = asset['sha256']
        if not re.fullmatch('[a-f0-9]{64}', sha or ''):
            continue
        if sha in exact:
            duplicates.append((exact[sha], key))
            continue
        exact[sha] = key
        phash = asset['perceptual_hash']
        if re.fullmatch('[a-fA-F0-9]{16}', phash or ''):
            value = int(phash, 16)
            for other, previous in visual:
                distance = (value ^ previous).bit_count()
                if distance <= threshold:
                    similar.append((other, key, distance))
            visual.append((key, value))
    return dict(assets=assets, duplicates=duplicates, similar=similar)
