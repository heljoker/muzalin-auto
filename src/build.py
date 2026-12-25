# Сборка ролика: клипы -> нарезка под озвучку -> склейка -> голос + субтитры (+ музыка).
import subprocess
from concurrent.futures import ThreadPoolExecutor

from common import NL, ROOT, log
from footage import download, find_clip
from visual_style import PALETTE, ffmpeg_colour

def run(cmd, cwd):
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding='utf-8', errors='replace')
    if p.returncode != 0:
        raise RuntimeError('ffmpeg (exit %d): ' % p.returncode + (p.stderr or p.stdout or '')[-1600:])

def build_video(scenes, durs, workdir, fmt, orientation, cfg):
    W, H = fmt['width'], fmt['height']
    used = set()
    # 1) Подбор клипов по порядку (поиск быстрый, но набор used должен быть общим)
    assets = [find_clip(sc['visual_query'], orientation, W, used) for sc in scenes]
    (workdir / 'asset_manifest.json').write_text(__import__('json').dumps([
        {'scene': i, 'visual_type': sc.get('visual_type', 'realistic'),
         'provider': a.provider, 'asset_id': a.asset_id, 'license': a.license_name}
        for i, (sc, a) in enumerate(zip(scenes, assets)) if a
    ], ensure_ascii=False, indent=2), encoding='utf-8')
    # 2) Скачивание клипов параллельно: это самая долгая сетевая часть
    clips = {}
    jobs = [(i, asset) for i, asset in enumerate(assets) if asset]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(i, pool.submit(download, asset.url, workdir / ('c%02d.mp4' % i))) for i, asset in jobs]
        for i, fut in futures:
            try:
                fut.result()
                clips[i] = 'c%02d.mp4' % i
            except Exception as e:
                log('Клип сцены', i, 'не скачан:', repr(e)[:150])
    # 3) Нарезка каждой сцены под длину озвучки (промежуточный файл: быстро, с запасом качества)
    parts = []
    vf = 'scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,fps=30,setsar=1' % (W, H, W, H)
    for i, d in enumerate(durs):
        out = 's%02d.mp4' % i
        if i in clips:
            # stream_loop: если клип короче сцены, он зацикливается
            cmd = ['ffmpeg', '-y', '-stream_loop', '-1', '-i', clips[i], '-t', '%.2f' % (d + 0.05), '-vf', vf]
        else:
            log('Клип не найден, сцена', i, ': создаю фирменную графическую подложку')
            bg = ffmpeg_colour(PALETTE['background'])
            grid = ffmpeg_colour(PALETTE['surface'])
            accent = ffmpeg_colour(PALETTE['accent'])
            source = 'color=c=%s:s=%dx%d:r=30,drawgrid=width=90:height=90:thickness=1:color=%s@0.55,drawbox=x=0:y=ih-16:w=iw:h=16:color=%s@0.95:t=fill' % (bg, W, H, grid, accent)
            cmd = ['ffmpeg', '-y', '-f', 'lavfi', '-i', source, '-t', '%.2f' % (d + 0.05)]
        cmd += ['-an', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '20', '-pix_fmt', 'yuv420p', out]
        run(cmd, workdir)
        parts.append(out)
    (workdir / 'video_list.txt').write_text(NL.join('file ' + p for p in parts), encoding='utf-8')
    run(['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', 'video_list.txt', '-c', 'copy', 'silent.mp4'], workdir)

    # Финальный проход: субтитры + голос (+ тихая фоновая музыка, если задана)
    cmd = ['ffmpeg', '-y', '-i', 'silent.mp4', '-i', 'narration.mp3']
    fc = '[0:v]ass=subs.ass[v]'
    amap = '1:a'
    music = cfg.get('music_file')
    if music and (ROOT / music).exists():
        cmd += ['-stream_loop', '-1', '-i', str(ROOT / music)]
        fc += ';[2:a]volume=%s[m];[1:a][m]amix=inputs=2:duration=first[a]' % cfg.get('music_volume', 0.1)
        amap = '[a]'
    cmd += ['-filter_complex', fc, '-map', '[v]', '-map', amap, '-c:v', 'libx264', '-preset', 'veryfast',
            '-crf', '23', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-shortest',
            '-movflags', '+faststart', 'final.mp4']
    run(cmd, workdir)
    return workdir / 'final.mp4'

def make_preview(workdir, height=480):
    # Лёгкая копия для Telegram (лимит бота на файл 50 МБ)
    run(['ffmpeg', '-y', '-i', 'final.mp4', '-vf', 'scale=-2:%d' % height, '-c:v', 'libx264',
         '-preset', 'veryfast', '-crf', '30', '-c:a', 'aac', '-b:a', '96k', 'preview.mp4'], workdir)
    return workdir / 'preview.mp4'
