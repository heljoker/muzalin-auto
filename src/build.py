# Сборка ролика: клипы -> нарезка под озвучку -> склейка -> голос + субтитры (+ музыка).
import hashlib
import os
import json
import subprocess
import math
from concurrent.futures import ThreadPoolExecutor

from common import NL, ROOT, log, set_stage, increment_usage
from footage import download, find_clip
from graphics import FPS, background_filters
from visual_style import get_palette

def run(cmd, cwd):
    increment_usage('ffmpeg_commands')
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding='utf-8', errors='replace')
    if p.returncode != 0:
        raise RuntimeError('ffmpeg (exit %d): ' % p.returncode + (p.stderr or p.stdout or '')[-1600:])

def _scene_frame_counts(durs):
    """Round scene boundaries cumulatively, not each scene independently."""
    elapsed, rendered = 0.0, 0
    for i, duration in enumerate(durs):
        elapsed += duration
        end = math.ceil(elapsed * FPS - 1e-8) if i == len(durs) - 1 else round(elapsed * FPS)
        count = max(1, end - rendered)
        yield count
        rendered += count


def _search_assets(scenes, orientation, width, cfg):
    assets, reasons, used = [], [], set()
    for scene in scenes:
        reason = ''
        asset = None
        if scene.get('visual_type') == 'infographic':
            reason = 'infographic'
        else:
            try:
                asset = find_clip(scene.get('visual_query', ''), orientation, width, used, cfg)
                if asset is None:
                    reason = 'stock_unavailable'
            except Exception as exc:
                # Provider failures must not stop rendering; do not log URLs/secrets.
                log('Ошибка поиска видеоматериала:', type(exc).__name__)
                reason = 'search_failed'
        assets.append(asset)
        reasons.append(reason)
    return assets, reasons


def build_video(scenes, durs, workdir, fmt, orientation, cfg, prepare_captions=None):
    W, H = fmt['width'], fmt['height']
    palette = get_palette(cfg)
    if not scenes or len(scenes) != len(durs) or any(
            not math.isfinite(d) or d <= 0 for d in durs):
        raise ValueError('Каждая сцена должна иметь положительную длительность озвучки')
    set_stage('search_video_assets')
    assets, reasons = _search_assets(scenes, orientation, W, cfg)

    set_stage('download_video_assets')
    clips, fingerprints = {}, {}
    jobs = [(i, asset) for i, asset in enumerate(assets) if asset]
    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        futures = [(i, pool.submit(download, asset.url, workdir / ('c%02d.mp4' % i))) for i, asset in jobs]
        for i, fut in futures:
            try:
                fut.result()
                filename = 'c%02d.mp4' % i
                with (workdir / filename).open('rb') as source:
                    digest = hashlib.file_digest(source, 'sha256').hexdigest()
                if digest in fingerprints.values():
                    reasons[i] = 'duplicate_content'
                    continue
                fingerprints[i] = digest
                clips[i] = filename
                increment_usage('video_assets_downloaded')
            except Exception as exc:
                reasons[i] = 'download_failed'
                increment_usage('video_asset_download_failures')
                log('Клип сцены', i, 'не скачан:', type(exc).__name__)

    set_stage('render_scene_segments')
    parts = []
    vf = 'scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,fps=%d,setsar=1' % (W, H, W, H, FPS)
    for i, frames in enumerate(_scene_frame_counts(durs)):
        out = 's%02d.mp4' % i
        # Explicit frame counts align picture cuts with the TTS timeline.
        encoding = ['-frames:v', str(frames), '-an', '-c:v', 'libx264', '-preset', 'ultrafast',
                    '-crf', '20', '-pix_fmt', 'yuv420p', out]
        if i in clips:
            try:
                run(['ffmpeg', '-y', '-stream_loop', '-1', '-i', clips[i], '-vf', vf] + encoding, workdir)
            except RuntimeError:
                # A corrupt/truncated stock clip must not kill the whole video.
                reasons[i] = 'render_failed'
                clips.pop(i)
                increment_usage('video_asset_render_failures')
                log('Клип сцены', i, 'не декодируется; использую фон')
        if i not in clips:
            log('Сцена', i, ': фирменный анимированный фон (' + reasons[i] + ')')
            source, filters = background_filters(W, H, palette, i)
            run(['ffmpeg', '-y', '-f', 'lavfi', '-i', source, '-vf', filters] + encoding, workdir)
        parts.append(out)

    # Record the sources actually encoded, including failed stock renders.
    increment_usage('graphic_scenes', len(scenes) - len(clips))
    (workdir / 'asset_manifest.json').write_text(json.dumps([
        {'scene': i, 'visual_type': sc.get('visual_type', 'realistic'),
         'provider': assets[i].provider if i in clips else 'generated_graphic',
         'asset_id': assets[i].asset_id if i in clips else 'scene-%02d' % i,
         'license': assets[i].license_name if i in clips else 'Original muzalinAI graphic',
         'sha256': fingerprints.get(i, '') if i in clips else '',
         'source_url': assets[i].url.split('?', 1)[0].split('#', 1)[0] if i in clips else '',
         'fallback_reason': reasons[i]}
        for i, sc in enumerate(scenes)
    ], ensure_ascii=False, indent=2), encoding='utf-8')
    set_stage('concatenate_scene_segments')
    (workdir / 'video_list.txt').write_text(NL.join('file ' + p for p in parts), encoding='utf-8')
    run(['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', 'video_list.txt', '-c', 'copy', 'silent.mp4'], workdir)

    # Финальный проход: субтитры + голос (+ тихая фоновая музыка, если задана)
    if prepare_captions is not None:
        set_stage('prepare_kinetic_subtitles')
        prepare_captions(set(range(len(scenes))) - clips.keys())
    set_stage('encode_final_video')
    cmd = ['ffmpeg', '-y', '-i', 'silent.mp4', '-i', 'narration.mp3']
    fc = '[0:v]ass=subs.ass[v]'
    amap = '1:a'
    music = cfg.get('music_file') if orientation != 'portrait' else None
    if music and (ROOT / music).exists():
        cmd += ['-stream_loop', '-1', '-i', str(ROOT / music)]
        fc += ';[2:a]volume=%s[m];[1:a][m]amix=inputs=2:duration=first[a]' % cfg.get('music_volume', 0.1)
        amap = '[a]'
    cmd += ['-filter_complex', fc, '-map', '[v]', '-map', amap, '-c:v', 'libx264', '-preset', 'veryfast',
            '-crf', '23', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
            '-ar', '48000', '-ac', '2', '-shortest',
            '-movflags', '+faststart', 'final.mp4']
    run(cmd, workdir)
    return workdir / 'final.mp4'

def make_preview(workdir, height=480):
    set_stage('encode_telegram_preview')
    # Лёгкая копия для Telegram (лимит бота на файл 50 МБ)
    run(['ffmpeg', '-y', '-i', 'final.mp4', '-vf', 'scale=-2:%d' % height, '-c:v', 'libx264',
         '-preset', 'veryfast', '-crf', '30', '-c:a', 'aac', '-b:a', '96k', 'preview.mp4'], workdir)
    return workdir / 'preview.mp4'


def short_music_preview(workdir, catalog, entry, output, offset_db=-21):
    """Use the existing final picture and original narration for local review."""
    from short_audio import remix
    return remix(workdir / 'final.mp4', workdir / 'narration.mp3', catalog, entry,
                 output, offset_db)
