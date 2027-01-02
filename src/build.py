# Сборка ролика: клипы -> нарезка под озвучку -> склейка -> голос + субтитры (+ музыка).
import hashlib
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
import os
import json
import subprocess
import math
from concurrent.futures import ThreadPoolExecutor

from common import NL, ROOT, log, set_stage, increment_usage
from footage import download, find_clip
from local_video import LocalVideoLibrary
from graphics import FPS, RICH_FRAMES, ZIGBEE_FRAMES, background_filters
from visual_style import get_palette
from mechanism import RICH_MODES, SIMPLE_INSERT_SECONDS, append_mechanisms, mechanism_for
from shot_beats import plan
from shot_type import append_type, select_type
from visual_terms import opening_subject, spoken_query, terms

def mac_font():
    if sys.platform == 'darwin':
        for folder in (Path.home() / 'Library/Fonts', Path('/Library/Fonts')):
            font = folder / 'DejaVuSans-Bold.ttf'
            if font.is_file():
                return font


@contextmanager
def caption_filter(workdir):
    # CoreText may not discover a user font in an isolated HOME.
    font = mac_font()
    if not font:
        yield 'ass=subs.ass'
        return
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        folder = Path(tmp)
        (folder / font.name).symlink_to(font)
        yield 'ass=subs.ass:fontsdir=' + folder.name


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


def _digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def keep_cached_scene(path, cfg):
    if not cfg.get('local_scene_cache') is True or os.getenv('GITHUB_ACTIONS'):
        return False
    return path.is_file() and not path.is_symlink() and (
        path.name in {'asset_manifest.json', 'scene_history.jsonl'} or
        (path.suffix == '.mp4' and path.stem.startswith('s') and path.stem[1:].isdigit()))


def _render_segment(workdir, cmd, asset_hash, previous):
    """Reuse only verified silent segments in this single job's local directory."""
    if previous is None:
        run(cmd, workdir)
        return {}
    # Version plus exact filters, frame count, encoder flags and input bytes.
    key = hashlib.sha256(json.dumps([1, cmd, asset_hash]).encode()).hexdigest()
    segment = workdir / cmd[-1]
    hit = (previous.get('key') == key and segment.is_file()
           and _digest(segment) == previous.get('segment_sha256'))
    if not hit:
        run(cmd, workdir)
    return {'key': key, 'segment_sha256': previous['segment_sha256'] if hit else _digest(segment),
            'reused': hit}


def _search_assets(scenes, orientation, width, cfg, graphic_reasons=None, excluded=(),
                   library=None, blocked_hashes=()):
    assets, reasons, used = [], [], set()
    timed = graphic_reasons is not None
    graphic_reasons = graphic_reasons or {}
    local_ids, local_hashes = set(), set(blocked_hashes)
    plates = set()
    for index, scene in enumerate(scenes):
        reason = ''
        asset = None
        if index in graphic_reasons:
            reason = graphic_reasons[index]
        elif scene.get('_visual_query_gap'):
            reason = 'spoken_visual_query_unavailable'
        elif scene.get('_opening_subject') == set():
            reason = 'opening_subject_unverified'
        elif scene.get('visual_type') == 'infographic' and scene.get('art_direction') != 'brand_anime' and not (
                timed and mechanism_for(scene)):
            reason = 'infographic'
        else:
            try:
                options = {'require_relevance': True} if orientation == 'portrait' or timed else {}
                if excluded:
                    options['excluded'] = excluded
                query = scene.get('visual_query', '')
                subject = scene.get('_opening_subject')
                if subject:
                    options['subject'] = subject
                anime = scene.get('art_direction') == 'brand_anime'
                if library:
                    # Only the approved float assembly can reuse its plate across anime inserts.
                    rig = scene.get('_motion_request', {}).get('rig')
                    allowed = local_hashes - plates if rig else local_hashes
                    motion = scene.get('_motion_request')
                    asset = library.search(query, orientation, local_ids, excluded, allowed,
                                           subject=subject, style='brand_anime' if anime else None,
                                           motion=motion, bound=cfg.get('_bound_art') is not None)
                    if rig and asset:
                        plate = _digest(asset.local_path)
                        local_hashes.add(plate)
                        plates.add(plate)
                sources = cfg.get('video_sources') or {}
                strict_anime = isinstance(sources, dict) and sources.get('brand_anime_only') is True
                if asset is None and not strict_anime and (not anime or scene.get('visual_type') != 'infographic'):
                    asset = find_clip(query, orientation, width, used, cfg, **options)
                if asset is None:
                    reason = ('brand_anime_unavailable' if anime else
                              'opening_subject_media_unavailable' if subject else 'stock_unavailable')
            except Exception as exc:
                # Provider failures must not stop rendering; do not log URLs/secrets.
                log('Ошибка поиска видеоматериала:', type(exc).__name__)
                reason = 'search_failed'
        assets.append(asset)
        reasons.append(reason)
    return assets, reasons


def _visual_shots(scenes, durs, words, title="", *, anime_only=False):
    expanded, lengths, parents = [], [], []
    elapsed = 0.
    for i, (scene, duration) in enumerate(zip(scenes, durs)):
        end = elapsed + duration
        local = [(word, start-elapsed, min(stop, end)-elapsed)
                 for word, start, stop in words if elapsed <= start < end and stop <= end + .001]
        query = scene.get('visual_query', '')
        mode = None if anime_only else mechanism_for(scene)
        if mode == 'zigbee_mesh' and duration < 8:
            mode = None
            scene = dict(scene, mechanism=None)
        spoken = scene.get('narration', '')
        subject = opening_subject(title, spoken, query) if i == 0 else None
        mechanism_end = duration
        if mode == 'zigbee_mesh':
            # The authored eight-second sequence must include the delivery and result.
            mechanism_end = 8.
            first_words = [(word, start, min(stop, mechanism_end)) for word, start, stop in local
                           if start < mechanism_end]
            shots = plan(first_words, mechanism_end, None, query)
            if duration > mechanism_end:
                tail = [(word, start-mechanism_end, stop-mechanism_end)
                        for word, start, stop in local if start >= mechanism_end]
                shots += [dict(shot, start=shot['start']+mechanism_end, end=shot['end']+mechanism_end)
                          for shot in plan(tail, duration-mechanism_end, None, query)]
        else:
            shots = plan(local, duration, None if mode else scene.get('storyboard'), query)
        seen_queries = set()
        for index, shot in enumerate(shots):
            shot_subject = subject
            if i == 0 and not shot_subject and shot['prompt']:
                shot_subject = opening_subject(title, shot['phrase'], shot['query'])
            row = dict(scene, _opening_subject=shot_subject,
                       _technical_visual=bool(scene.get('mechanism')) or scene.get('visual_type') == 'infographic')
            if len(shots) > 1 and shot['phrase']:
                row['narration'] = shot['phrase']
            if mode and shot['end'] <= mechanism_end and (index == 0 or mode in RICH_MODES):
                row['_mechanism_narration'] = spoken
            elif mode:
                row['mechanism'] = None
            if shot['prompt']:
                row.update(visual_type='realistic', mechanism=None,
                           shot_prompt=shot['prompt'], typography=shot.get('typography'))
            row['visual_query'] = shot['query']
            if not shot['prompt'] and len(shots) > 1:
                anchor = subject or opening_subject(title, spoken, query)
                candidate = spoken_query(shot['phrase'], spoken, anchor, query)
                if not candidate or candidate in seen_queries:
                    row.update(visual_query='', _visual_query_gap=True)
                else:
                    seen_queries.add(candidate)
                    row['visual_query'] = candidate
            if row['visual_query'] and shot_subject and not shot_subject & terms(row['visual_query']):
                # Keep the anchor even when the provider shortens the query.
                row['visual_query'] = min(shot_subject) + ' ' + row['visual_query']
            expanded.append(row)
            lengths.append(shot['end']-shot['start'])
            parents.append(i)
        elapsed = end
    return expanded, lengths, parents


def build_video(scenes, durs, workdir, fmt, orientation, cfg, prepare_captions=None, *,
                words=None, recent=(), title="", still_source=None):
    W, H = fmt['width'], fmt['height']
    palette = get_palette(cfg)
    if not scenes or len(scenes) != len(durs) or any(
            not math.isfinite(d) or d <= 0 for d in durs):
        raise ValueError('Каждая сцена должна иметь положительную длительность озвучки')
    sources = cfg.get('video_sources') or {}
    recovery = cfg.get('_visual_recovery') is True
    anime_only = not recovery and isinstance(sources, dict) and sources.get('brand_anime_only') is True
    remotion = anime_only and sources.get('anime_renderer') == 'remotion'
    if anime_only and words is None:
        raise ValueError('Фирменное аниме требует сохранённых таймингов речи')
    semantic = remotion and sources.get('semantic_motion') is True
    library = LocalVideoLibrary.from_config(cfg, workdir) if words is not None and not recovery else None
    planned = words is not None
    parents = list(range(len(scenes)))
    if semantic:
        if library is None or not any(row.get('style') == 'brand_anime' and row.get('orientation') == orientation
                                      and isinstance(row.get('motion'),dict) for row in library.clips):
            raise ValueError('Нет утверждённого слоистого аниме-каталога для этого формата')
        from semantic_motion import prepare, restore
        bound = cfg.get('_bound_art')
        if bound is None:
            set_stage('plan_semantic_visuals')
            scenes, durs, parents = prepare(scenes, durs, words, cfg)
        else:
            if orientation == 'portrait':
                from motion_director import validate_bound
                validate_bound(bound[0], words, FPS)
            scenes, durs, parents = restore(scenes, durs, bound)
    elif planned:
        scenes, durs, parents = _visual_shots(scenes, durs, words, title, anime_only=anime_only)
    if anime_only:
        # Technical motion clips are curated anime assets too. No legacy graphics or stock fallback.
        scenes = [dict(scene, art_direction='brand_anime') for scene in scenes]
    counts = list(_scene_frame_counts(durs))
    rich, typography, graphic_reasons = {}, {}, {}
    fallback_type = {}
    if planned and prepare_captions is not None and not anime_only:
        remaining = RICH_FRAMES
        offsets, used_phrases = {}, set()
        mesh_parent = None
        elapsed = 0.
        for i, (scene, count, duration) in enumerate(zip(scenes, counts, durs)):
            mode = mechanism_for(scene)
            end = elapsed + duration
            phrase = ' '.join(scene.get('narration', '').casefold().split())
            first = offsets.get(mode, 0)
            limit = ZIGBEE_FRAMES if mode == 'zigbee_mesh' else RICH_FRAMES
            if mode == 'zigbee_mesh' and mesh_parent is None and remaining >= ZIGBEE_FRAMES:
                mesh_parent = parents[i]
            permitted = mode != 'zigbee_mesh' or mesh_parent == parents[i]
            if permitted and mode in RICH_MODES and count <= remaining and first + count <= limit:
                rich[i] = mode, first
                offsets[mode] = first + count
                remaining -= count
                graphic_reasons[i] = 'rich_cutaway'
            elif mode and mode not in ('capacitive_touch', 'zigbee_mesh') and duration <= SIMPLE_INSERT_SECONDS:
                graphic_reasons[i] = 'mechanism_cutaway'
            elif scene.get('shot_prompt') and phrase not in used_phrases:
                variant = scene.get('typography')
                selected = select_type(variant, words, elapsed, end)
                if selected:
                    typography[i] = variant, selected, end
                    used_phrases.add(phrase)
                    graphic_reasons[i] = 'type_overlay'
                else:
                    selected = select_type('sequence', words, elapsed, end)
                    if selected:
                        fallback_type[i] = (phrase, selected, end)
            elapsed = end
    if not recovery:
        set_stage('search_video_assets')
    blocked_ids = {(row[0], row[1]) for row in recent} if planned and not recovery else set()
    blocked_hashes = {row[2] for row in recent} if planned and not recovery else set()
    if recovery:
        # Explicit offline mode. Never consult stock providers or a partial catalog.
        assets = [None] * len(scenes)
        reasons = [graphic_reasons.get(i, 'recovery_graphic') for i in range(len(scenes))]
    elif planned:
        assets, reasons = _search_assets(scenes, orientation, W, cfg, graphic_reasons, blocked_ids,
                                         library, blocked_hashes)
    else:
        assets, reasons = _search_assets(scenes, orientation, W, cfg)

    if anime_only and not semantic and still_source is not None:
        from flux_stills import MAX_JOB_IMAGES, StillUnavailable
        from video_providers import VideoAsset
        from visual_style import ANIME_IMAGE_STYLE

        missing = [i for i, asset in enumerate(assets) if asset is None]
        eligible = [i for i in missing
                    if scenes[i].get('shot_prompt')
                    and terms(scenes[i].get('visual_query', '')) & terms(scenes[i].get('narration', ''))
                    and scenes[i].get('_opening_subject') != set()
                    and not scenes[i].get('_technical_visual')]
        if missing != eligible or len(missing) > MAX_JOB_IMAGES:
            raise ValueError('Сначала дополните каталог аниме: нужны проверенные схемы '
                             'и не более шести недостающих иллюстраций на задание')
        generated = set()
        for i in eligible:
            prompt = scenes[i]['shot_prompt']
            try:
                data, _ = still_source(ANIME_IMAGE_STYLE + ' ' + prompt
                                       + ' No text, labels, arrows or invented internal parts.', orientation)
            except StillUnavailable as exc:
                raise ValueError('Источник аниме недоступен: ' + str(exc)) from None
            content = hashlib.sha256(data).hexdigest()
            key = ('cloudflare_flux', content)
            if key in blocked_ids or content in blocked_hashes or content in generated:
                continue
            generated.add(content)
            still = workdir / f'flux-{i}.image'
            still.write_bytes(data)
            target = workdir / f'flux-{i}.mp4'
            n = counts[i]
            # Bounded centered move. No text or technical movement is inferred from pixels.
            zoom = f"min(1.045,1+on*0.045/{max(1,n-1)})"
            vf_still = (f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,"
                        f"crop={W*2}:{H*2},zoompan=z='{zoom}':x='iw/2-iw/zoom/2':"
                        f"y='ih/2-ih/zoom/2':d={n}:s={W}x{H}:fps={FPS},setsar=1")
            run(['ffmpeg', '-y', '-i', str(still), '-vf', vf_still, '-frames:v',
                 str(n), '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(target)], workdir)
            assets[i] = VideoAsset('', key[0], key[1], 'Cloudflare FLUX generated illustration', target)
            reasons[i] = ''

    if anime_only and any(asset is None for asset in assets):
        missing = ', '.join(str(i+1) for i, asset in enumerate(assets) if asset is None)
        if cfg.get('_bound_art') is not None:
            from art_bridge import BridgeError
            raise BridgeError('CATALOG_MEDIA_INVALID: ' + missing)
        raise ValueError('Нет подходящих утверждённых аниме-клипов для планов: ' + missing)

    if not recovery:
        set_stage('download_video_assets')
    clips, fingerprints, used_sources = {}, {}, set()
    rig_plates = set()
    jobs = []
    for i, asset in enumerate(assets):
        if not asset:
            continue
        if (asset.provider, str(asset.asset_id)) in blocked_ids:
            reasons[i] = 'recent_asset'
        else:
            jobs.append((i, asset))
    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        futures = []
        for i, asset in jobs:
            target = workdir / ('c%02d.mp4' % i)
            local_path = getattr(asset, 'local_path', None)
            future = (pool.submit(shutil.copyfile, local_path, target) if local_path
                      else pool.submit(download, asset.url, target))
            futures.append((i, future))
        for i, fut in futures:
            try:
                fut.result()
                filename = 'c%02d.mp4' % i
                digest = _digest(workdir / filename)
                source = (assets[i].provider, str(assets[i].asset_id))
                if digest in blocked_hashes:
                    reasons[i] = 'recent_content'
                    continue
                rig = semantic and assets[i].motion.get('rig')
                reused_plate = rig and digest in rig_plates
                if (digest in fingerprints.values() and not reused_plate) or (planned and source in used_sources):
                    reasons[i] = 'duplicate_content'
                    continue
                if rig:
                    rig_plates.add(digest)
                used_sources.add(source)
                fingerprints[i] = digest
                clips[i] = filename
                increment_usage('video_assets_downloaded')
            except Exception as exc:
                reasons[i] = 'download_failed'
                increment_usage('video_asset_download_failures')
                log('Клип сцены', i, 'не скачан:', type(exc).__name__)

    if anime_only and len(clips) != len(scenes):
        raise ValueError('Утверждённые аниме-клипы не прошли проверку уникальности или загрузки')

    set_stage('render_scene_segments')
    local = cfg.get('local_scene_cache') is True and not os.getenv('GITHUB_ACTIONS')
    manifest = workdir / 'asset_manifest.json'
    previous = {}
    if local and manifest.is_file():
        try:
            rows = json.loads(manifest.read_text(encoding='utf-8'))
            if isinstance(rows, list):
                previous = {i: row for i, row in enumerate(rows) if isinstance(row, dict)}
        except (ValueError, OSError):
            log('Локальный манифест недоступен, пересобираю сцены')
    records = [{} for _ in counts] if remotion else []
    parts = []
    vf = 'scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,fps=%d,setsar=1' % (W, H, W, H, FPS)
    for i, frames in enumerate(counts if not remotion else ()):
        prior = previous.get(i, {}) if local else None
        out = 's%02d.mp4' % i
        # Explicit frame counts align picture cuts with the TTS timeline.
        encoding = ['-frames:v', str(frames), '-an', '-c:v', 'libx264', '-preset', 'ultrafast',
                    '-crf', '20', '-pix_fmt', 'yuv420p', out]
        if i in clips:
            try:
                inputs = [] if anime_only else ['-stream_loop', '-1']
                cmd = ['ffmpeg', '-y', *inputs, '-i', clips[i], '-vf', vf] + encoding
                record = _render_segment(workdir, cmd, fingerprints[i], prior)
            except RuntimeError:
                if anime_only:
                    raise
                # A corrupt/truncated stock clip must not kill the whole video.
                reasons[i] = 'render_failed'
                clips.pop(i)
                increment_usage('video_asset_render_failures')
                log('Клип сцены', i, 'не декодируется; использую фон')
        if i in rich:
            from rich_device import render_segment
            mode, first = rich[i]
            render_segment(workdir / out, W, H, first, frames, mode=mode)
            record = {}
        elif i not in clips:
            if i in fallback_type:
                phrase, selected, end = fallback_type[i]
                if phrase not in used_phrases:
                    typography[i] = 'sequence', selected, end
                    used_phrases.add(phrase)
            log('Сцена', i, ': фирменный анимированный фон (' + reasons[i] + ')')
            source, filters = background_filters(W, H, palette, i, scenes[i])
            cmd = ['ffmpeg', '-y', '-f', 'lavfi', '-i', source, '-vf', filters] + encoding
            record = _render_segment(workdir, cmd, '', prior)
        records.append(record)
        parts.append(out)

    # Record the sources actually encoded, including failed stock renders.
    increment_usage('graphic_scenes', len(scenes) - len(clips))
    manifest_rows = [
        {**records[i], 'scene': parents[i], 'visual_type': sc.get('visual_type', 'realistic'),
         **({'shot': i, 'duration': durs[i], 'query': sc.get('visual_query', ''),
             'typography': typography[i][0] if i in typography else None,
             'visual_gap_seconds': round(max(0, durs[i] - (
                 SIMPLE_INSERT_SECONDS if i in graphic_reasons and graphic_reasons[i] == 'mechanism_cutaway' else 0
             )), 3) if i not in clips and i not in rich and i not in typography else 0}
            if planned else {}),
         'provider': assets[i].provider if i in clips else 'generated_graphic',
         'asset_id': assets[i].asset_id if i in clips else 'scene-%02d' % i,
         'license': assets[i].license_name if i in clips else 'Original muzalinAI graphic',
         **({'art_direction': 'brand_anime'} if i in clips and assets[i].provider in ('local_library', 'cloudflare_flux')
            and sc.get('art_direction') == 'brand_anime' else {}),
         'sha256': fingerprints.get(i, '') if i in clips else '',
         'source_url': assets[i].url.split('?', 1)[0].split('#', 1)[0] if i in clips else '',
         'fallback_reason': reasons[i], **({'renderer': 'remotion'} if remotion else {}),
         **({'motion': assets[i].motion['kind'], 'motion_subject': assets[i].motion['subject'],
             'caption_zone': assets[i].motion['zone']} if semantic else {})}
        for i, sc in enumerate(scenes)
    ]
    if cfg.get('_bound_art') is not None:
        for row in manifest_rows:
            for key in ('query','motion_subject','source_url','license'):
                row.pop(key,None)
            row['asset_id'] = row['sha256']
    manifest.write_text(json.dumps(manifest_rows, ensure_ascii=False, indent=2), encoding='utf-8')
    if remotion:
        from remotion_visual import render
        set_stage('render_remotion_visuals')
        technical = [bool(scene.get('_technical_visual')) for scene in scenes]
        motions = [asset.motion for asset in assets] if semantic else None
        if semantic and orientation == 'portrait':
            # Store the variant before cache selection so partial rerenders keep their timing.
            for i, motion in enumerate(motions):
                if motion['kind'] == 'reveal':
                    motion['variant'] = i % 4
        if semantic and cfg.get('_visual_cache'):
            import visual_cache
            hits = visual_cache.render(workdir, clips, counts, W, H, FPS, technical,
                                       motions, fingerprints, cfg['_visual_cache'])
            for i, row in enumerate(manifest_rows):
                row['reused'] = i in hits
        else:
            render(workdir, clips, counts, W, H, FPS, technical, motions=motions)
        if semantic:
            from shot_beats import verify_object_motion
            set_stage('verify_object_motion')
            from motion_director import blink_frames
            activity = []
            changes = verify_object_motion(workdir / 'silent.mp4', motions, counts, FPS, activity=activity)
            for row, fraction, motion, active, frames in zip(manifest_rows, changes, motions, activity, counts, strict=True):
                window = frames - round(motion['cue'] * FPS)
                if motion['kind'] == 'character_blink':
                    window = blink_frames(window, FPS)
                row['motion_seconds'] = min(row['duration'], window / FPS) if fraction else 0.
                row['active_seconds'] = min(active, row['motion_seconds'])
                row['motion_changed_fraction'] = fraction
            manifest.write_text(json.dumps(manifest_rows, ensure_ascii=False, indent=2), encoding='utf-8')
    else:
        set_stage('concatenate_scene_segments')
        (workdir / 'video_list.txt').write_text(NL.join('file ' + p for p in parts), encoding='utf-8')
        run(['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', 'video_list.txt', '-c', 'copy', 'silent.mp4'], workdir)

    # Финальный проход: субтитры + голос (+ тихая фоновая музыка, если задана)
    if prepare_captions is not None:
        set_stage('prepare_kinetic_subtitles')
        if planned:
            covered = clips.keys() | rich.keys() | typography.keys()
            covered |= {i for i, reason in graphic_reasons.items() if reason == 'mechanism_cutaway'}
            fallback = set(parents) - {parents[i] for i in covered}
            if semantic:
                prepare_captions(set(), motion_captions=[
                    (duration, asset.motion['zone'], asset.motion['subject'])
                    for duration, asset in zip(durs, assets)])
            elif typography:
                # Layer 2 already displays these words on the same clock.
                type_words = {(word, start) for _, selected, _ in typography.values()
                              for word, start in selected}
                prepare_captions(fallback, type_words=type_words)
            else:
                prepare_captions(fallback)
            ass = workdir / 'subs.ass'
            append_mechanisms(ass, [scene if graphic_reasons.get(i) == 'mechanism_cutaway' else {}
                                    for i, scene in enumerate(scenes)], durs, W, H, palette)
            if typography:
                append_type(ass, typography.values(), W, H, palette)
        else:
            prepare_captions(set(range(len(scenes))) - clips.keys())
    set_stage('encode_final_video')
    cmd = ['ffmpeg', '-y', '-i', 'silent.mp4', '-i', 'narration.mp3']
    with caption_filter(workdir) as captions:
        fc = f'[0:v]{captions}[v]'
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
    if local:
        with (workdir / 'scene_history.jsonl').open('a', encoding='utf-8') as history:
            history.write(json.dumps([{**r, 'asset_sha256': fingerprints[i] if i in clips else ''}
                                      for i, r in enumerate(records)]) + '\n')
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
