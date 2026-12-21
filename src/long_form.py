# Длинные ролики: сценарий по главам -> ваша вставка -> сборка 16:9 -> загрузка.
import json

import build
import llm
import prompts
import subs
import tg
import tts
import yt
from common import NL, WORK
from pipeline import ensure_ffmpeg, news_context

def _outline_ok(d):
    return (isinstance(d, dict) and d.get('title') and d.get('description') and isinstance(d.get('chapters'), list)
            and len(d['chapters']) >= 3 and all(isinstance(c, dict) and c.get('title') and c.get('goal') for c in d['chapters']))

def _chapter_ok(d):
    return (isinstance(d, dict) and isinstance(d.get('paragraphs'), list) and len(d['paragraphs']) >= 2
            and all(isinstance(p, dict) and p.get('narration') and p.get('visual_query') for p in d['paragraphs']))

def draft_and_send(job, cfg):
    L = cfg['long']
    topic = job['topic']
    source_block, fact_rule = news_context(topic)     # для новинки факты берём только из статьи
    outline = llm.ask_json(prompts.LONG_OUTLINE.format(
        channel=cfg['channel_name'], niche=cfg['niche'], title=topic['title'],
        angle=topic['angle'], chapters=L['chapters'], source_block=source_block),
        cfg, check=_outline_ok)
    outline_text = json.dumps(outline['chapters'], ensure_ascii=False)
    chapters, summary = [], 'nothing yet'
    for i, ch in enumerate(outline['chapters']):
        data = llm.ask_json(prompts.LONG_CHAPTER.format(
            index=i + 1, channel=cfg['channel_name'], niche=cfg['niche'], title=outline['title'],
            outline=outline_text, ch_title=ch['title'], ch_goal=ch['goal'],
            words=L['words_per_chapter'], summary=summary, source_block=source_block, fact_rule=fact_rule),
            cfg, check=_chapter_ok)
        chapters.append({'title': ch['title'], 'paragraphs': data['paragraphs'], 'facts': data.get('facts', [])})
        summary = data.get('summary', summary)
    src_url = topic.get('source_url') if topic.get('kind') == 'news' else None
    if src_url:
        outline['description'] = outline['description'] + NL + NL + 'Source: ' + src_url
    job['draft'] = {'title': outline['title'], 'description': outline['description'],
                    'tags': outline.get('tags', []), 'chapters': chapters}

    lines = ['TITLE: ' + outline['title'], '']
    for ch in chapters:
        lines += ['## ' + ch['title'], '']
        lines += [p['narration'] + NL for p in ch['paragraphs']]
        lines += ['FACTS TO VERIFY:'] + ['- ' + str(f) for f in ch['facts']] + ['']
    WORK.mkdir(exist_ok=True)
    path = WORK / 'script.txt'
    path.write_text(NL.join(lines), encoding='utf-8')
    tg.send_document(path, 'Сценарий длинного ролика: ' + outline['title'])
    job['status'] = 'await_insert'
    tg.send('Проверьте сценарий и факты. Затем пришлите свою вставку (вывод, сравнение или оценка, 40-100 слов, по-английски) командой /insert ваш текст. Если вставка не нужна: /noinsert.')

def _mmss(x):
    return '%d:%02d' % (int(x // 60), int(x % 60))

def render(job, cfg, insert_text):
    ensure_ffmpeg()
    WORK.mkdir(exist_ok=True)
    for f in WORK.glob('*'):
        if f.is_file():
            f.unlink()
    L = cfg['long']
    d = job['draft']
    scenes, marks = [], []
    half = len(d['chapters']) // 2
    for i, ch in enumerate(d['chapters']):
        marks.append((len(scenes), ch['title']))      # где начинается глава
        scenes += ch['paragraphs']
        if insert_text and i == half - 1:             # ваша вставка примерно в середине
            scenes.append({'narration': insert_text, 'visual_query': 'person thinking window'})
    audio = tts.synth_scenes(scenes, cfg, WORK)
    durs = audio['durs']
    total = sum(durs)
    cum = [0.0]
    for x in durs:
        cum.append(cum[-1] + x)
    # Главы в описании: YouTube строит по ним оглавление (первая метка 0:00, глав не меньше 3)
    chapter_lines = [_mmss(cum[idx]) + ' ' + title for idx, title in marks]
    description = d['description'] + NL + NL + NL.join(chapter_lines)

    subs.build_ass(audio['words'], WORK / 'subs.ass', L['width'], L['height'], L['font_size'], L['margin_v'], group=5)
    final = build.build_video(scenes, durs, WORK, L, 'landscape', cfg)
    script = {'title': d['title'], 'tags': d['tags'], 'description': description}
    video_id = yt.upload(final, script, cfg, long_description=description)
    job.update({'video_id': video_id, 'title': d['title'], 'description': description,
                'seconds': round(total), 'status': 'await_approval'})

    warn = '' if 330 <= total <= 720 else NL + 'ВНИМАНИЕ: длина вне диапазона 6-12 минут.'
    caption = ('Длинный ролик готов: ' + d['title'] + NL + 'Длительность: ' + _mmss(total) + warn + NL +
               'На YouTube он ПРИВАТНЫЙ: ' + yt.studio_url(video_id))
    buttons = [[{'text': 'Опубликовать', 'callback_data': 'a:' + job['id']},
                {'text': 'Отклонить', 'callback_data': 'r:' + job['id']}]]
    tg.send_video(build.make_preview(WORK, 480), caption, buttons)    # для длинных всегда лёгкое превью
    tg.send('Обложку для длинного ролика поставьте вручную в YouTube Studio (нужен подтверждённый телефон).')

