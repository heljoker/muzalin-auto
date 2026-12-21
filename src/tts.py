# Озвучка Edge-TTS: каждая сцена отдельно (параллельно), слова получают тайминг для субтитров.
import asyncio
import subprocess

import edge_tts

from common import NL, log

async def _speak(text, voice, rate, out_path):
    comm = edge_tts.Communicate(text, voice, rate=rate, boundary='WordBoundary')
    words, got_audio = [], False
    with open(out_path, 'wb') as f:
        async for chunk in comm.stream():
            if chunk['type'] == 'audio':
                f.write(chunk['data'])
                got_audio = True
            elif chunk['type'] == 'WordBoundary':
                # offset и duration приходят в единицах по 100 наносекунд
                start = chunk['offset'] / 10000000
                end = (chunk['offset'] + chunk['duration']) / 10000000
                words.append((chunk['text'], start, end))
    if not got_audio:
        raise RuntimeError('сервис озвучки вернул пустой файл')
    return words

async def _speak_all(scenes, cfg, workdir):
    sem = asyncio.Semaphore(max(1, int(cfg.get('tts_parallel', 4))))

    async def one(i, sc):
        async with sem:
            last = None
            for attempt in range(3):
                try:
                    return await _speak(sc['narration'], cfg['tts_voice'], cfg['tts_rate'], workdir / ('a%02d.mp3' % i))
                except Exception as e:
                    last = e
                    log('TTS ошибка, сцена', i, 'попытка', attempt + 1, repr(e)[:200])
                    await asyncio.sleep(2 * (attempt + 1))
            raise RuntimeError('Озвучка не сработала для сцены %d: %r' % (i, last))

    return await asyncio.gather(*(one(i, sc) for i, sc in enumerate(scenes)))

def duration(path):
    out = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                   '-of', 'default=nw=1:nk=1', str(path)])
    return float(out.decode().strip())

def synth_scenes(scenes, cfg, workdir):
    all_words_per_scene = asyncio.run(_speak_all(scenes, cfg, workdir))
    durs, all_words, files = [], [], []
    t0 = 0.0
    for i, (sc, words) in enumerate(zip(scenes, all_words_per_scene)):
        name = 'a%02d.mp3' % i
        d = duration(workdir / name)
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
