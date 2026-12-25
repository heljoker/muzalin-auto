# Сборка ролика: клипы -> нарезка под озвучку -> склейка -> голос + субтитры (+ музыка).
import json
import subprocess
import textwrap
from concurrent.futures import ThreadPoolExecutor

from common import NL, ROOT, log, set_stage, increment_usage
from footage import download, find_clip
from visual_style import ffmpeg_colour, get_palette

def run(cmd, cwd):
    increment_usage('ffmpeg_commands')
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding='utf-8', errors='replace')
    if p.returncode != 0:
        raise RuntimeError('ffmpeg (exit %d): ' % p.returncode + (p.stderr or p.stdout or '')[-1600:])

def build_video(scenes, durs, workdir, fmt, orientation, cfg):
    W, H = fmt['width'], fmt['height']
    palette = get_palette(cfg)
    used = set()
    # 1) Подбор клипов по порядку (поиск быстрый, но набор used должен быть общим)
    set_stage('search_video_assets')
    assets = [None if sc.get('visual_type') == 'infographic' else find_clip(sc['visual_query'], orientation, W, used, cfg) for sc in scenes]
    # 2) Скачивание клипов параллельно: это самая долгая сетевая часть
    set_stage('download_video_assets')
    clips = {}
    jobs = [(i, asset) for i, asset in enumerate(assets) if asset]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(i, pool.submit(download, asset.url, workdir / ('c%02d.mp4' % i))) for i, asset in jobs]
        for i, fut in futures:
            try:
                fut.result()
                clips[i] = 'c%02d.mp4' % i
            except Exception as e:
                increment_usage('video_asset_download_failures')
                log('Клип сцены', i, 'не скачан:', repr(e)[:150])
    increment_usage('video_assets_downloaded', len(clips))
    increment_usage('fallback_graphics', len(scenes) - len(clips))
    # Manifest records only assets actually used; failed downloads become original graphics.
    (workdir / 'asset_manifest.json').write_text(json.dumps([
        {'scene': i, 'visual_type': sc.get('visual_type', 'realistic'),
         'provider': assets[i].provider if assets[i] and i in clips else 'generated_graphic',
         'asset_id': assets[i].asset_id if assets[i] and i in clips else 'scene-%02d' % i,
         'license': assets[i].license_name if assets[i] and i in clips else 'Original muzalinAI graphic',
         'source_url': assets[i].url if assets[i] and i in clips else ''}
        for i, sc in enumerate(scenes)
    ], ensure_ascii=False, indent=2), encoding='utf-8')
    # 3) Нарезка каждой сцены под длину озвучки
    set_stage('render_scene_segments') (промежуточный файл: быстро, с запасом качества)
    parts = []
    vf = 'scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,fps=30,setsar=1' % (W, H, W, H)
    for i, d in enumerate(durs):
        out = 's%02d.mp4' % i
        if i in clips:
            # stream_loop: если клип короче сцены, он зацикливается
            cmd = ['ffmpeg', '-y', '-stream_loop', '-1', '-i', clips[i], '-t', '%.2f' % (d + 0.05), '-vf', vf]
        else:
            log('Клип не найден, сцена', i, ': создаю фирменную графическую подложку')
            bg = ffmpeg_colour(palette['background'])
            grid = ffmpeg_colour(palette['surface'])
            accent = ffmpeg_colour(palette['accent'])
            source = 'color=c=%s:s=%dx%d:r=30,drawgrid=width=90:height=90:thickness=1:color=%s@0.55,drawbox=x=0:y=ih-16:w=iw:h=16:color=%s@0.95:t=fill' % (bg, W, H, grid, accent)
            visual_text = str(scenes[i].get('narration', '')).split('. ')[0].strip()[:120]
            text_file = 'visual_text_%02d.txt' % i
            (workdir / text_file).write_text('\n'.join(textwrap.wrap(visual_text, width=26)), encoding='utf-8')
            font_size = max(32, int(W * 0.045))
            overlay = 'drawbox=x=iw*0.08:y=ih*0.25:w=iw*0.84:h=ih*0.5:color=%s@0.65:t=fill,drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:textfile=%s:fontcolor=%s:fontsize=%d:x=(w-text_w)/2:y=(h-text_h)/2:line_spacing=16' % (grid, text_file, ffmpeg_colour(palette['text']), font_size)
            motion = ",zoompan=z='min(zoom+0.0003,1.02)':d=1:s=%dx%d:fps=30" % (W, H)
            cmd = ['ffmpeg', '-y', '-f', 'lavfi', '-i', source, '-vf', overlay + motion, '-t', '%.2f' % (d + 0.05)]
        cmd += ['-an', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '20', '-pix_fmt', 'yuv420p', out]
        run(cmd, workdir)
        parts.append(out)
    set_stage('concatenate_scene_segments')
    (workdir / 'video_list.txt').write_text(NL.join('file ' + p for p in parts), encoding='utf-8')
    run(['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', 'video_list.txt', '-c', 'copy', 'silent.mp4'], workdir)

    # Финальный проход: субтитры + голос (+ тихая фоновая музыка, если задана)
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
