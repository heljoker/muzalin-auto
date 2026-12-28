# Сборка ролика: клипы -> нарезка под озвучку -> склейка -> голос + субтитры (+ музыка).
import json
import subprocess
import math
from hashlib import file_digest

from shot_beats import plan
from shot_type import append_type, select_type
from concurrent.futures import ThreadPoolExecutor

from common import NL, ROOT, log, set_stage, increment_usage
from footage import download, find_clip
from mechanism import SIMPLE_INSERT_SECONDS, append_mechanisms, mechanism_for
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


def _search_assets(scenes, orientation, width, cfg, frame_counts=None, rich=None, approved_stills=None, typography=None):
    assets, reasons, used = [], [], set()
    for index, scene in enumerate(scenes):
        reason = ''
        asset = None
        mode = mechanism_for(scene) if orientation == 'portrait' else None
        if typography and index in typography:
            reason = "type_overlay"
        elif approved_stills and scene.get('visual_query') in approved_stills:
            reason = 'approved_still'
        elif rich and index in rich:
            reason = 'rich_cutaway'
        elif mode and mode != 'capacitive_touch' and (frame_counts is None or frame_counts[index] <= round(SIMPLE_INSERT_SECONDS * FPS)):
            reason = 'mechanism_cutaway'
        elif not mode and scene.get('visual_type') == 'infographic':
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


def _portrait_shots(scenes, durs, words):
    expanded, lengths, parents = [], [], []
    elapsed = 0.
    for i, (scene, duration) in enumerate(zip(scenes, durs)):
        end = elapsed + duration
        local = [(word, start-elapsed, min(stop, end)-elapsed)
                 for word, start, stop in words if elapsed <= start < end and stop <= end + .001]
        if isinstance(scene.get('storyboard'), list) and not mechanism_for(scene):
            for shot in plan(local, duration, scene['storyboard'], scene.get('visual_query', '')):
                expanded.append(dict(scene, narration=shot['phrase'] or scene['narration'],
                                     visual_query=shot['query'], shot_prompt=shot['prompt'],
                                     visual_type='realistic', mechanism=None,
                                     typography=shot.get('typography')))
                lengths.append(shot['end']-shot['start'])
                parents.append(i)
        else:
            expanded.append(scene)
            lengths.append(duration)
            parents.append(i)
        elapsed = end
    return expanded, lengths, parents


def build_video(scenes, durs, workdir, fmt, orientation, cfg, prepare_captions=None, *, words=None, approved_stills=None):
    W, H = fmt['width'], fmt['height']
    palette = get_palette(cfg)
    if not scenes or len(scenes) != len(durs) or any(
            not math.isfinite(d) or d <= 0 for d in durs):
        raise ValueError('Каждая сцена должна иметь положительную длительность озвучки')
    parents = list(range(len(scenes)))
    if orientation == 'portrait' and words is not None:
        scenes, durs, parents = _portrait_shots(scenes, durs, words)
    approved_stills = approved_stills or {}
    set_stage('search_video_assets')
    frame_counts = list(_scene_frame_counts(durs))
    rich = {}
    if orientation == 'portrait':
        from rich_device import RICH_FRAMES
        offsets = {}
        remaining = RICH_FRAMES
        for i, (scene, count) in enumerate(zip(scenes, frame_counts)):
            mode = mechanism_for(scene)
            if mode in ('heat_pump_cycle','capacitive_touch') and count <= remaining:
                first = offsets.get(mode, 0)
                rich[i] = mode, first
                offsets[mode] = first + count
                remaining -= count
    typography = {}
    if orientation == 'portrait' and words and prepare_captions is not None:
        elapsed, used_phrases = 0., set()
        for i, (scene, duration) in enumerate(zip(scenes, durs)):
            end = elapsed + duration
            phrase = ' '.join(scene.get('narration', '').casefold().split())
            if scene.get('shot_prompt') and phrase not in used_phrases and i not in rich:
                variant = scene.get('typography')
                selected = select_type(variant, words, elapsed, end)
                if selected:
                    typography[i] = (variant, selected, end)
                    used_phrases.add(phrase)
            elapsed = end
    assets, reasons = _search_assets(scenes, orientation, W, cfg, frame_counts, rich,
                                     approved_stills, typography)

    set_stage('download_video_assets')
    clips = {}
    jobs = [(i, asset) for i, asset in enumerate(assets) if asset]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(i, pool.submit(download, asset.url, workdir / ('c%02d.mp4' % i))) for i, asset in jobs]
        for i, fut in futures:
            try:
                fut.result()
                clips[i] = 'c%02d.mp4' % i
                increment_usage('video_assets_downloaded')
            except Exception as exc:
                reasons[i] = 'download_failed'
                increment_usage('video_asset_download_failures')
                log('Клип сцены', i, 'не скачан:', type(exc).__name__)

    set_stage('render_scene_segments')
    parts, evidence, seen_hashes, seen_sources = [], {}, set(), set()
    vf = 'scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,fps=%d,setsar=1' % (W, H, W, H, FPS)
    for i, frames in enumerate(frame_counts):
        out = 's%02d.mp4' % i
        # Explicit frame counts align picture cuts with the TTS timeline.
        encoding = ['-frames:v', str(frames), '-an', '-c:v', 'libx264', '-preset', 'ultrafast',
                    '-crf', '20', '-pix_fmt', 'yuv420p', out]
        still = approved_stills.get(scenes[i].get('visual_query')) if orientation == 'portrait' and i not in typography else None
        local = still[1] if still else workdir / clips[i] if i in clips else None
        source_id = still[0] if still else (assets[i].provider, assets[i].asset_id) if i in clips else None
        if local is not None and orientation == 'portrait':
            with open(local, 'rb') as media:
                digest = file_digest(media, 'sha256').hexdigest()
            if source_id in seen_sources or digest in seen_hashes:
                clips.pop(i, None)
                still = None
                reasons[i] = 'duplicate_asset'
            else:
                evidence[i] = digest
        if still:
            try:
                scale = f'scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2}'
                zoom = f"zoompan=z='1+0.04*(1-cos(PI*on/{max(1, frames-1)}))/2':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={frames}:s={W}x{H}:fps={FPS},setsar=1"
                run(['ffmpeg', '-y', '-i', str(local), '-vf', scale+','+zoom] + encoding, workdir)
            except RuntimeError:
                reasons[i] = 'still_render_failed'
            else:
                clips[i] = out
                seen_sources.add(source_id)
                seen_hashes.add(evidence[i])
                parts.append(out)
                continue
        if i in clips:
            try:
                run(['ffmpeg', '-y', '-stream_loop', '-1', '-i', clips[i], '-vf', vf] + encoding, workdir)
            except RuntimeError:
                # A corrupt/truncated stock clip must not kill the whole video.
                reasons[i] = 'render_failed'
                clips.pop(i)
                increment_usage('video_asset_render_failures')
                log('Клип сцены', i, 'не декодируется; использую фон')
        if i in clips and i in evidence:
            seen_sources.add(source_id)
            seen_hashes.add(evidence[i])
        if i in rich:
            from rich_device import render_segment
            mode, first = rich[i]
            render_segment(workdir / out, W, H, first, frames, mode=mode)
        elif i not in clips:
            log('Сцена', i, ': фирменный анимированный фон (' + reasons[i] + ')')
            source, filters = background_filters(W, H, palette, i)
            run(['ffmpeg', '-y', '-f', 'lavfi', '-i', source, '-vf', filters] + encoding, workdir)
        parts.append(out)

    # Record the sources actually encoded, including failed stock renders.
    increment_usage('graphic_scenes', len(scenes) - len(clips))
    (workdir / 'asset_manifest.json').write_text(json.dumps([
        {'scene': parents[i], 'shot': i, 'duration': durs[i], 'query': sc.get('visual_query', ''),
         'sha256': evidence.get(i) if i in clips else None, 'visual_type': sc.get('visual_type', 'realistic'),
         'provider': 'approved_still' if i in clips and not assets[i] else assets[i].provider if i in clips else 'generated_graphic',
         'asset_id': approved_stills[sc['visual_query']][0] if i in clips and not assets[i] else assets[i].asset_id if i in clips else 'scene-%02d' % i,
         'license': 'User-approved fixture' if i in clips and not assets[i] else assets[i].license_name if i in clips else 'Original muzalinAI graphic',
         'source_url': assets[i].url if i in clips and assets[i] else '',
         'fallback_reason': '' if i in clips or i in typography else reasons[i],
         'typography': typography[i][0] if i in typography else None,
         'storyboard_status': ('validated_span' if sc.get('shot_prompt') else 'fallback_span')
                              if 'shot_prompt' in sc else 'scene',
         'visual_gap_seconds': (max(0, round(durs[i] - (SIMPLE_INSERT_SECONDS if mechanism_for(sc) not in (None, 'capacitive_touch') else 0), 3))
                                if orientation == 'portrait' and i not in clips and i not in rich and i not in typography else 0)}
        for i, sc in enumerate(scenes)
    ], ensure_ascii=False, indent=2), encoding='utf-8')
    set_stage('concatenate_scene_segments')
    (workdir / 'video_list.txt').write_text(NL.join('file ' + p for p in parts), encoding='utf-8')
    run(['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', 'video_list.txt', '-c', 'copy', 'silent.mp4'], workdir)

    # Финальный проход: субтитры + голос (+ тихая фоновая музыка, если задана)
    if prepare_captions is not None:
        set_stage('prepare_kinetic_subtitles')
        prepare_captions(set(parents) - {parents[i] for i in clips.keys() | typography.keys()})
    if orientation == 'portrait' and prepare_captions is not None:
        append_mechanisms(workdir / 'subs.ass', [scene if i not in clips and i not in rich else {}
                          for i, scene in enumerate(scenes)], durs, W, H, palette)
    if typography:
        append_type(workdir / 'subs.ass', typography.values(), W, H, palette)
    set_stage('encode_final_video')
    cmd = ['ffmpeg', '-y', '-i', 'silent.mp4', '-i', 'narration.mp3']
    fc = '[0:v]ass=subs.ass[v]'
    amap = '1:a'
    music = cfg.get('music_file')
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
