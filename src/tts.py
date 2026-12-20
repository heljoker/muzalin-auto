# Озвучка Edge-TTS: каждая сцена отдельно, слова получают тайминг для субтитров.
import asyncio
import subprocess
import time

import edge_tts

from common import NL, log

async def _speak(text, voice, rate, out_path):
    comm = edge_tts.Communicate(text, voice, rate=rate, boundary='WordBoundary')
    words = []
    with open(out_path, 'wb') as f:
        async for chunk in comm.stream():
            if chunk['type'] == 'audio':
                f.write(chunk['data'])
            elif chunk['type'] == 'WordBoundary':
                # offset и duration приходят в единицах по 100 наносекунд
                start = chunk['offset'] / 10000000
                end = (chunk['offset'] + chunk['duration']) / 10000000
                words.append((chunk['text'], start, end))
    return words

def duration(path):
    out = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                   '-of', 'default=nw=1:nk=1', str(path)])
    return float(out.decode().strip())

def synth_scenes(scenes, cfg, workdir):
    durs, all_words, files = [], [], []
    t0 = 0.0
    for i, sc in enumerate(scenes):
        name = 'a%02d.mp3' % i
        out = workdir / name
        words = None
        for attempt in range(3):
            try:
                words = asyncio.run(_speak(sc['narration'], cfg['tts_voice'], cfg['tts_rate'], out))
                break
            except Exception as e:
                log('TTS ошибка, сцена', i, 'попытка', attempt + 1, repr(e)[:200])
                time.sleep(3)
        if words is None:
            raise RuntimeError('Озвучка не сработала для сцены ' + str(i))
        d = duration(out)
        if not words:
            # Запасной вариант: если сервис не прислал тайминг слов, делим время поровну
            tokens = sc['narration'].split()
            step = d / max(len(tokens), 1)
            words = [(w, k * step, (k + 1) * step) for k, w in enumerate(tokens)]
        all_words += [(w, t0 + s, t0 + e) for (w, s, e) in words]
        durs.append(d)
        t0 += d
        files.append(name)
    # Склейка всех сцен в одну дорожку narration.mp3
    (workdir / 'audio_list.txt').write_text(NL.join('file ' + n for n in files), encoding='utf-8')
    subprocess.run(['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', 'audio_list.txt',
                    '-c:a', 'libmp3lame', '-b:a', '128k', 'narration.mp3'],
                   cwd=str(workdir), check=True, capture_output=True)
    return {'durs': durs, 'words': all_words}

