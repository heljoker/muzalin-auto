"""Bind private upload to a reviewed, immutable preview. No new voice or video encode."""
import hashlib
import json
from pathlib import Path
import shutil

import common
import pipeline
import short_audio


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tracks(folder):
    manifest = folder / 'tracks.json'
    if not manifest.is_file():
        return []
    records = json.loads(manifest.read_text(encoding='utf-8'))
    if not isinstance(records, list):
        raise ValueError('Invalid music catalog')
    return [r for r in records if isinstance(r, dict) and short_audio.cleared(folder, r)]


def process(job, cfg, out, draft_id):
    common.set_stage('restore_mix')
    source = job.get('mix_run')
    if source:
        if type(source) is not int or source <= 0:
            raise ValueError('Invalid preview run')
        folder = out / 'previous'
        common.gh('run', 'download', str(source), '-n', 'worker-output', '-D', str(folder), timeout=300)
        receipt = json.loads((folder / 'result.json').read_text())
        meta = receipt['meta']
        if (receipt.get('ok') is not True or receipt.get('job_id') != job['id']
                or receipt.get('mode') != 'render' or meta.get('draft_id') != draft_id
                or meta.get('mix_hash') != job.get('mix_hash')
                or digest(folder / 'preview.mp4') != meta['mix_hash']
                or digest(folder / 'narration.mp3') != meta['voice_hash']):
            raise ValueError('Preview does not match this draft')
        # Restoring a preview starts a fresh worker, which may not have FFmpeg.
        pipeline.ensure_ffmpeg()
        shutil.move(folder / 'narration.mp3', out / 'narration.mp3')
        shutil.move(folder / 'preview.mp4', out / 'final.mp4')
        shutil.rmtree(folder)
    else:
        meta = pipeline.render_draft(job, cfg, out)
        meta['draft_id'] = draft_id
        meta['voice_hash'] = digest(out / 'narration.mp3')
    catalog = common.ROOT / 'music'
    available = tracks(catalog)
    video = out / 'final.mp4'
    settings = cfg['short']
    if job.get('approve_mix'):
        if (not source or job['approve_mix'] != meta['mix_hash']
                or (meta['track'] and meta['track'] not in available)
                or (not meta['track'] and not meta.get('voice_only'))):
            raise ValueError('Mix approval missing or rights changed')
        duration = pipeline.verify_video(video, settings['min_seconds'], settings['max_seconds'],
                                         settings['width'], settings['height'], 29.5)
        script = dict(job['draft'])
        if meta['track']:
            script['description'] += '\n' + meta['track']['attribution']
        common.set_stage('youtube_upload')
        meta['video_id'] = pipeline.yt.upload(video, script, cfg, job_id=job['id'],
                                             receipt_path=out / 'upload_receipt.json', duration_seconds=duration)
        meta['preview_path'] = str(video)
        meta['review_mix'] = False
        return meta
    common.set_stage('mix_preview')
    level = job.get('mix_level', -21)
    index = job.get('mix_index', 0)
    entry = available[index % len(available)] if available and not job.get('voice_only') else None
    preview = out / 'preview.mp4'
    if entry:
        result = short_audio.remix(video, out / 'narration.mp3', catalog, entry, preview, level)
        entry = result['track']
    elif not source:
        video.replace(preview)
    else:
        short_audio.remix(video, out / 'narration.mp3', catalog, None, preview, level)
    if preview.stat().st_size >= 48000000:
        raise ValueError('Preview exceeds Telegram transfer budget')
    meta.update(review_mix=True, track=entry, mix_hash=digest(preview), mix_level=level,
                mix_index=index, voice_only=bool(job.get('voice_only')), track_count=len(available),
                preview_path=str(preview))
    return meta
