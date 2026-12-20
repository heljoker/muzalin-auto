# Производство ролика: сценарий -> озвучка -> сборка -> загрузка -> превью в Telegram.
import json
import shutil
import subprocess

import build
import llm
import prompts
import subs
import tg
import tts
import yt
from common import NL, WORK, log

def _has_font():
    try:
        out = subprocess.run(['fc-list'], capture_output=True, text=True).stdout
    except FileNotFoundError:
        return False
    return 'dejavu' in out.lower()

def ensure_ffmpeg():
    # На GitHub Actions ffmpeg и шрифт для субтитров ставятся здесь, только если их нет
    if shutil.which('ffmpeg') and shutil.which('ffprobe') and _has_font():
        return
    log('Ставлю ffmpeg и шрифт...')
    subprocess.run(['sudo', 'apt-get', 'update'], check=True)
    subprocess.run(['sudo', 'apt-get', 'install', '-y', 'ffmpeg', 'fonts-dejavu-core'], check=True)

def write_short(topic, cfg, feedback=None):
    s = cfg['short']
    prompt = prompts.SHORT.format(
        channel=cfg['channel_name'], niche=cfg['niche'], title=topic['title'], angle=topic['angle'],
        visual_idea=topic.get('visual_idea', ''), words_min=s['words_min'], words_max=s['words_max'],
        min_seconds=s['min_seconds'], max_seconds=s['max_seconds'])
    if feedback:
        prompt += NL + NL + feedback
    for _ in range(2):    # две проверки структуры: каждая тратит запросы к ИИ
        data = llm.ask_json(prompt, cfg)
        if isinstance(data, list) and data:
            data = data[0]
        scenes = data.get('scenes') or []
        ok = (5 <= len(scenes) <= 12 and data.get('title') and data.get('description')
              and all(x.get('narration') and x.get('visual_query') for x in scenes))
        if ok:
            data.setdefault('tags', [])
            return data
        log('Сценарий не прошёл проверку структуры, повтор')
    raise RuntimeError('Модель не вернула валидный сценарий')

def produce_short(job, cfg):
    ensure_ffmpeg()
    WORK.mkdir(exist_ok=True)
    for f in WORK.glob('*'):
        f.unlink()
    s = cfg['short']
    feedback, best = None, None
    for attempt in range(2):    # вторая попытка только для исправления длины
        script = write_short(job['topic'], cfg, feedback)
        audio = tts.synth_scenes(script['scenes'], cfg, WORK)
        total = sum(audio['durs'])
        best = (script, audio, total)
        log('Попытка', attempt + 1, ': длительность', round(total), 'с')
        if s['min_seconds'] <= total <= s['max_seconds']:
            break
        previous = ' '.join(x['narration'] for x in script['scenes'])
        feedback = prompts.FIX.format(actual=round(total), lo=s['min_seconds'], hi=s['max_seconds'],
                                      words_min=s['words_min'], words_max=s['words_max'], previous=previous)
    script, audio, total = best
    warn = '' if s['min_seconds'] <= total <= s['max_seconds'] else NL + 'ВНИМАНИЕ: длительность вне нормы, проверьте вручную.'

    subs.build_ass(audio['words'], WORK / 'subs.ass', s['width'], s['height'], s['font_size'], s['margin_v'])
    final = build.build_video(script['scenes'], audio['durs'], WORK, s, 'portrait', cfg)
    video_id = yt.upload(final, script, cfg)

    job.update({'video_id': video_id, 'title': script['title'], 'description': script['description'],
                'seconds': round(total), 'status': 'await_approval'})

    path = final if final.stat().st_size < 48000000 else build.make_preview(WORK)
    caption = ('Ролик готов: ' + script['title'] + NL + 'Длительность: ' + str(round(total)) + ' с' + warn + NL +
               'На YouTube он пока ПРИВАТНЫЙ: ' + yt.studio_url(video_id))
    buttons = [[{'text': 'Опубликовать', 'callback_data': 'a:' + job['id']},
                {'text': 'Отклонить', 'callback_data': 'r:' + job['id']}]]
    tg.send_video(path, caption, buttons)
    notes = script.get('fact_notes', [])
    if notes:
        lines = [n if isinstance(n, str) else json.dumps(n, ensure_ascii=False) for n in notes]
        tg.send('Проверьте факты перед публикацией:' + NL + NL + NL.join('- ' + x for x in lines))

def produce(job, cfg):
    if job.get('kind') == 'long':
        import long_form
        long_form.draft_and_send(job, cfg)
    else:
        produce_short(job, cfg)

