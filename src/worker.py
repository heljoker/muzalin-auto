"""Изолированный исполнитель. Не читает и никогда не изменяет state.json."""
import hashlib
import json
import os
import shutil
import traceback
from pathlib import Path

import common
import final_archive
import pipeline


def _redact_secrets(text):
    # GitHub маскирует секреты в журнале, но не в файлах artifact и сообщениях Telegram.
    for name, value in os.environ.items():
        if value and name.endswith(('_KEY', '_TOKEN', '_SECRET', '_CLIENT_ID', '_ACCOUNT_ID')):
            text = text.replace(value, '[скрыто]')
    return text


def _draft_id(job):
    payload = [job.get('kind'), job.get('script_revision'), job['draft']]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _verify_voice(folder, job):
    receipt = json.loads((folder / 'result.json').read_text(encoding='utf-8'))
    if (receipt.get('ok') is not True or receipt.get('mode') != 'voice'
            or receipt.get('job_id') != job['id'] or receipt.get('draft_id') != _draft_id(job)
            or not all((folder / name).is_file() for name in ('narration.mp3', 'audio_manifest.json'))):
        raise RuntimeError('Озвучка отсутствует или относится к другой версии сценария')


def main():
    mode = os.environ.get('WORKER_MODE', '').strip()
    raw = os.environ.get('WORKER_JOB_JSON', '')
    if mode not in ('draft', 'voice', 'render'):
        raise SystemExit('WORKER_MODE должен быть draft, voice или render')
    if not raw:
        raise SystemExit('Не передан WORKER_JOB_JSON')
    job = json.loads(raw)
    if not isinstance(job, dict) or not job.get('id') or not job.get('topic'):
        raise SystemExit('Некорректное задание worker')

    # Worker starts from the exact coordinator snapshot captured at dispatch.
    common.apply_usage_baseline(job.get('_usage_baseline'))
    stage_label = {'draft': 'script_generation', 'voice': 'voice_generation', 'render': 'video_generation'}[mode]
    os.environ['MUZALIN_STAGE'] = stage_label
    common.set_stage(stage_label)
    if mode == 'render':
        common.increment_usage('video_generation_attempts')
    elif mode == 'voice':
        common.increment_usage('voice_generation_attempts')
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
        elif mode == 'voice':
            if job.get('manual_script') or not job.get('draft'):
                raise ValueError('Для voice требуется согласованный draft')
            if job.get('kind') == 'long':
                import long_form
                meta = long_form.prepare_voice(job, cfg, out)
            else:
                meta = pipeline.prepare_voice(job, cfg, out)
            result = {'ok': True, 'mode': mode, 'job_id': job['id'], 'audio': meta, 'draft_id': _draft_id(job)}
        else:
            if not job.get('draft'):
                raise ValueError('Для render требуется согласованный draft')
            if job.get('kind') != 'short' or not job.get('mix_run'):
                voice_run_id = job.get('voice_artifact_run_id')
                if not voice_run_id:
                    raise ValueError('Не указан voice_artifact_run_id для отдельного этапа озвучки')
                common.set_stage('restore_voice_artifact')
                voice_dir = out / 'voice-source'
                common.gh('run', 'download', str(voice_run_id), '-n', 'worker-output', '-D', str(voice_dir), timeout=300)
                _verify_voice(voice_dir, job)
                for item in voice_dir.iterdir():
                    if item.is_file() and (item.name == 'audio_manifest.json' or item.name == 'narration.mp3' or (item.name.startswith('a') and item.suffix == '.mp3')):
                        shutil.copy2(item, out / item.name)
                shutil.rmtree(voice_dir, ignore_errors=True)
                if not (out / 'audio_manifest.json').exists():
                    raise RuntimeError('В voice artifact отсутствуют файлы озвучки')
            if job.get('kind') == 'long':
                import long_form
                meta = long_form.render_draft(job, cfg, out)
            else:
                import mix_review
                meta = mix_review.process(job, cfg, out, _draft_id(job))
            if meta.get('video_id') and not meta.get('review_mix') and final_archive.configured(cfg):
                meta['archive_requested'] = True
            preview_src = Path(meta.pop('preview_path'))
            preview_dst = out / 'preview.mp4'
            if preview_src.resolve() != preview_dst.resolve():
                shutil.copy2(preview_src, preview_dst)
            result = {'ok': True, 'mode': mode, 'job_id': job['id'], 'meta': meta}
        (out / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        _copy_usage(out)
        _remove_heavy_files(out, 'mix' if result.get('meta', {}).get('review_mix') else mode,
                            keep_master=result.get('meta', {}).get('archive_requested') is True)
    except Exception as exc:
        if mode == 'render':
            common.increment_usage('video_generation_failures')
        elif mode == 'voice':
            common.increment_usage('voice_generation_failures')
        failure = {'ok': False, 'mode': mode, 'job_id': job.get('id'),
                   'failed_stage': common.current_stage(), 'error': _redact_secrets(repr(exc)),
                   'traceback': _redact_secrets(traceback.format_exc())[-12000:]}
        (out / 'result.json').write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding='utf-8')
        _copy_usage(out)
        _remove_heavy_files(out, 'failed', keep_master=(
            mode == 'render' and bool(final_archive.configured(cfg)) and (out / 'upload_receipt.json').is_file()
        ))
        raise RuntimeError(failure['error']) from None


def _copy_usage(out):
    usage = common.ROOT / 'usage.json'
    if usage.exists():
        shutil.copy2(usage, out / 'usage.json')


def _remove_heavy_files(out, mode='render', *, keep_master=False):
    # В voice artifact сохраняем только аудио, тайминги и служебные метаданные.
    keep = {'result.json', 'usage.json', 'script.txt', 'upload_receipt.json'}
    if mode == 'voice':
        keep.update({'audio_manifest.json', 'narration.mp3'})
    elif mode == 'mix':
        keep.update({'preview.mp4', 'narration.mp3'})
    elif mode in ('render', 'failed'):
        keep.update({'preview.mp4', 'asset_manifest.json'})
    if keep_master:
        keep.add('final.mp4')
    for item in list(out.iterdir()):
        if item.name in keep or (mode == 'voice' and item.is_file() and item.name.startswith('a') and item.suffix == '.mp3'):
            continue
        if item.is_file():
            item.unlink()
        elif item.is_dir():
            shutil.rmtree(item)


def _script_text(job):
    if job.get('manual_script'):
        return job['manual_script']
    d = job.get('draft') or {}
    lines = ['TITLE: ' + str(d.get('title', '')), 'DESCRIPTION: ' + str(d.get('description', '')),
             'SEO KEYWORDS: ' + ', '.join(str(x) for x in d.get('keywords', [])),
             'YOUTUBE TAGS: ' + ', '.join(str(x) for x in d.get('tags', []))]
    if job.get('kind') == 'long':
        for ch in d.get('chapters', []):
            lines += ['', '## ' + str(ch.get('title', ''))]
            for paragraph in ch.get('paragraphs', []):
                lines += ['ROLE: ' + str(paragraph.get('role', 'body')), str(paragraph.get('narration', '')), 'VISUAL TYPE: ' + str(paragraph.get('visual_type', 'realistic')),
                          'VISUAL: ' + str(paragraph.get('visual_query', ''))]
            if ch.get('facts'):
                lines += ['FACTS TO VERIFY:'] + ['- ' + str(x) for x in ch['facts']]
    else:
        for i, scene in enumerate(d.get('scenes', []), 1):
            lines += ['', 'SCENE %d — %s' % (i, str(scene.get('role', 'body'))), str(scene.get('narration', '')),
                      'VISUAL TYPE: ' + str(scene.get('visual_type', 'realistic')),
                      'VISUAL: ' + str(scene.get('visual_query', ''))]
    return '\n'.join(lines)


if __name__ == '__main__':
    main()
