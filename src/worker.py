"""Изолированный исполнитель. Не читает и никогда не изменяет state.json."""
import json
import os
import re
import shutil
import traceback
from time import monotonic
from tempfile import TemporaryDirectory
from pathlib import Path

import common
import observability
import codex_smart as smart
import art_bridge
import final_archive
import pipeline
from shot_beats import MotionDefect


def _art_failure(error, job, stage):
    receipt = job.get('art_receipt')
    if not isinstance(receipt, dict):
        return {}
    if isinstance(error, MotionDefect):
        code = 'MOTION_DEFECT'
    elif stage in ('restore_private_art', 'search_video_assets') and isinstance(error, art_bridge.BridgeError):
        message = str(error)
        code = message.split(':', 1)[0]
        if message == 'Хеш каталога не совпадает':
            code = 'CATALOG_HASH_MISMATCH'
        elif re.fullmatch(r'Art bridge HTTP (?:429|5\d\d)', message):
            code = 'BRIDGE_HTTP'
        elif message == 'Art bridge временно недоступен':
            code = 'BRIDGE_UNAVAILABLE'
    else:
        return {}
    if code not in common.ART_FAILURE_CODES:
        return {}
    result = dict(reason_code=code, art_receipt_digest=art_bridge.digest(receipt),
                  voice_run_id=job.get('voice_artifact_run_id'))
    if isinstance(error, art_bridge.DuplicateBaseError):
        result['repair_shots'] = error.shots
    return result


def _redact_secrets(text):
    # GitHub маскирует секреты в журнале, но не в файлах artifact и сообщениях Telegram.
    for name, value in os.environ.items():
        if value and name.endswith(('_KEY', '_TOKEN', '_SECRET', '_CLIENT_ID', '_ACCOUNT_ID')):
            text = text.replace(value, '[скрыто]')
    return text


def _draft_id(job):
    return art_bridge.draft_id(job)


def _verify_voice(folder, job):
    receipt = json.loads((folder / 'result.json').read_text(encoding='utf-8'))
    if (receipt.get('ok') is not True or receipt.get('mode') != 'voice'
            or receipt.get('job_id') != job['id'] or receipt.get('draft_id') != _draft_id(job)
            or not all((folder / name).is_file() for name in ('narration.mp3', 'audio_manifest.json'))):
        raise RuntimeError('Озвучка отсутствует или относится к другой версии сценария')


def _create_art_request(job, cfg, out, bridge, run_id):
    from semantic_motion import serialize
    from tts import load_manifest
    orientation = 'landscape' if job.get('kind') == 'long' else 'portrait'
    binding = dict(version=1, job_id=job['id'], draft_id=_draft_id(job), orientation=orientation,
                   voice_run_id=run_id, voice_sha256=art_bridge.file_digest(out/'narration.mp3'),
                   timing_sha256=art_bridge.file_digest(out/'audio_manifest.json'), epoch=0)

    if smart.enabled(cfg):
        binding['smart'] = {stage: smart.route(stage, job['kind'])
                            for stage in ('motion','layers','quality')}
    if orientation == 'portrait' or smart.enabled(cfg):
        import motion_director
        binding['motion_version'] = motion_director.VERSION
        if orientation == 'portrait' and smart.enabled(cfg):
            from short_visual_standard import VERSION
            binding['motion_version'] = VERSION

    def plan():
        data = load_manifest(out/'audio_manifest.json')
        draft = job['draft']
        scenes = ([dict(p, _chapter=i) for i, ch in enumerate(draft['chapters']) for p in ch['paragraphs']]
                  if orientation == 'landscape' else draft['scenes'])
        # Provider diagnostics can contain response fragments. Keep those out of the public log.
        os.environ['MUZALIN_STAGE'] = 'storyboard'
        if orientation == 'portrait':
            if binding['motion_version'] == 6:
                from short_visual_standard import plan as still_plan
                return still_plan(scenes, data, cfg)
            checkpoints = out.parent / '.storyboard-checkpoints' / art_bridge.digest(binding)
            return motion_director.direct(scenes, data, cfg, checkpoint_dir=checkpoints)
        return serialize(scenes, data['durs'], data['words'], cfg, private=True)

    if orientation == 'portrait' or smart.enabled(cfg):
        return bridge.directed(binding, plan)
    return bridge.publish(binding, plan)


def _render_job(job, cfg, out):
    if job.get('kind') == 'long':
        import long_form
        return long_form.render_draft(job, cfg, out)
    import mix_review
    return mix_review.process(job, cfg, out, _draft_id(job))


def _render_with_art(job, cfg, out):
    if job.get('kind') == 'short' and job.get('mix_run'):
        return _render_job(job, cfg, out)
    common.set_stage('restore_private_art')
    ref, receipt = job.get('art_request'), job.get('art_receipt')
    run_id = job.get('voice_artifact_run_id')
    if not art_bridge.pointer_ok(ref, job['id'], _draft_id(job), run_id) or not isinstance(receipt,dict):
        raise art_bridge.BridgeError('Ожидаю иллюстрации к текущему заданию')
    bridge = art_bridge.Bridge(cfg)
    orientation = 'landscape' if job.get('kind') == 'long' else 'portrait'
    with TemporaryDirectory(prefix='private-art-') as temp:
        catalog = Path(temp)
        consumed = bridge.materialize(ref, receipt, catalog, art_bridge.file_digest(out/'narration.mp3'),
                                      art_bridge.file_digest(out/'audio_manifest.json'), orientation)
        if bridge.event_branch and ref.get('motion_version', 0) >= 5:
            bridge.assert_receipt_current(ref, receipt, normalized=True)
        if final_archive.mode() != 'OFF':
            try:
                shutil.copytree(catalog, final_archive.STAGING)
            except OSError:
                common.log('Не удалось подготовить копию слоёв')
        visual = dict(cfg['video_sources'], local_library_root=temp)
        cache = None
        if os.getenv('GITHUB_ACTIONS') and os.getenv('ART_BRIDGE_TOKEN'):
            cache = dict(binding=[job['id'], _draft_id(job), run_id], run=job.get('picture_run'))
        meta = _render_job(job, dict(cfg, video_sources=visual, _bound_art=consumed, _visual_cache=cache), out)
    return meta


def _generation(job, cfg, mode):
    sources = cfg.get('video_sources') or {}
    try:
        usage = json.loads((common.ROOT / 'usage.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        usage = {}
    stage = 'mix' if mode == 'render' and job.get('mix_run') else mode
    return dict(route=smart.route(stage,job['kind']) if smart.enabled(cfg) else None,
                models=sorted(usage.get('token_usage', {})), commit=os.getenv('GITHUB_SHA'),
                run=os.getenv('GITHUB_RUN_ID'), mode=mode, kind=job.get('kind'),
                revision=job.get('script_revision'), voice=cfg.get('tts_voice'), rate=cfg.get('tts_rate'),
                renderer=sources.get('anime_renderer'), semantic=sources.get('semantic_motion'),
                format={k:v for k,v in cfg.get(job.get('kind'), {}).items()
                        if k in ('width', 'height', 'font_size', 'margin_v', 'min_seconds', 'max_seconds')},
                art_commit=(job.get('art_receipt') or {}).get('commit'),
                voice_run=job.get('voice_artifact_run_id'), picture_run=job.get('picture_run'),
                mix_db=job.get('mix_level'), mix_index=job.get('mix_index'))


def main():
    mode = os.environ.get('WORKER_MODE', '').strip()
    from private_worker import snapshot
    if mode not in ('draft', 'voice', 'render'):
        raise SystemExit('WORKER_MODE должен быть draft, voice или render')
    job = snapshot(common.load_config(), mode, os.environ['WORKER_REQUEST_ID'])
    if not isinstance(job, dict) or not job.get('id') or not job.get('topic'):
        raise SystemExit('Некорректное задание worker')

    job.pop('_storage_retry', None)
    if final_archive.mode() != 'OFF':
        job.pop('storage_pins', None)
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
        plan = smart.worker_plan(job, mode, cfg)
        if plan:
            common.log('Smart route', plan)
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
            bridge = art_bridge.Bridge(cfg) if art_bridge.enabled(cfg) else None
            run_id = int(os.environ['GITHUB_RUN_ID']) if bridge else None
            if job.get('kind') == 'long':
                import long_form
                meta = long_form.prepare_voice(job, cfg, out)
            else:
                meta = pipeline.prepare_voice(job, cfg, out)
            result = {'ok': True, 'mode': mode, 'job_id': job['id'], 'audio': meta, 'draft_id': _draft_id(job)}
            if bridge:
                common.set_stage('submit_private_art')
                result['art_request'] = _create_art_request(job, cfg, out, bridge, run_id)
        else:
            if not job.get('draft'):
                raise ValueError('Для render требуется согласованный draft')
            if job.get('kind') != 'short' or not job.get('mix_run'):
                voice_run_id = job.get('voice_artifact_run_id')
                if not voice_run_id:
                    raise ValueError('Не указан voice_artifact_run_id для отдельного этапа озвучки')
                common.set_stage('restore_voice_artifact')
                voice_dir = out / 'voice-source'
                final_archive.download(voice_run_id, voice_dir, common.gh)
                _verify_voice(voice_dir, job)
                for item in voice_dir.iterdir():
                    if item.is_file() and (item.name == 'audio_manifest.json' or item.name == 'narration.mp3' or (item.name.startswith('a') and item.suffix == '.mp3')):
                        shutil.copy2(item, out / item.name)
                shutil.rmtree(voice_dir, ignore_errors=True)
                if not (out / 'audio_manifest.json').exists():
                    raise RuntimeError('В voice artifact отсутствуют файлы озвучки')
            if job.get('art_request') and not art_bridge.enabled(cfg):
                raise art_bridge.BridgeError('Профиль приватных иллюстраций выключен')
            meta = _render_with_art(job, cfg, out) if art_bridge.enabled(cfg) else _render_job(job, cfg, out)
            if meta.get('video_id') and not meta.get('review_mix') and final_archive.configured(cfg):
                meta['archive_requested'] = True
            preview_src = Path(meta.pop('preview_path'))
            preview_dst = out / 'preview.mp4'
            if preview_src.resolve() != preview_dst.resolve():
                shutil.copy2(preview_src, preview_dst)
            result = {'ok': True, 'mode': mode, 'job_id': job['id'], 'meta': meta}
        result['generation'] = _generation(job, cfg, mode)
        if (out / 'picture.enc').is_file():
            result['picture_cached'] = True
        (out / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        _copy_usage(out)
        if final_archive.mode() != 'OFF':
            try:
                final_archive.capture(job, result, out)
            except Exception:
                common.log('Не удалось подготовить архив. Не подтверждать сохранение.')
            result['storage'] = dict(run=os.environ['GITHUB_RUN_ID'], backup=False, error='checkpoint')
            (out/'result.json').write_bytes(final_archive.encode(result))
        _remove_heavy_files(out, 'mix' if result.get('meta', {}).get('review_mix') else mode,
                            keep_master=final_archive.mode() != 'OFF' or result.get('meta', {}).get('archive_requested') is True)
    except Exception as exc:
        if mode == 'render':
            common.increment_usage('video_generation_failures')
        elif mode == 'voice':
            common.increment_usage('voice_generation_failures')
        failure = {'ok': False, 'mode': mode, 'job_id': job.get('id'),
                   'failed_stage': common.current_stage(), 'error': _redact_secrets(repr(exc)),
                   'traceback': _redact_secrets(traceback.format_exc())[-12000:]}
        if mode == 'render' and not job.get('mix_run'):
            failure.update(_art_failure(exc, job, common.current_stage()))
        failure['generation'] = _generation(job, cfg, mode)
        if (out / 'picture.enc').is_file():
            failure['picture_cached'] = True
        if isinstance(exc, MotionDefect):
            failure['repair_shots'] = exc.shots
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
    if mode in ('mix', 'failed'):
        keep.add('picture.enc')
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
    started = monotonic()
    trace = observability.start_operation(os.getenv('WORKER_REQUEST_ID') or 'worker')
    try:
        main()
    except Exception as exc:
        observability.emit('worker_execution', since=started, reason='FAILED')
        raise SystemExit('Worker failed at %s (%s)' % (common.current_stage(), type(exc).__name__)) from None
    else:
        observability.emit('worker_execution', since=started, reason='SUCCEEDED')
    finally:
        observability.end_update(trace)
