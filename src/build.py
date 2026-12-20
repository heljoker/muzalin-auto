# Сборка ролика: клипы -> нарезка под озвучку -> склейка -> голос + субтитры (+ музыка).
import subprocess
from pathlib import Path

from common import NL, ROOT, log
from footage import download, find_clip

def run(cmd, cwd):
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError('ffmpeg: ' + p.stderr[-800:])

def build_video(scenes, durs, workdir, fmt, orientation, cfg):
    W, H = fmt['width'], fmt['height']
    used, parts = set(), []
    for i, (sc, d) in enumerate(zip(scenes, durs)):
        out = 's%02d.mp4' % i
        url = find_clip(sc['visual_query'], orientation, W, used)
        vf = 'scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,fps=30,setsar=1' % (W, H, W, H)
        if url:
            clip = 'c%02d.mp4' % i
            download(url, workdir / clip)
            # stream_loop: если клип короче сцены, он зацикливается
            cmd = ['ffmpeg', '-y', '-stream_loop', '-1', '-i', clip, '-t', '%.2f' % (d + 0.05), '-vf', vf]
        else:
            log('Клип не найден, сцена', i, ': ставлю тёмный фон')
            cmd = ['ffmpeg', '-y', '-f', 'lavfi', '-i', 'color=c=0x1b1b2f:s=%dx%d:r=30' % (W, H),
                   '-t', '%.2f' % (d + 0.05)]
        cmd += ['-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p', out]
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
    cmd += ['-filter_complex', fc, '-map', '[v]', '-map', amap, '-c:v', 'libx264', '-preset', 'medium',
            '-crf', '23', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-shortest',
            '-movflags', '+faststart', 'final.mp4']
    run(cmd, workdir)
    return workdir / 'final.mp4'

def make_preview(workdir, height=480):
    # Лёгкая копия для Telegram (лимит бота на файл 50 МБ)
    run(['ffmpeg', '-y', '-i', 'final.mp4', '-vf', 'scale=-2:%d' % height, '-c:v', 'libx264',
         '-preset', 'veryfast', '-crf', '30', '-c:a', 'aac', '-b:a', '96k', 'preview.mp4'], workdir)
    return workdir / 'preview.mp4'

