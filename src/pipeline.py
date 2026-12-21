# Производство ролика: сценарий -> озвучка -> сборка -> загрузка -> превью в Telegram.
import json
import shutil
import subprocess

import build
import llm
import news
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
    install = ['sudo', 'apt-get', 'install', '-y', '--no-install-recommends', 'ffmpeg', 'fonts-dejavu-core']
    # Сначала без apt-get update (быстрее); обновляем индекс, только если установка не удалась
    if subprocess.run(install).returncode != 0:
        subprocess.run(['sudo', 'apt-get', 'update'], check=True)
        subprocess.run(install, check=True)

FACT_NEWS = ('Every specific fact (names, numbers, dates, prices, specifications) must come from the SOURCE MATERIAL above. '
             'You may add well-known general background on how the technology works, but no extra specific numbers. '
             'If the source does not state a detail, leave it out. Rewrite everything in your own words and never copy sentences from the source. '
             'If the source has few facts, spend the remaining words on how the technology works in general terms.')
FACT_EVERGREEN = ('Use only facts you are confident are true and well known. If a fact is uncertain, leave it out. '
                  'Never invent statistics, quotes, names or dates.')

def news_context(topic):
    # Для новинки: текст статьи как единственный источник фактов. Для базовой темы: без источника
    if topic.get('kind') == 'news' and topic.get('source_url'):
        text = news.article_text(topic['source_url'], fallback=topic.get('source_summary', ''))
        log('Длина текста источника:', len(text))
        block = 'SOURCE MATERIAL (news item: ' + topic.get('source_title', '') + ')' + NL + text
        return block, FACT_NEWS
    return 'No source material: this is an evergreen topic.', FACT_EVERGREEN

def _script_ok(data):
    if isinstance(data, list) and data:
        data = data[0]
    if not isinstance(data, dict):
        return False
    scenes = data.get('scenes') or []
    return bool(5 <= len(scenes) <= 12 and data.get('title') and data.get('description')
                and all(isinstance(x, dict) and x.get('narration') and x.get('visual_query') for x in scenes))

def write_short(topic, cfg, context, feedback=None):
    s = cfg['short']
    prompt = prompts.SHORT.format(
        channel=cfg['channel_name'], niche=cfg['niche'], title=topic['title'], angle=topic['angle'],
        visual_idea=topic.get('visual_idea', ''), words_min=s['words_min'], words_max=s['words_max'],
        min_seconds=s['min_seconds'], max_seconds=s['max_seconds'],
        source_block=context[0], fact_rule=context[1])
    if feedback:
        prompt += NL + NL + feedback
    # Проверка структуры внутри ask_json: при плохом ответе код сам пробует следующую модель
    data = llm.ask_json(prompt, cfg, check=_script_ok)
    if isinstance(data, list):
        data = data[0]
    data.setdefault('tags', [])
    return data

def produce_short(job, cfg):
    ensure_ffmpeg()
    WORK.mkdir(exist_ok=True)
    for f in WORK.glob('*'):
        if f.is_file():
            f.unlink()
    s = cfg['short']
    topic = job['topic']
    context = news_context(topic)
    src_url = topic.get('source_url') if topic.get('kind') == 'news' else None
    feedback, best = None, None
    for attempt in range(2):    # вторая попытка только для исправления длины
        script = write_short(topic, cfg, context, feedback)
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
    if src_url:
        script['description'] = script['description'] + NL + NL + 'Source: ' + src_url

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
    lines = [n if isinstance(n, str) else json.dumps(n, ensure_ascii=False) for n in notes]
    text = 'Проверьте факты перед публикацией:'
    if src_url:
        text += NL + 'Источник (сверьте цифры и названия с ним): ' + src_url
    if lines:
        text += NL + NL + NL.join('- ' + x for x in lines)
    if lines or src_url:
        tg.send(text)

def produce(job, cfg):
    if job.get('kind') == 'long':
        import long_form
        long_form.draft_and_send(job, cfg)
    else:
        produce_short(job, cfg)
