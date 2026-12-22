"""Изолированный исполнитель. Не читает и никогда не изменяет state.json."""
import json
import os
import shutil
import traceback
from pathlib import Path

import common
import pipeline


def main():
    mode = os.environ.get('WORKER_MODE', '').strip()
    raw = os.environ.get('WORKER_JOB_JSON', '')
    if mode not in ('draft', 'render'):
        raise SystemExit('WORKER_MODE должен быть draft или render')
    if not raw:
        raise SystemExit('Не передан WORKER_JOB_JSON')
    job = json.loads(raw)
    if not isinstance(job, dict) or not job.get('id') or not job.get('topic'):
        raise SystemExit('Некорректное задание worker')

    cfg = common.load_config()
    out = common.ROOT / 'worker-output'
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    try:
        if mode == 'draft':
            if job.get('kind') == 'long':
                import long_form
                job = long_form.create_draft(job, cfg)
            else:
                job = pipeline.create_draft(job, cfg)
            (out / 'script.txt').write_text(
                _script_text(job), encoding='utf-8')
            result = {'ok': True, 'mode': mode, 'job': job}
        else:
            if not job.get('draft'):
                raise ValueError('Для render требуется согласованный draft')
            if job.get('kind') == 'long':
                import long_form
                meta = long_form.render_draft(job, cfg, out)
            else:
                meta = pipeline.render_draft(job, cfg, out)
            preview_src = Path(meta.pop('preview_path'))
            preview_dst = out / 'preview.mp4'
            if preview_src.resolve() != preview_dst.resolve():
                shutil.copy2(preview_src, preview_dst)
            result = {'ok': True, 'mode': mode, 'job_id': job['id'], 'meta': meta}
        (out / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        _copy_usage(out)
        _remove_heavy_files(out)
    except Exception as exc:
        failure = {'ok': False, 'mode': mode, 'job_id': job.get('id'),
                   'error': repr(exc), 'traceback': traceback.format_exc()[-12000:]}
        (out / 'result.json').write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding='utf-8')
        _copy_usage(out)
        raise


def _copy_usage(out):
    usage = common.ROOT / 'usage.json'
    if usage.exists():
        shutil.copy2(usage, out / 'usage.json')


def _remove_heavy_files(out):
    # Итоговое видео уже загружено в YouTube; в artifact оставляем только превью и метаданные.
    for item in out.iterdir():
        if item.name in ('preview.mp4', 'result.json', 'script.txt', 'usage.json'):
            continue
        if item.is_file():
            item.unlink()
        elif item.is_dir():
            shutil.rmtree(item)


def _script_text(job):
    d = job.get('draft') or {}
    lines = ['TITLE: ' + str(d.get('title', ''))]
    if job.get('kind') == 'long':
        for ch in d.get('chapters', []):
            lines += ['', '## ' + str(ch.get('title', ''))]
            for paragraph in ch.get('paragraphs', []):
                lines += [str(paragraph.get('narration', '')), 'VISUAL: ' + str(paragraph.get('visual_query', ''))]
            if ch.get('facts'):
                lines += ['FACTS TO VERIFY:'] + ['- ' + str(x) for x in ch['facts']]
    else:
        lines += ['', str(d.get('description', '')), '']
        for i, scene in enumerate(d.get('scenes', []), 1):
            lines += ['', 'SCENE %d' % i, str(scene.get('narration', '')),
                      'VISUAL: ' + str(scene.get('visual_query', ''))]
    return '\n'.join(lines)


if __name__ == '__main__':
    main()
