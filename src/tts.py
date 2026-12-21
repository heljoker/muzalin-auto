# Озвучка: Edge-TTS (слова получают тайминг для субтитров), при отказе сервиса запасные голоса, затем gTTS.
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

async def _speak_retry(i, sc, voice, rate, workdir, delays):
    last = None
    for k, pause in enumerate(delays):
        try:
            return await _speak(sc['narration'], voice, rate, workdir / ('a%02d.mp3' % i))
        except Exception as e:
            last = e
            log('TTS', voice, 'сцена', i, 'попытка', k + 1, repr(e)[:120])
            await asyncio.sleep(pause)
    raise RuntimeError('сцена %d: %r' % (i, last))

async def _edge_all(scenes, voice, cfg, workdir):
    # Проход 1: немного параллельно. Проход 2: то, что не вышло, по одной сцене с длинными паузами
    rate = cfg['tts_rate']
    sem = asyncio.Semaphore(max(1, int(cfg.get('tts_parallel', 2))))
    results = [None] * len(scenes)

    async def one(i, sc):
        async with sem:
            try:
                results[i] = await _speak_retry(i, sc, voice, rate, workdir, (2, 5))
            except Exception:
                pass

    await asyncio.gather(*(one(i, sc) for i, sc in enumerate(scenes)))
    for i, sc in enumerate(scenes):
        if results[i] is None:
            await asyncio.sleep(5)
            results[i] = await _speak_retry(i, sc, voice, rate, workdir, (8, 15, 30))
    return results

def _gtts_all(scenes, workdir):
    # Запасной движок: Google Translate TTS. Без таймингов слов (субтитры делятся поровну), голос проще
    from gtts import gTTS
    for i, sc in enumerate(scenes):
        gTTS(sc['narration'], lang='en', tld='com').save(str(workdir / ('a%02d.mp3' % i)))
    return [[] for _ in scenes]

def _synth_any(scenes, cfg, workdir):
    voices = [cfg['tts_voice']] + [v for v in (cfg.get('tts_fallback_voices') or []) if v != cfg['tts_voice']]
    last = None
    for voice in voices:
        try:
            log('Озвучка Edge-TTS, голос', voice)
            return asyncio.run(_edge_all(scenes, voice, cfg, workdir))
        except Exception as e:
            last = e
            log('Голос', voice, 'не сработал:', repr(e)[:200])
    log('Edge-TTS недоступен, пробую gTTS')
    try:
        return _gtts_all(scenes, workdir)
    except Exception as e:
        raise RuntimeError('Озвучка недоступна: Edge-TTS (%r) и gTTS (%r)' % (last, e))

def duration(path):
    out = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                   '-of', 'default=nw=1:nk=1', str(path)])
    return float(out.decode().strip())

def synth_scenes(scenes, cfg, workdir):
    all_words_per_scene = _synth_any(scenes, cfg, workdir)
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
