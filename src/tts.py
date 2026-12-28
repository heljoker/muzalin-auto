# Озвучка: Edge-TTS (слова получают тайминг для субтитров), при отказе сервиса запасные голоса, затем gTTS.
import asyncio
import math
import re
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
    # delays содержит только интервалы между попытками. После отказа сразу меняем голос.
    for k in range(len(delays) + 1):
        try:
            path = workdir / ('a%02d.mp3' % i)
            words = await _speak(sc['narration'], voice, rate, path)
            await asyncio.to_thread(duration, path)
            return words
        except Exception as e:
            log('TTS', voice, 'сцена', i, 'попытка', k + 1, type(e).__name__)
            if k == len(delays):
                raise RuntimeError('сцена %d: %s' % (i, type(e).__name__)) from None
            await asyncio.sleep(delays[k])

async def _edge_all(scenes, voice, cfg, workdir):
    # Проход 1: немного параллельно. Проход 2: то, что не вышло, по одной сцене с длинными паузами
    rate = cfg['tts_rate']
    sem = asyncio.Semaphore(max(1, int(cfg.get('tts_parallel', 2))))
    results = [None] * len(scenes)

    async def one(i, sc):
        async with sem:
            try:
                results[i] = await _speak_retry(i, sc, voice, rate, workdir, (2,))
            except Exception:
                pass

    await asyncio.gather(*(one(i, sc) for i, sc in enumerate(scenes)))
    for i, sc in enumerate(scenes):
        if results[i] is None:
            await asyncio.sleep(5)
            results[i] = await _speak_retry(i, sc, voice, rate, workdir, (8, 15))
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
    seconds = float(out.decode('utf-8', errors='replace').strip())
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('Некорректная длительность озвучки')
    return seconds

def synth_scenes(scenes, cfg, workdir):
    all_words_per_scene = _synth_any(scenes, cfg, workdir)
    durs, all_words = [], []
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
    _concat_audio(workdir, len(scenes))
    return {'durs': durs, 'words': all_words}


def _concat_audio(workdir, count):
    files = ['a%02d.mp3' % i for i in range(count)]
    (workdir / 'audio_list.txt').write_text(NL.join('file ' + n for n in files), encoding='utf-8')
    proc = subprocess.run(['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', 'audio_list.txt',
                           '-c:a', 'libmp3lame', '-b:a', '128k', 'narration.mp3'],
                          cwd=str(workdir), capture_output=True, text=True, encoding='utf-8', errors='replace')
    if proc.returncode:
        raise RuntimeError('Не удалось объединить озвучку: ' + (proc.stderr or '')[-1200:])

def enforce_min_duration(scenes, audio, workdir, minimum):
    """Замедляет готовые сцены при необходимости; повторного обращения к TTS нет."""
    total = sum(audio['durs'])
    target = float(minimum) + 0.35
    if total >= target:
        return audio
    factor = total / target
    if factor < 0.5:
        raise RuntimeError('Озвучка слишком короткая для безопасного замедления: %.2f сек.' % total)
    log('Увеличиваю длительность озвучки до обязательного минимума: %.2f -> %.2f сек.' % (total, target))
    old_durs = list(audio['durs'])
    old_words = list(audio['words'])
    for i in range(len(scenes)):
        src = workdir / ('a%02d.mp3' % i)
        tmp = workdir / ('a%02d_slow.mp3' % i)
        proc = subprocess.run(['ffmpeg', '-y', '-i', src.name, '-filter:a', 'atempo=%.8f' % factor,
                               '-c:a', 'libmp3lame', '-b:a', '128k', tmp.name], cwd=str(workdir),
                              capture_output=True, text=True, encoding='utf-8', errors='replace')
        if proc.returncode:
            raise RuntimeError('Не удалось растянуть озвучку сцены %d: %s' % (i + 1, (proc.stderr or '')[-800:]))
        tmp.replace(src)
    new_durs = [duration(workdir / ('a%02d.mp3' % i)) for i in range(len(scenes))]
    new_words = []
    old_start = 0.0
    new_start = 0.0
    for old_d, new_d in zip(old_durs, new_durs):
        scale = new_d / old_d if old_d else 1.0
        for word, t0, t1 in old_words:
            if old_start - 0.0001 <= t0 < old_start + old_d - 0.0001:
                new_words.append((word, new_start + (t0 - old_start) * scale,
                                  new_start + (t1 - old_start) * scale))
        old_start += old_d
        new_start += new_d
    _concat_audio(workdir, len(scenes))
    result = {'durs': new_durs, 'words': new_words}
    if sum(new_durs) < minimum:
        raise RuntimeError('После коррекции озвучка всё ещё короче %.1f сек.' % minimum)
    return result

def _decoded_duration(path):
    pcm = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path),
        '-map', '0:a:0', '-ac', '1', '-ar', '48000', '-f', 's16le', '-'], timeout=30)
    if not pcm or len(pcm) % 2:
        raise ValueError('Некорректная декодированная озвучка')
    return len(pcm) / 96000.0


def _trailing_silence(path, measured):
    """Return only silence detected at the end of the actual audio."""
    proc = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-i', str(path),
                           '-af', 'silencedetect=noise=-45dB:d=0.07', '-f', 'null', '-'],
                          capture_output=True, text=True, check=True, timeout=30)
    start, tail = None, 0.0
    for kind, value in re.findall(r'silence_(start|end):\s*([0-9.]+)', proc.stderr):
        stamp = float(value)
        if kind == 'start':
            start = stamp
        elif start is not None:
            if stamp >= measured - 0.12:
                tail = max(0.0, measured - start)
            start = None
    if start is not None:
        tail = max(tail, measured - start)
    return tail


def _spread_pause_amount(amount, caps):
    """Distribute evenly across established scene breaks, respecting capacities."""
    remaining = amount
    values = [0.0] * len(caps)
    while remaining > 1e-6:
        active = [i for i, cap in enumerate(caps) if cap - values[i] > 1e-6]
        if not active:
            return None
        share = remaining / len(active)
        for i in active:
            take = min(share, caps[i] - values[i])
            values[i] += take
            remaining -= take
    return values


def adjust_mid_hook_pauses(audio, workdir, hook_index, lower, upper, minimum, maximum):
    """Correct up to one second using only small changes to existing scene breaks.

    No speech rate or text changes. A late hook is corrected only by removing
    measured trailing silence beyond the last word. Leave larger or unsafe
    deviations to the caller's strict timing gate.
    """
    old = list(audio.get('durs', []))
    words = audio.get('words') or []
    if not words or not 0 < hook_index < len(old) or any(
            not math.isfinite(d) or d <= 0 for d in old):
        return audio
    all_paths = [workdir / ('a%02d.mp3' % i) for i in range(len(old))]
    if not all(p.is_file() for p in all_paths):
        return audio
    decoded = [_decoded_duration(p) for p in all_paths]
    if abs(_decoded_duration(workdir / 'narration.mp3') - sum(decoded)) > 0.12:
        raise RuntimeError('Декодированная озвучка не соответствует длительностям сцен')

    def shifted_manifest(durations):
        shifted = []
        old_cursor, new_cursor = 0.0, 0.0
        for old_d, new_d in zip(old, durations):
            for word, begin, end in words:
                if old_cursor - 0.0001 <= begin < old_cursor + old_d - 0.0001:
                    offset = max(0.0, begin - old_cursor)
                    if offset < new_d:
                        shifted.append((word, new_cursor + offset,
                                        new_cursor + min(new_d, max(offset, end - old_cursor))))
            old_cursor += old_d
            new_cursor += new_d
        return {**audio, 'durs': durations, 'words': shifted}

    normalized = shifted_manifest(decoded)
    start = sum(decoded[:hook_index])
    if lower <= start <= upper:
        return normalized
    early = start < lower
    deviation = lower - start if early else start - upper
    if not 0 < deviation <= 1.0:
        return normalized
    # A small interior margin accounts for MP3 frame rounding.
    amount = deviation + (0.08 if early else 0.10)
    total = sum(decoded)
    if (early and total + amount + 0.12 > maximum) or (
            not early and total - amount - 0.12 < minimum):
        return normalized
    paths = all_paths[:hook_index]
    caps = []
    cursor = 0.0
    for i, path in enumerate(paths):
        boundary = cursor + old[i]
        if early:
            caps.append(0.55)
        else:
            ends = [end - cursor for _, begin, end in words if cursor - 0.0001 <= begin < boundary - 0.0001]
            speech_end = max(ends) if ends else decoded[i]
            caps.append(max(0.0, min(0.55, decoded[i] - speech_end - 0.08,
                                     _trailing_silence(path, decoded[i]) - 0.08)))
        cursor = boundary
    portions = _spread_pause_amount(amount, caps)
    if portions is None:
        return normalized
    staged = []
    adjusted = list(decoded)
    try:
        for i, part in enumerate(portions):
            if part < 0.005:
                continue
            src = paths[i]
            target = workdir / ('a%02d_hook_pause.mp3' % i)
            staged.append((i, src, target))
            audio_filter = ('apad=pad_dur=%.6f' % part if early else
                            'atrim=duration=%.6f' % (decoded[i] - part))
            subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', str(src),
                            '-af', audio_filter, '-c:a', 'libmp3lame', '-b:a', '128k', str(target)],
                           capture_output=True, text=True, check=True, timeout=60)
            adjusted[i] = _decoded_duration(target)
            delta = adjusted[i] - decoded[i]
            if abs(delta) > 0.60 or (early and delta <= 0) or (not early and delta >= 0):
                return normalized
        actual = sum(adjusted[:hook_index])
        if not lower <= actual <= upper or not minimum <= sum(adjusted) <= maximum:
            return normalized
        for i, src, target in staged:
            target.replace(src)
        _concat_audio(workdir, len(old))
        if abs(_decoded_duration(workdir / 'narration.mp3') - sum(adjusted)) > 0.12:
            raise RuntimeError('После коррекции длительности озвучки и сцен расходятся')
        log('Коррекция второго хука межсценными паузами: %.2f -> %.2f сек.; пауз %d'
            % (start, actual, len(staged)))
        return shifted_manifest(adjusted)
    finally:
        for _, _, target in staged:
            target.unlink(missing_ok=True)


def save_manifest(audio, path):
    import json
    path.write_text(json.dumps(audio, ensure_ascii=False), encoding='utf-8')

def load_manifest(path):
    import json
    data = json.loads(path.read_text(encoding='utf-8'))
    return {'durs': [float(x) for x in data['durs']],
            'words': [(str(w), float(a), float(b)) for w, a, b in data['words']]}
