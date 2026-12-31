# Длинные ролики: сценарий по главам -> согласование -> рендер.
import json
import shutil

import build
import editorial
import llm
import prompts
import subs
import tts
import yt
from common import NL, WORK, set_stage
from pipeline import (ensure_ffmpeg, news_context, _script_roles_ok, _mid_hook_start,
                      _coral_ranges, _starts_with_number, retry_draft)
from visual_style import get_palette


def _outline_ok(d):
    return (isinstance(d, dict) and d.get('title') and d.get('description') and isinstance(d.get('chapters'), list)
            and len(d['chapters']) == 6 and isinstance(d.get('keywords'), list) and len(d['keywords']) == 5
            and all(isinstance(x, str) and x.strip() for x in d['keywords'])
            and len({x.strip().casefold() for x in d['keywords']}) == 5
            and isinstance(d.get('tags'), list) and 8 <= len(d['tags']) <= 12
            and all(isinstance(x, str) and x.strip() for x in d['tags'])
            and len({x.strip().casefold() for x in d['tags']}) == len(d['tags'])
            and all(isinstance(c, dict) and c.get('title') and c.get('goal') for c in d['chapters']))


def _chapter_ok(d, position=None):
    paragraphs = d.get('paragraphs') if isinstance(d, dict) else None
    if not isinstance(paragraphs, list) or not 3 <= len(paragraphs) <= 5:
        return False
    if not all(isinstance(p, dict) and p.get('narration') and p.get('visual_query')
               and p.get('visual_type', 'realistic') in ('realistic', 'animated', 'infographic')
               and p.get('role') in ('opening_hook', 'body', 'mid_hook', 'audience_question', 'final_cta')
               for p in paragraphs):
        return False
    roles = [p['role'] for p in paragraphs]
    if position == 0:
        return (roles[0] == 'opening_hook' and _starts_with_number(paragraphs[0]['narration'])
                and roles.count('mid_hook') == 0 and all(x == 'body' for x in roles[1:]))
    if position == 3:
        return roles[0] == 'mid_hook' and roles.count('mid_hook') == 1 and all(x in ('body', 'mid_hook') for x in roles)
    if position == 5:
        return roles[-2:] == ['audience_question', 'final_cta'] and all(x == 'body' for x in roles[:-2])
    if position is not None:
        return all(x == 'body' for x in roles)
    return True


def _draft_text(draft):
    lines = ['TITLE: ' + draft['title'], '']
    for ch in draft['chapters']:
        lines += ['## ' + ch['title'], '']
        lines += [p['narration'] for p in ch['paragraphs']]
        if ch.get('facts'):
            lines += ['', 'FACTS TO VERIFY:'] + ['- ' + str(f) for f in ch['facts']]
        lines.append('')
    return NL.join(lines)


def create_draft(job, cfg):
    context = news_context(job['topic'])
    progress = []
    return retry_draft(job, cfg, lambda candidate, settings: _create_long(candidate, settings, context, progress))


def _create_long(job, cfg, context, progress=None):
    # Local to this job and source. Only reuse the validated prefix of a partial draft.
    if progress is None:
        progress = []

    def part(index, prompt, check):
        if index < len(progress):
            cached = progress[index]
            if cfg.get('_draft_capture'):
                cfg['_draft_capture'](json.dumps(cached, ensure_ascii=False))
            return cached
        data = llm.ask_json(prompt, cfg, check=check)
        progress.append(data)
        return data

    L = cfg['long']
    topic = job['topic']
    source_block, fact_rule = context
    outline = part(0, prompts.LONG_OUTLINE.format(
        channel=cfg['channel_name'], niche=cfg['niche'], title=topic['title'],
        angle=topic['angle'], visual_type=topic.get('visual_type', 'realistic'), chapters=L['chapters'], source_block=source_block),
        check=lambda d: _outline_ok(d) or 'План Long: нужны шесть глав, пять ключевых фраз и 8–12 тегов.')
    outline_text = json.dumps(outline['chapters'], ensure_ascii=False)
    chapters, summary = [], 'nothing yet'
    for i, ch in enumerate(outline['chapters']):
        data = part(i + 1, prompts.LONG_CHAPTER.format(
            index=i + 1, channel=cfg['channel_name'], niche=cfg['niche'], title=outline['title'],
            visual_type=topic.get('visual_type', 'realistic'),
            outline=outline_text, ch_title=ch['title'], ch_goal=ch['goal'],
            words=L['words_per_chapter'], summary=summary, source_block=source_block, fact_rule=fact_rule,
            structure_rule=('Start with a numbered opening_hook paragraph; all remaining paragraphs in this chapter use body.' if i == 0 else
                            'Start this chapter with the single mid_hook paragraph; it should begin near the halfway point of the full video. Remaining paragraphs use body.' if i == 3 else
                            'End with audience_question then final_cta as the last two paragraphs.' if i == len(outline['chapters']) - 1 else
                            'All paragraphs are body; do not add a second opening or ending CTA.')),
            check=lambda d, pos=i: _chapter_ok(d, pos) or
            'Глава %d: нужны 3–5 абзацев с заданными ролями и описаниями кадров.' % (pos + 1))
        chapters.append({'title': ch['title'], 'paragraphs': data['paragraphs'], 'facts': data.get('facts', [])})
        summary = data.get('summary', summary)
    progress.clear()  # Whole-script/editorial rejection must invalidate all cached text.
    flat_scenes = [p for chapter in chapters for p in chapter['paragraphs']]
    if not _script_roles_ok(flat_scenes):
        raise llm.DraftRejected('Длинный сценарий не соответствует обязательной структуре хуков и финального CTA.')
    src_url = topic.get('source_url') if topic.get('kind') == 'news' else None
    if src_url:
        outline['description'] = outline['description'] + NL + NL + 'Source: ' + src_url
    job['draft'] = {'title': outline['title'], 'description': outline['description'],
                    'keywords': outline.get('keywords', []), 'tags': outline.get('tags', []), 'chapters': chapters}
    job['draft']['review_notes'] = editorial.review(job['draft'], topic, (source_block, fact_rule), cfg)
    job['fact_notes'] = [str(f) for ch in chapters for f in ch.get('facts', [])]
    return job


def valid_edit(d):
    chapters = d.get('chapters') if isinstance(d, dict) else None
    if not isinstance(chapters, list) or len(chapters) != 6:
        return False
    outline_ok = _outline_ok({
        'title': d.get('title'), 'description': d.get('description'),
        'keywords': d.get('keywords'), 'tags': d.get('tags'),
        'chapters': [{'title': c.get('title'), 'goal': 'ok'} for c in chapters if isinstance(c, dict)]
    })
    return (outline_ok and len(chapters) == 6
            and all(isinstance(c, dict) and _chapter_ok({'paragraphs': c.get('paragraphs')}, i)
                    for i, c in enumerate(chapters))
            and _script_roles_ok([p for c in chapters for p in c['paragraphs']]))


def apply_edited_draft(job, cfg, text):
    old = job.get('draft') or {}
    prompt = (
        'Convert the user-edited complete long-form video script into JSON. Preserve wording and meaning. '
        'Do not add unsupported facts. Return title, description, keywords (exactly 5 SEO phrases), tags (8-12 YouTube tags), chapters. Each chapter must have title, '
        'paragraphs (3-5 objects with role, narration, visual_query and visual_type), and facts (array). Exactly six chapters. ' +
        'Chapter 1 must start with numbered opening_hook; chapter 4 must start with the only mid_hook, targeting the halfway point of the full video; chapters 2, 3 and 5 use body roles only; chapter 6 must end with an audience_question inviting comments about their everyday lives, then a final_cta asking viewers to like, subscribe and share with friends. '
        'Prior title: ' + str(old.get('title', '')) + '\nUSER EDITED SCRIPT:\n' + text
    )
    data = llm.ask_edited_json(prompt, cfg, check=valid_edit)
    data['review_notes'] = editorial.review(data, job['topic'], news_context(job['topic']), cfg)
    job['draft'] = data
    job['fact_notes'] = [str(f) for ch in data['chapters'] for f in ch.get('facts', [])]
    return job


def _mmss(x):
    return '%d:%02d' % (int(x // 60), int(x % 60))


def prepare_voice(job, cfg, output_dir):
    ensure_ffmpeg()
    L = cfg['long']
    out = output_dir
    out.mkdir(parents=True, exist_ok=True)
    scenes = [p for ch in job['draft']['chapters'] for p in ch['paragraphs']]
    if not _script_roles_ok(scenes):
        raise RuntimeError('Длинный сценарий не соответствует обязательной структуре хуков и финального CTA.')
    set_stage('synthesize_voice')
    audio = tts.synth_scenes(scenes, cfg, out)
    set_stage('validate_voice_duration')
    duration = sum(audio['durs'])
    mid_start = _mid_hook_start(scenes, audio['durs'])
    mid_ratio = mid_start / duration if duration else 0.0
    if not 0.45 <= mid_ratio <= 0.55:
        raise RuntimeError('Второй хук длинного видео начинается на %.1f%% длительности (%.1f сек. из %.1f сек.); требуется середина видео — 45–55%%. Перераспределите главы/абзацы и повторите этап озвучки.' % (mid_ratio * 100, mid_start, duration))
    if not (int(L.get('min_seconds', 360)) <= duration <= int(L.get('max_seconds', 600))):
        raise RuntimeError('Длительность озвучки длинного видео вне диапазона 6–10 минут: %.1f сек. Исправьте сценарий до рендера.' % duration)
    tts.save_manifest(audio, out / 'audio_manifest.json')
    return {'audio_seconds': round(sum(audio['durs']), 2), 'scenes': len(audio['durs'])}


def render_draft(job, cfg, output_dir=None):
    ensure_ffmpeg()
    out = output_dir or WORK
    out.mkdir(parents=True, exist_ok=True)
    for f in list(out.iterdir()):
        if build.keep_cached_scene(f, cfg):
            continue
        if f.name == 'audio_manifest.json' or f.name == 'narration.mp3' or (f.is_file() and f.name.startswith('a') and f.suffix == '.mp3'):
            continue
        if f.is_file():
            f.unlink()
        elif f.is_dir():
            shutil.rmtree(f)
    L = cfg['long']
    d = job['draft']
    scenes, marks = [], []
    for ch in d['chapters']:
        marks.append((len(scenes), ch['title']))
        scenes.extend(ch['paragraphs'])
    if not (out / 'audio_manifest.json').exists() or not (out / 'narration.mp3').exists():
        raise RuntimeError('Не найдены сохранённые материалы озвучки. Повторите отдельный этап voice.')
    audio = tts.load_manifest(out / 'audio_manifest.json')
    durs = audio['durs']
    total = sum(durs)
    cum = [0.0]
    for x in durs:
        cum.append(cum[-1] + x)
    chapter_lines = [_mmss(cum[idx]) + ' ' + title for idx, title in marks]
    description = d['description'] + NL + NL + NL.join(chapter_lines)
    def prepare_captions(fallback_scenes, type_words=(), motion_captions=()):
        captions = [row for row in audio['words'] if (row[0], row[1]) not in type_words]
        subs.build_ass(captions, out / 'subs.ass', L['width'], L['height'], L['font_size'], L['margin_v'],
                       group=5, keywords=d.get('keywords', []), palette=get_palette(cfg),
                       coral_ranges=_coral_ranges(scenes, durs), scene_durations=durs,
                       centered_scenes=fallback_scenes, keyword_pulse=bool(motion_captions),
                       motion_captions=motion_captions)

    final = build.build_video(scenes, durs, out, L, 'landscape', cfg, prepare_captions=prepare_captions,
                              words=audio['words'], recent=job.get('recent_visual_assets', ()), title=d['title'])
    from pipeline import verify_video
    set_stage('verify_final_video')
    verified_duration = verify_video(final, min_seconds=L.get('min_seconds', 360), max_seconds=L.get('max_seconds', 600), expected_width=L['width'], expected_height=L['height'], min_fps=29.5)
    preview = build.make_preview(out, 480)
    set_stage('youtube_upload')
    script = {'title': d['title'], 'keywords': d.get('keywords', []), 'tags': d.get('tags', []), 'description': description}
    video_id = yt.upload(final, script, cfg, long_description=description, job_id=job.get('id'), receipt_path=out / 'upload_receipt.json', duration_seconds=verified_duration)
    asset_manifest = json.loads((out / 'asset_manifest.json').read_text(encoding='utf-8')) if (out / 'asset_manifest.json').exists() else []
    return {'video_id': video_id, 'title': d['title'], 'description': description,
            'seconds': round(verified_duration), 'kind': 'long', 'preview_path': str(preview),
            'warning': '',
            'fact_notes': job.get('fact_notes', []), 'source_url': job['topic'].get('source_url', ''),
            'assets': asset_manifest}


def render(job, cfg, insert_text=''):
    # Сохранён для совместимости; новые задания не используют пользовательские вставки.
    if insert_text:
        job = dict(job)
        job['draft'] = dict(job['draft'])
        job['draft']['chapters'] = [dict(c) for c in job['draft']['chapters']]
        idx = max(0, len(job['draft']['chapters']) // 2 - 1)
        job['draft']['chapters'][idx]['paragraphs'].append(
            {'narration': insert_text, 'visual_query': 'person thinking by a window'})
    return render_draft(job, cfg)
