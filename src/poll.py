# Telegram coordinator. Только этот процесс владеет state.json; worker возвращает результаты через artifacts.
import datetime
import json
import os
import shutil
import time
import traceback
import uuid

import common
import llm
import long_form
import pipeline
import send_topics
from topic_task import TopicTask
import tg
import requests
import yt
from common import (BTN_LONG, BTN_SHORT, BTN_STOP, BTN_RESTART, NL, env,
                    load_config, load_state, log, save_state)

LONG_POLL_SECONDS = 25
ACTIVE_WORKER_STATES = ('worker_draft', 'worker_voice', 'worker_render')


def _authorized(update):
    msg = update.get('message') or (update.get('callback_query') or {}).get('message') or {}
    return str((msg.get('chat') or {}).get('id')) == str(env('TELEGRAM_CHAT_ID'))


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
    return NL.join(lines)


def _send_script(job):
    from pathlib import Path
    path = common.WORK / ('script-' + job['id'] + '.txt')
    path.parent.mkdir(exist_ok=True)
    path.write_text(_script_text(job), encoding='utf-8')
    buttons = [[{'text': 'Согласовано', 'callback_data': 'approve_script:' + job['id']}],
               [{'text': 'Редакция', 'callback_data': 'edit_script:' + job['id']}]]
    try:
        tg.send_document(path, 'Сценарий для согласования (версия %d): %s' %
                         (job.get('script_revision', 1), job.get('draft', {}).get('title', job['topic']['title'])))
        tg.send('Проверьте полный сценарий. Для продолжения нажмите «Согласовано». Для изменений нажмите «Редакция» и пришлите исправленный полный текст отдельным сообщением. До согласования генерация не продолжится.', buttons)
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _clear_inline_buttons(cb):
    message = cb.get('message') or {}
    chat = message.get('chat') or {}
    if not chat.get('id') or not message.get('message_id'):
        return
    try:
        tg.call('editMessageReplyMarkup', chat_id=chat['id'], message_id=message['message_id'],
                reply_markup=json.dumps({'inline_keyboard': []}))
    except Exception as e:
        log('Не удалось убрать временные кнопки:', repr(e))

def _start_worker(state, job, mode):
    if state.get('control', {}).get('stopped'):
        return False
    if state.get('worker'):
        return False
    job['_usage_baseline'] = common.usage_snapshot()
    job['dispatch_request_id'] = uuid.uuid4().hex
    job['worker_mode'] = mode
    job['dispatch_requested_at'] = time.time()
    job['status'] = {'draft': 'worker_draft', 'voice': 'worker_voice', 'render': 'worker_render'}[mode]
    job['updated'] = time.time()
    save_state(state)
    common.persist('job: worker queued')
    try:
        run_id = common.dispatch_worker(mode, job)
    except Exception as dispatch_error:
        # Any failure after dispatch was attempted is ambiguous: the workflow may exist.
        # Keep the queue blocked until the user adopts the run or confirms it does not exist.
        job['status'] = 'dispatch_uncertain'
        job['error'] = repr(dispatch_error)
        state.setdefault('control', {})['dispatch_uncertain'] = True
        save_state(state)
        common.persist('worker: dispatch outcome uncertain')
        raise
    state['worker'] = {'run_id': int(run_id), 'job_id': job['id'], 'mode': mode, 'started': time.time()}
    save_state(state)
    common.persist('job: worker dispatched')
    stage_message = {'draft': 'Готовлю сценарий', 'voice': 'Сценарий утверждён. Начинаю отдельный этап озвучки',
                     'render': 'Озвучка готова. Начинаю подбор видеоматериалов и сборку'}[mode]
    tg.send(stage_message + '. Задание №' + job['id'] + '.')
    return True


def _resume_current(state):
    """Повторяет только сохранённую незавершённую стадию; не перескакивает через согласования."""
    if state.get('control', {}).get('stopped') or state.get('worker'):
        return
    job = state.get('current')
    if not job:
        _start_next(state)
        return
    status = job.get('status')
    if status == 'queued_draft':
        mode = 'draft'
    elif status == 'queued_voice':
        mode = 'voice'
    elif status == 'queued_render':
        mode = 'render'
    else:
        return
    try:
        _start_worker(state, job, mode)
    except Exception:
        if not state.get('control', {}).get('dispatch_uncertain'):
            job['status'] = 'failed'
        job['error'] = traceback.format_exc()[-5000:]
        save_state(state)
        common.persist('worker: resume dispatch failed')
        tg.send('Не удалось восстановить этап %s: %s' % (mode, job['error'][-1000:]))

def _notify_queue_finished(state):
    control = state.setdefault('control', {})
    if control.get('queue_active') and not control.get('queue_finished_notified') and not state.get('current') and not state.get('queue'):
        control['queue_finished_notified'] = True
        save_state(state)
        common.persist('queue: completed')
        tg.send('Все задания очереди завершены. Генерация остановлена. Чтобы начать новый цикл, нажмите «▶ Шортс сейчас» или «▶ Длинное видео сейчас».')


def _start_next(state):
    if state.get('control', {}).get('dispatch_uncertain'):
        return
    if state.get('control', {}).get('stopped') or state.get('worker') or state.get('current'):
        return
    if not state.get('queue'):
        _notify_queue_finished(state)
        return
    job = state['queue'].pop(0)
    job['generation_started'] = False
    state['current'] = job
    save_state(state)
    common.persist('queue: dispatch intent')
    try:
        if not _start_worker(state, job, 'draft'):
            raise RuntimeError('Worker не был запущен: coordinator занят или остановлен')
        job['generation_started'] = True
        send_topics.set_topic_status(state, job['topic'], 'used')
        save_state(state)
        common.persist('queue: worker started; topic used')
    except Exception:
        job['error'] = traceback.format_exc()[-5000:]
        # A run_id may already be saved when a later persistence/Telegram call fails.
        # In that case dispatch is confirmed and the topic must be marked used.
        active_worker = state.get('worker')
        if active_worker and active_worker.get('job_id') == job.get('id') and active_worker.get('run_id'):
            job['generation_started'] = True
            send_topics.set_topic_status(state, job['topic'], 'used')
            save_state(state)
            try:
                common.persist('queue: confirmed worker after post-dispatch error')
            except Exception as persist_error:
                log('Не удалось сохранить подтверждённый старт worker:', repr(persist_error))
            tg.send('Worker запущен (run ID сохранён), но coordinator получил ошибку после запуска. Продолжаю отслеживание; повторный запуск не выполняется. ' + job['error'][-700:])
            return
        job['status'] = 'failed'
        # Dispatch can time out after GitHub accepted workflow_dispatch. Keep a blocking
        # uncertain state rather than risk starting a second worker or falsely marking topic used.
        job['status'] = 'dispatch_uncertain'
        job['generation_started'] = False
        state.setdefault('control', {})['dispatch_uncertain'] = True
        save_state(state)
        common.persist('queue: dispatch outcome uncertain')
        tg.send('GitHub не подтвердил ID запуска worker. Запуск мог быть принят, поэтому я не запускаю повторно и не помечаю тему использованной. Проверьте Actions → worker. До выяснения новый worker не будет запущен. ' + job['error'][-1000:])



def _recover_upload_from_youtube(state, job, worker, reason):
    """Best-effort orphan recovery; absence from search never authorizes another upload."""
    if not job or job.get('video_id') or not worker or worker.get('mode') != 'render':
        return False
    try:
        recovered = yt.find_upload_by_job(job.get('id'))
    except Exception as e:
        log('YouTube upload recovery lookup failed:', repr(e))
        return False
    if not recovered:
        return False
    job.update(recovered)
    job['status'] = 'await_ready'
    job['recovery_note'] = reason
    state['worker'] = None
    save_state(state)
    try:
        common.persist('video: recovered orphan upload from YouTube metadata')
    except Exception as persist_error:
        log('Не удалось сразу сохранить восстановленный YouTube ID:', repr(persist_error))
    buttons = [[{'text': '🌐 Опубликовать', 'callback_data': 'publish:' + job['id']}],
               [{'text': '🔒 Оставить приватным', 'callback_data': 'keep_private:' + job['id']}]]
    try:
        tg.send('Найдена приватная загрузка YouTube по маркеру задания. Превью artifact недоступен, но видео сохранено.' + NL +
                'Название: ' + str(job.get('title', '')) + NL +
                'YouTube Studio: ' + yt.studio_url(job['video_id']) + NL +
                'Причина восстановления: ' + reason, buttons)
    except Exception as send_error:
        log('Не удалось отправить уведомление о восстановленном видео:', repr(send_error))
    return True

def _worker_finished(state):
    worker = state.get('worker')
    if not worker:
        return
    try:
        status, conclusion = common.worker_status(worker['run_id'])
    except Exception as e:
        log('Проверка worker:', repr(e))
        control = state.get('control', {})
        # Во время отмены даже 404 не подтверждает завершение. Без run_id Рестарт
        # мог бы запустить тот же этап второй раз, включая загрузку на YouTube.
        if control.get('stop_pending') or control.get('stopped'):
            return
        if isinstance(e, common.WorkerNotFound):
            job = state.get('current')
            if job:
                job['status'] = 'failed'
                job['error'] = 'GitHub Actions run не найден: ' + str(worker.get('run_id'))
            if job and _recover_upload_from_youtube(state, job, worker, 'GitHub Actions run не найден'):
                return
            state['worker'] = None
            save_state(state)
            common.persist('worker: missing run')
            tg.send('Не найден сохранённый запуск worker. Задание сохранено как ошибка; после проверки Actions нажмите «Рестарт».')
        return
    if status != 'completed':
        return
    job = state.get('current')
    mode = worker.get('mode')
    if not job or job.get('id') != worker.get('job_id'):
        state['worker'] = None
        save_state(state)
        common.persist('worker: orphan cleared')
        return
    control = state.setdefault('control', {})
    if control.get('stop_pending') or control.get('stopped'):
        # A stopped coordinator must never requeue a cancelled/failed worker, even if
        # stop_pending was lost during an interrupted poll cycle or older state migration.
        try:
            control_result, control_folder = common.download_worker_artifact(worker['run_id'])
            common.merge_worker_usage(control_folder, job.get('_usage_baseline'), worker.get('run_id'))
            control_receipt = control_folder / 'upload_receipt.json'
            if control_receipt.exists():
                receipt = json.loads(control_receipt.read_text(encoding='utf-8'))
                if receipt.get('video_id'):
                    job.update({k: receipt[k] for k in ('video_id', 'title', 'seconds') if receipt.get(k) is not None})
            if not job.get('video_id') and worker.get('mode') == 'render':
                try:
                    recovered = yt.find_upload_by_job(job.get('id'))
                    if recovered:
                        job.update(recovered)
                except Exception as recovery_error:
                    log('Не удалось выполнить поиск YouTube при Stop:', repr(recovery_error))
            control_meta = control_result.get('meta') if isinstance(control_result, dict) else None
            if isinstance(control_meta, dict) and control_meta.get('video_id'):
                job.update({k: control_meta[k] for k in ('video_id', 'title', 'seconds') if k in control_meta})
            shutil.rmtree(control_folder, ignore_errors=True)
        except Exception as control_error:
            log('Не удалось забрать artifact остановленного worker:', repr(control_error))
        if job and not job.get('video_id'):
            _recover_upload_from_youtube(state, job, worker, 'Stop при недоступном artifact')
        _archive_active_work(state, 'stopped_by_user')
        state['worker'] = None
        control.pop('stop_pending', None)
        control.pop('restart_pending', None)
        control.pop('resume_pending', None)
        control['queue_active'] = False
        control['queue_finished_notified'] = False
        # Stop is a reset, not a persistent pause. Once the worker is confirmed
        # finished and all active work is archived, a fresh topic may start at once.
        control['stopped'] = False
        save_state(state)
        common.persist('control: stop completion confirmed')
        tg.send('Worker завершён, остановка подтверждена. Текущая задача и очередь очищены; приватные видео сохранены. Для нового задания выберите «▶ Шортс сейчас» или «▶ Длинное видео сейчас».')
        return
    if control.pop('restart_pending', False):
        # Compatibility with an older bot version that cancelled a worker on Restart.
        # Treat its completion as a resumable stage, never as a Stop/archive operation.
        control['stopped'] = False
        control['resume_pending'] = True
        save_state(state)
        common.persist('control: legacy restart converted to resume')
    if conclusion != 'success':
        failure_stage = 'unknown'
        failure_reason = 'Worker завершился: ' + str(conclusion)
        failure_traceback = ''
        try:
            failed_result, failed_folder = common.download_worker_artifact(worker['run_id'])
            common.merge_worker_usage(failed_folder, job.get('_usage_baseline'), worker.get('run_id'))
            if isinstance(failed_result, dict):
                failure_stage = str(failed_result.get('failed_stage') or failure_stage)
                failure_reason = str(failed_result.get('error') or failure_reason)
                failure_traceback = str(failed_result.get('traceback') or '')[-5000:]
            receipt_path = failed_folder / 'upload_receipt.json'
            receipt = None
            if mode == 'render' and receipt_path.exists():
                receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            elif mode == 'render':
                # Search is best-effort only. A missing result never authorizes a new upload.
                receipt = yt.find_upload_by_job(job.get('id'))
            if mode == 'render' and receipt:
                if receipt.get('video_id'):
                    job.update({k: receipt[k] for k in ('video_id', 'title', 'seconds') if receipt.get(k) is not None})
                    job['status'] = 'await_ready'
                    job['artifact_run_id'] = int(worker['run_id'])
                    state['worker'] = None
                    job['error'] = 'Worker завершился после загрузки видео; ID восстановлен из upload receipt.'
                    save_state(state)
                    common.persist('video: recovered upload receipt from failed worker')
                    preview = failed_folder / 'preview.mp4'
                    buttons = [[{'text': '🌐 Опубликовать', 'callback_data': 'publish:' + job['id']}],
                               [{'text': '🔒 Оставить приватным', 'callback_data': 'keep_private:' + job['id']}]]
                    caption = ('Видео загружено на YouTube приватным. Worker завершился с ошибкой после загрузки.' + NL +
                               'Название: ' + str(job.get('title', '')) + NL +
                               'Длительность: ' + str(job.get('seconds', '?')) + ' сек.' + NL +
                               'YouTube Studio: ' + yt.studio_url(job['video_id']))
                    if preview.exists():
                        tg.send_video(preview, caption, buttons)
                    else:
                        tg.send(caption, buttons)
                    shutil.rmtree(failed_folder, ignore_errors=True)
                    return
            shutil.rmtree(failed_folder, ignore_errors=True)
        except Exception as usage_error:
            log('Не удалось забрать usage из failed worker:', repr(usage_error))
        if _recover_upload_from_youtube(state, job, worker, 'worker завершился с ошибкой или artifact недоступен'):
            return
        can_resume = state.get('control', {}).get('stopped') or state.get('control', {}).get('resume_pending')
        job['status'] = ({'draft': 'queued_draft', 'voice': 'queued_voice', 'render': 'queued_render'}[mode] if can_resume else 'failed')
        state.setdefault('control', {}).pop('resume_pending', None)
        job['last_worker_conclusion'] = conclusion
        job['failed_stage'] = failure_stage
        job['error'] = failure_reason
        if failure_traceback:
            job['failure_traceback'] = failure_traceback
        state['worker'] = None
        save_state(state)
        common.persist('worker: failed')
        if not state.get('control', {}).get('stopped'):
            detail = ('\nСтадия: ' + failure_stage + '\nПричина: ' + failure_reason[:900])
            if failure_traceback:
                detail += '\nФрагмент журнала: ' + failure_traceback[-700:]
            tg.send('Сборка завершилась с ошибкой (' + str(conclusion) + '). Задание сохранено.' +
                    detail + '\nПосле исправления нажмите «Рестарт».')
        return
    state.setdefault('control', {}).pop('resume_pending', None)
    try:
        result, folder = common.download_worker_artifact(worker['run_id'])
        common.merge_worker_usage(folder, job.get('_usage_baseline'), worker.get('run_id'))
        if not result.get('ok'):
            raise RuntimeError(result.get('traceback') or result.get('error') or 'Worker вернул ошибку')
        if mode == 'draft':
            common.increment_usage('drafts_generated')
            job.update(result['job'])
            job['status'] = 'await_script_approval'
            job['script_revision'] = int(job.get('script_revision', 0)) + 1
            job.pop('error', None)
            state['worker'] = None
            save_state(state)
            common.persist('script: generated')
            _send_script(job)
            shutil.rmtree(folder, ignore_errors=True)
        elif mode == 'voice':
            common.increment_usage('voice_tracks_generated')
            if not (folder / 'audio_manifest.json').exists():
                raise RuntimeError('Voice worker завершился без audio_manifest.json')
            job['voice_artifact_run_id'] = int(worker['run_id'])
            job['voice_seconds'] = (result.get('audio') or {}).get('audio_seconds')
            job['status'] = 'queued_render'
            state['worker'] = None
            save_state(state)
            common.persist('voice: generated')
            shutil.rmtree(folder, ignore_errors=True)
            _start_worker(state, job, 'render')
        else:
            meta = result['meta']
            common.increment_usage('videos_rendered')
            job.update(meta)
            job['status'] = 'await_ready'
            job['artifact_run_id'] = int(worker['run_id'])
            job['checked_at'] = time.time()
            state['worker'] = None
            save_state(state)
            common.persist('video: generated')
            preview = folder / 'preview.mp4'
            if not preview.exists():
                raise RuntimeError('В artifact отсутствует preview.mp4')
            warning = (NL + 'ВНИМАНИЕ: ' + meta['warning']) if meta.get('warning') else ''
            caption = ('Видео собрано и загружено на YouTube в приватном режиме.' + NL +
                       'Название: ' + str(meta.get('title', '')) + NL +
                       'Длительность: ' + str(meta.get('seconds', '?')) + ' сек.' + warning + NL +
                       'Проверка/настройка публикации: ' + yt.studio_url(meta['video_id']))
            buttons = [[{'text': '🌐 Опубликовать', 'callback_data': 'publish:' + job['id']}],
                       [{'text': '🔒 Оставить приватным', 'callback_data': 'keep_private:' + job['id']}]]
            tg.send_video(preview, caption, buttons)
            # Telegram уже получил превью; временный artifact больше не нужен.
            if common.delete_worker_artifact(worker['run_id']):
                job.pop('artifact_run_id', None)
            notes = meta.get('fact_notes') or []
            if meta.get('source_url') or notes:
                msg = 'Проверьте факты перед публикацией.'
                if meta.get('source_url'):
                    msg += NL + 'Источник: ' + meta['source_url']
                if notes:
                    msg += NL + NL + NL.join('- ' + str(x) for x in notes[:20])
                try:
                    tg.send(msg)
                except Exception as e:
                    log('Не удалось отправить заметки о фактах:', repr(e))
            if job.get('kind') == 'long':
                try:
                    tg.send('Обложку длинного ролика при необходимости установите вручную в YouTube Studio.')
                except Exception as e:
                    log('Не удалось отправить примечание об обложке:', repr(e))
            # Удаляем скачанный артефакт и служебные файлы после успешной передачи превью в Telegram.
            shutil.rmtree(folder, ignore_errors=True)
            if job.get('voice_artifact_run_id'):
                common.delete_worker_artifact(job['voice_artifact_run_id'])
            for temporary_key in ('voice_artifact_run_id', 'voice_seconds', 'worker_mode', '_usage_baseline', 'updated', 'edit_started',
                                  'edit_parts', 'error', 'last_worker_conclusion'):
                job.pop(temporary_key, None)
            save_state(state)
            common.persist('video: delivery complete')
    except Exception:
        details = traceback.format_exc()[-8000:]
        if _recover_upload_from_youtube(state, job, worker, 'не удалось получить или обработать artifact worker'):
            return
        state['worker'] = None
        # После успешной загрузки видео не запускаем повторный рендер: он создал бы дубликат на YouTube.
        if job.get('status') not in ('await_script_approval', 'await_ready', 'dispatch_uncertain'):
            job['status'] = 'failed'
        job['error'] = details
        save_state(state)
        common.persist('worker: artifact processing failed')
        tg.send('Не удалось передать результат в Telegram. Состояние сохранено; повторный рендер не запускаю.' + NL + details[-1000:] + NL + 'Для повторной отправки используйте /script или /preview.')


def _begin_edit(job):
    job['status'] = 'await_script_edit'
    job['edit_started'] = time.time()
    job['edit_parts'] = []
    tg.send('Отправьте исправленный полный сценарий текстом. Если он длинный, отправьте несколько сообщений подряд. После последней части нажмите «Завершить редакцию». Общий предел — 30 000 символов. Старый сценарий сохранён до успешной обработки.')


def _accept_edit(text, cfg, state, job):
    if not text or len(text) > 30000:
        tg.send('Редакция должна содержать от 1 до 30 000 символов. Сократите текст и отправьте его заново.')
        return
    previous = json.loads(json.dumps(job.get('draft') or {}, ensure_ascii=False))
    try:
        if job.get('kind') == 'long':
            long_form.apply_edited_draft(job, cfg, text)
        else:
            pipeline.apply_edited_draft(job, cfg, text)
        job['script_revision'] = int(job.get('script_revision', 1)) + 1
        job.pop('edit_parts', None)
        job['status'] = 'await_script_approval'
        job['updated'] = time.time()
        save_state(state)
        common.persist('script: edited')
        _send_script(job)
    except Exception:
        job['draft'] = previous
        job['edit_parts'] = []
        job['status'] = 'await_script_edit'
        save_state(state)
        common.persist('script: edit rejected')
        tg.send('Не удалось преобразовать редакцию. Исходный сценарий сохранён. Попробуйте отправить текст яснее.' + NL + traceback.format_exc()[-1000:])


def on_callback(cb, cfg, state):
    if not _authorized({'callback_query': cb}):
        return
    callback_id = str(cb.get('id') or '')
    if not callback_id:
        return
    processed = state.setdefault('processed_callbacks', [])
    if callback_id in processed:
        log('Повторный Telegram callback пропущен:', callback_id)
        tg.answer_callback(callback_id)
        return
    # An acknowledgement confirms receipt only. Keep the durable guard before actions.
    try:
        tg.answer_callback(callback_id)
    except Exception as exc:
        log('Ошибка подтверждения Telegram:', type(exc).__name__)
    # Durable at-most-once guard: record the callback before any state transition or
    # external side effect. If processing is interrupted, the user can press the button again.
    processed.append(callback_id)
    state['processed_callbacks'] = processed[-500:]
    save_state(state)
    common.persist('telegram: callback accepted')
    parts = (cb.get('data') or '').split(':')
    if len(parts) < 2:
        return
    act, ref = parts[0], parts[1]
    proposal = state.get('proposal')
    if act in ('toggle', 'queue', 'skip', 'defer', 'reject'):
        if act in ('queue', 'defer', 'reject') and state.get('control', {}).get('stopped'):
            tg.send('Система остановлена. Нельзя менять темы до нажатия «Рестарт».')
            return
        if not proposal or proposal.get('id') != ref:
            tg.send('Эта кнопка выбора тем устарела.')
            return
        selected = sorted(set(proposal.get('selected', [])))
        resolved = set(proposal.get('resolved', []))
        if act == 'toggle':
            try:
                idx = int(parts[2])
                if idx < 0 or idx >= len(proposal['topics']) or idx in resolved:
                    raise ValueError()
            except (IndexError, ValueError):
                tg.send('Не удалось определить тему или она уже обработана.')
                return
            if idx in selected:
                selected.remove(idx)
            else:
                selected.append(idx)
            proposal['selected'] = selected
            try:
                tg.call('editMessageReplyMarkup', chat_id=cb['message']['chat']['id'],
                        message_id=cb['message']['message_id'],
                        reply_markup=json.dumps({'inline_keyboard': send_topics._proposal_buttons(proposal)}))
            except Exception as e:
                log('Не удалось обновить клавиатуру тем:', repr(e))
            save_state(state)
            common.persist('topics: selection changed')
            return
        if act == 'skip':
            _clear_inline_buttons(cb)
            state['proposal'] = None
            save_state(state)
            common.persist('topics: skipped')
            tg.send('Список тем закрыт. Неотмеченные темы не считаются использованными и могут быть предложены снова.')
            return
        if not selected:
            tg.send('Сначала отметьте одну или несколько тем.')
            return
        if act in ('defer', 'reject'):
            status = 'deferred' if act == 'defer' else 'rejected'
            for idx in selected:
                topic = proposal['topics'][idx]
                send_topics.set_topic_status(state, topic, status)
                resolved.add(idx)
            proposal['resolved'] = sorted(resolved)
            proposal['selected'] = []
            remaining = [i for i in range(len(proposal['topics'])) if i not in resolved]
            if not remaining:
                state['proposal'] = None
                _clear_inline_buttons(cb)
            else:
                try:
                    tg.call('editMessageReplyMarkup', chat_id=cb['message']['chat']['id'],
                            message_id=cb['message']['message_id'],
                            reply_markup=json.dumps({'inline_keyboard': send_topics._proposal_buttons(proposal)}))
                except Exception as e:
                    log('Не удалось обновить список тем:', repr(e))
            save_state(state)
            common.persist('topics: ' + status)
            tg.send('Отмечено тем: %d. Статус: %s.' % (len(selected), 'Отложено' if status == 'deferred' else 'Отклонено'))
            return
        if state.get('current') or state.get('queue'):
            tg.send('Очередь уже занята. Новые задания не добавлены.')
            return
        _clear_inline_buttons(cb)
        kind = proposal['kind']
        for idx in selected:
            topic = proposal['topics'][idx]
            state['queue'].append({'id': uuid.uuid4().hex[:12], 'kind': kind, 'topic': topic,
                                   'status': 'queued_draft', 'created': time.time(), 'script_revision': 0,
                                   'generation_started': False})
        count = len(selected)
        state['proposal'] = None
        control = state.setdefault('control', {})
        control['queue_active'] = True
        control['queue_finished_notified'] = False
        save_state(state)
        common.persist('queue: created')
        tg.send('В очередь добавлено роликов: %d. Каждая тема получит статус «Использовано» при фактическом старте своего задания. Генерация строго последовательная.' % count)
        _start_next(state)
        return

    job = state.get('current')
    if not job or job.get('id') != ref:
        tg.send('Эта кнопка устарела: активная задача уже изменилась.')
        return
    if act == 'finish_edit' and job.get('status') == 'await_script_edit':
        _clear_inline_buttons(cb)
        text = NL.join(job.get('edit_parts') or []).strip()
        if not text:
            tg.send('Сначала отправьте текст редакции.')
            return
        _accept_edit(text, cfg, state, job)
    elif act == 'approve_script' and job.get('status') == 'await_script_approval':
        if state.get('control', {}).get('stopped'):
            tg.send('Система остановлена. Нажмите «Рестарт», затем повторно согласуйте сценарий.')
            return
        _clear_inline_buttons(cb)
        try:
            _start_worker(state, job, 'voice')
        except Exception:
            if not state.get('control', {}).get('dispatch_uncertain'):
                job['status'] = 'failed'
            job['error'] = traceback.format_exc()[-5000:]
            save_state(state)
            common.persist('worker: voice dispatch failed')
            tg.send('Не удалось запустить сборку:' + NL + job['error'][-1200:])
    elif act == 'edit_script' and job.get('status') == 'await_script_approval':
        _clear_inline_buttons(cb)
        _begin_edit(job)
        save_state(state)
        common.persist('script: edit requested')
    elif act in ('publish', 'keep_private') and job.get('status') == 'await_ready':
        if act == 'publish':
            try:
                privacy = yt.publish(job['video_id'])
                if privacy != 'public':
                    raise RuntimeError('YouTube API не подтвердил privacyStatus=public (получено: %s)' % privacy)
                job['publication_decision'] = 'published'
                job['published_at'] = time.time()
                decision = 'Видео опубликовано: YouTube подтвердил статус public.'
            except Exception as e:
                tg.send('Не удалось подтвердить публикацию. Видео не считается опубликованным; оно остаётся в текущем задании. Ошибка: ' + str(e)[:900])
                return
        _clear_inline_buttons(cb)
        if act == 'keep_private':
            try:
                privacy = yt.ensure_private(job['video_id'])
                if privacy != 'private':
                    raise RuntimeError('YouTube не подтвердил privacyStatus=private (получено: %s)' % privacy)
            except Exception as e:
                tg.send('Не удалось подтвердить приватность видео. Задание не завершено; проверьте YouTube Studio. Ошибка: ' + str(e)[:900])
                return
            job['publication_decision'] = 'kept_private'
            job['private_decision_at'] = time.time()
            decision = 'Видео оставлено приватным. Публикация и удаление не выполнялись.'
        if job.get('artifact_run_id'):
            common.delete_worker_artifact(job['artifact_run_id'])
        job['status'] = 'completed'
        job['completed_at'] = time.time()
        for temporary_key in ('worker_mode', 'updated', 'edit_started', 'edit_parts',
                              'artifact_run_id', 'voice_artifact_run_id', 'voice_seconds', '_usage_baseline', 'error', 'last_worker_conclusion'):
            job.pop(temporary_key, None)
        state.setdefault('completed', []).append(job.copy())
        state.setdefault('history', []).append(job['topic']['title'])
        state['current'] = None
        save_state(state)
        common.persist('job: ' + job['publication_decision'])
        tg.send(decision + NL + 'Перехожу к следующему заданию, если оно есть.')
        _start_next(state)

    else:
        tg.send('Действие недоступно при статусе: ' + str(job.get('status')))


def _health_check(cfg):
    checks = []
    try:
        tg.call('getMe')
        checks.append(('Telegram', True, 'Bot API доступен'))
    except Exception as e:
        checks.append(('Telegram', False, str(e)[:180]))
    try:
        common.gh('workflow', 'view', 'worker.yml')
        checks.append(('GitHub worker', True, 'workflow доступен'))
    except Exception as e:
        checks.append(('GitHub worker', False, str(e)[:180]))
    try:
        providers = llm.active_providers(cfg)
        if not providers:
            raise RuntimeError('не настроен ни один LLM API key')
        errors = []
        for p in providers:
            try:
                response = requests.get(p['base'] + '/models', headers=llm._headers(p), timeout=20)
                response.raise_for_status()
                checks.append(('LLM ' + p['name'], True, 'API доступен'))
                break
            except Exception as provider_error:
                errors.append(p['name'] + ': ' + str(provider_error)[:100])
        else:
            raise RuntimeError('; '.join(errors))
    except Exception as e:
        checks.append(('LLM', False, str(e)[:180]))
    try:
        yt.client().channels().list(part='id', mine=True).execute()
        checks.append(('YouTube OAuth/API', True, 'канал доступен'))
    except Exception as e:
        checks.append(('YouTube OAuth/API', False, str(e)[:180]))
    try:
        key = env('PIXABAY_API_KEY')
        response = requests.get('https://pixabay.com/api/videos/', params={'key': key, 'q': 'test', 'per_page': 3}, timeout=20)
        if response.status_code >= 400:
            checks.append(('Pixabay', False, 'HTTP %d' % response.status_code))
        elif 'error' in response.json():
            checks.append(('Pixabay', False, 'Ошибка API'))
        else:
            checks.append(('Pixabay', True, 'API доступен'))
    except Exception as e:
        # При сетевой ошибке URL содержит ключ, поэтому не отправляем его в Telegram.
        checks.append(('Pixabay', False, type(e).__name__))
    return checks

def _archive_active_work(state, reason):
    archived = state.setdefault('legacy_jobs', [])
    current = state.get('current')
    if current:
        item = current.copy()
        item['archived_from_status'] = current.get('status')
        if state.get('worker'):
            item['worker_run'] = state['worker'].copy()
        item['status'] = reason
        item['archived_at'] = time.time()
        # Не удаляем и не меняем приватное видео на YouTube.
        if item.get('video_id'):
            item['private_video_preserved'] = True
        archived.append(item)
    # Artifact активного worker не удаляем до проверки результата: worker мог уже
    # загрузить приватное видео на YouTube, а coordinator ещё не успел прочитать result.json.
    for queued in state.get('queue', []):
        item = queued.copy()
        item['status'] = reason
        item['archived_at'] = time.time()
        archived.append(item)
    state['current'] = None
    state['queue'] = []
    state['proposal'] = None
    state['worker'] = None
    state['edit_buffer'] = None


def _stop(state):
    state.pop('topic_request', None)
    control = state.setdefault('control', {})
    if control.get('dispatch_uncertain') and not state.get('worker'):
        control['stopped'] = True
        save_state(state)
        common.persist('control: stopped while dispatch uncertain')
        tg.send('Остановка зафиксирована, но задание с неопределённым запуском сохранено. Сначала проверьте GitHub Actions. Используйте /adopt_worker RUN_ID или /confirm_no_worker; иначе безопасно очистить состояние нельзя.')
        return
    control['stopped'] = True
    control['stopped_at'] = time.time()
    control['queue_active'] = False
    control['queue_finished_notified'] = False
    worker = state.get('worker')
    if worker:
        # API cancellation is asynchronous. Keep worker/current until Actions confirms completion.
        control['stop_pending'] = True
        cancelled = common.cancel_worker(worker.get('run_id'))
        save_state(state)
        common.persist('control: stop requested')
        tg.send('Запрошена остановка worker. GitHub Actions ещё должен подтвердить завершение; до этого текущая задача и run_id сохраняются, новый worker не запускается. Уже загруженные видео не удаляются. После подтверждения остановки можно нажать «Рестарт». ' +
                 ('Запрос отмены принят API.' if cancelled else 'Не удалось подтвердить запрос отмены; coordinator продолжит отслеживать worker.'))
        return
    _archive_active_work(state, 'stopped_by_user')
    control.pop('stop_pending', None)
    control['stopped'] = False
    control['queue_active'] = False
    control['queue_finished_notified'] = False
    save_state(state)
    common.persist('control: stopped and reset')
    tg.send('Остановка выполнена. Текущая задача и очередь сброшены; загруженные видео сохранены приватными. Для нового задания выберите «▶ Шортс сейчас» или «▶ Длинное видео сейчас».')



def _restore_latest_restart_archive(state):
    """Recover a job archived by the old destructive Restart implementation."""
    archived = state.setdefault('legacy_jobs', [])
    candidates = [(i, item) for i, item in enumerate(archived)
                  if item.get('status') == 'archived_on_restart' and not item.get('worker_run')]
    if not candidates:
        return False
    index, job = max(candidates, key=lambda pair: float(pair[1].get('archived_at', 0)))
    job = archived.pop(index)
    previous = job.get('archived_from_status')
    if previous in ('queued_draft', 'queued_voice', 'queued_render',
                    'await_script_approval', 'await_script_edit', 'await_ready'):
        job['status'] = previous
    elif job.get('video_id'):
        job['status'] = 'await_ready'
    elif job.get('last_worker_conclusion') and job.get('worker_mode') in ('draft', 'voice', 'render'):
        job['status'] = {'draft': 'queued_draft', 'voice': 'queued_voice',
                         'render': 'queued_render'}[job['worker_mode']]
    elif job.get('voice_artifact_run_id'):
        job['status'] = 'queued_render'
    elif job.get('draft'):
        job['status'] = 'await_script_approval'
    else:
        job['status'] = 'queued_draft'
    job.pop('archived_from_status', None)
    job.pop('worker_run', None)
    state['current'] = job
    return True


def _restart(state, cfg):
    if state.get('topic_request'):
        state.pop('topic_request')
        save_state(state)
        common.persist('topics: cancelled on restart')
        tg.send('Прежний подбор отменён. Запросите темы снова.')
        return
    control = state.setdefault('control', {})
    worker = state.get('worker')
    if control.get('dispatch_uncertain') and not worker:
        tg.send('Рестарт заблокирован: предыдущий запуск worker не подтверждён. Проверьте GitHub Actions → worker. Если запуск существует, отправьте /adopt_worker RUN_ID. Если запуска точно нет — /confirm_no_worker. Это предотвращает параллельную или повторную генерацию.')
        return
    if worker:
        if control.get('stop_pending'):
            tg.send('Остановка worker ещё выполняется. Дождитесь подтверждения GitHub Actions; задание и run_id пока сохранены.')
        else:
            tg.send('Worker ещё выполняется. Рестарт не отменяет и не сбрасывает его. Дождитесь завершения текущего этапа; если он завершится с ошибкой, нажмите «Рестарт» повторно.')
        return

    restored = False
    if not state.get('current') and not state.get('queue') and not state.get('proposal'):
        restored = _restore_latest_restart_archive(state)
    control['stopped'] = False
    control.pop('resume_pending', None)
    control.pop('stop_pending', None)
    control.pop('restart_pending', None)
    control.pop('dispatch_uncertain', None)
    control['restarted_at'] = time.time()

    job = state.get('current')
    if job:
        status = job.get('status')
        if status == 'failed':
            mode = job.get('worker_mode')
            if mode not in ('draft', 'voice', 'render'):
                control['stopped'] = True
                save_state(state)
                common.persist('control: restart blocked; failed stage unknown')
                tg.send('Не удалось безопасно определить этап для повтора. Задание сохранено без изменений; проверьте /status и журнал GitHub Actions.')
                return
            job['status'] = {'draft': 'queued_draft', 'voice': 'queued_voice',
                             'render': 'queued_render'}[mode]
            job.pop('error', None)
            job.pop('last_worker_conclusion', None)
        elif status in ('worker_draft', 'worker_voice', 'worker_render'):
            control['dispatch_uncertain'] = True
            control['stopped'] = True
            save_state(state)
            common.persist('control: restart blocked; worker run id missing')
            tg.send('Задание сохранено, но его worker не привязан к run_id. Повтор заблокирован во избежание дубликата; проверьте GitHub Actions → worker.')
            return
        save_state(state)
        common.persist('control: resume saved job')
        if job.get('status') in ('queued_draft', 'queued_voice', 'queued_render'):
            _resume_current(state)
            tg.send('Рестарт выполнен. Продолжаю сохранённое задание; очередь и данные задания сохранены.')
        elif job.get('status') == 'await_script_approval':
            _send_script(job)
            tg.send('Задание восстановлено. Сценарий ожидает вашего согласования; новая генерация не запускалась.')
        elif job.get('status') == 'await_ready':
            tg.send('Задание восстановлено. Готовое видео остаётся приватным и ожидает решения о публикации.')
        else:
            tg.send('Задание восстановлено без сброса. Текущий этап: %s. Продолжайте с соответствующего действия в Telegram.' % status)
        return

    if state.get('queue'):
        save_state(state)
        common.persist('control: resume saved queue')
        _start_next(state)
        tg.send('Рестарт выполнен: продолжаю сохранённую очередь. Темы не удалены.')
    elif state.get('proposal'):
        save_state(state)
        common.persist('control: resume saved topic proposal')
        tg.send('Рестарт выполнен: сохранённый список тем восстановлен. Выберите тему в предыдущем сообщении.')
    elif restored:
        save_state(state)
        common.persist('control: restored job archived by old restart')
        _restart(state, cfg)
    else:
        control['queue_active'] = False
        control['queue_finished_notified'] = False
        save_state(state)
        common.persist('control: restart idle coordinator')
        tg.send('Система снова активна. Сохранённого незавершённого задания нет; выберите «▶ Шортс сейчас» или «▶ Длинное видео сейчас».')



def _usage_report():
    import datetime
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    try:
        data = json.loads((common.ROOT / 'usage.json').read_text(encoding='utf-8'))
    except (ValueError, OSError):
        data = {}
    if data.get('date') != today:
        data = {'date': today, 'n': {}, 'token_usage_by_stage': {}, 'video_usage': {}}
    lines = ['Суточная статистика (UTC): ' + today]
    stages = data.get('token_usage_by_stage') or {}
    if stages:
        lines.append('LLM-токены по этапам:')
        for stage, providers in stages.items():
            total = sum(int(v.get('total_tokens', 0)) for v in providers.values() if isinstance(v, dict))
            lines.append('- %s: %s токенов' % (stage, format(total, ',')))
            for model, values in providers.items():
                if isinstance(values, dict):
                    lines.append('  %s: %s токенов / %s запросов' %
                                 (model, format(int(values.get('total_tokens', 0)), ','),
                                  int(values.get('requests', 0))))
    else:
        lines.append('LLM-токены по этапам: пока нет данных')
    if 'video_generation' not in stages:
        lines.append('- video_generation: 0 токенов (в текущем рендере LLM не вызывается)')
    video = data.get('video_usage') or {}
    if video:
        lines.append('Видеоресурсы:')
        for key in sorted(video):
            lines.append('- %s: %s' % (key, format(int(video[key]), ',')))
        rendered = int(video.get('videos_rendered', 0))
        if rendered:
            lines.append('Среднее на готовое видео: %s поисковых запросов, %s Pixabay API-запросов, %s скачанных клипов, %s FFmpeg-команд.' % tuple(
                format(int(video.get(key, 0)) / rendered, '.1f') for key in
                ('video_search_queries', 'pixabay_api_requests', 'video_assets_downloaded', 'ffmpeg_commands')))
    else:
        lines.append('Видеоресурсы: пока нет данных')
    lines.append('Важно: рендер FFmpeg сам по себе не расходует LLM-токены. Число роликов по бесплатной квоте нельзя точно вывести из токенов: Cloudflare учитывает Neurons, а видеопоиск — API-запросы. Статистика покажет фактический расход и среднее на ролик.')
    return '\n'.join(lines)


def _topic_busy(state):
    return any(state.get(key) for key in ('current', 'queue', 'proposal', 'worker'))


def _request_topics(kind, state, scheduled=False):
    if state.get('control', {}).get('stopped') or _topic_busy(state) or state.get('topic_request'):
        if not scheduled:
            if state.get('proposal'):
                send_topics.send_proposal(state['proposal'])
            else:
                tg.send('Подбор уже идёт или очередь занята. Проверьте /status.')
        return
    if not scheduled:
        tg.send('Команда получена. Подбираю темы.')
    state['topic_request'] = {'id': uuid.uuid4().hex[:12], 'kind': kind,
                              'blocked': send_topics.blocked_topics(state)}
    if scheduled:
        state['sched_done'] = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    save_state(state)
    common.persist('topics: request accepted')


def _tick_topics(cfg, state, task):
    request = state.get('topic_request')
    if task is not None:
        current = request and task.request['id'] == request['id']
        if current and task.process.poll() is None:
            return task
        try:
            if task.process.poll() is None:
                task.process.kill()
                task.process.wait()
            common.merge_worker_usage(task.path, task.baseline, 'topics-' + task.request['id'])
            if current:
                try:
                    result = task.result()
                    topics = result['topics']
                    valid = result['id'] == request['id'] and send_topics._topics_ok(topics)
                except (OSError, ValueError, KeyError, TypeError):
                    valid = False
                state.pop('topic_request')
                if (valid and not _topic_busy(state) and not state.get('control', {}).get('stopped')
                        and request['blocked'] == send_topics.blocked_topics(state)):
                    send_topics.apply_proposal(request['kind'], state, topics, request['id'])
                save_state(state)
                common.persist('topics: result processed')
                try:
                    if (state.get('proposal') or {}).get('id') == request['id']:
                        send_topics.send_proposal(state['proposal'])
                    else:
                        tg.send('Подбор завершился без списка. Попробуйте запросить темы ещё раз.')
                except Exception as exc:
                    log('Telegram topic delivery:', type(exc).__name__)
                return None
        finally:
            task.close()
    if request and not _topic_busy(state) and not state.get('control', {}).get('stopped'):
        # Confirm the request is durable before launching external work.
        common.persist('topics: ready for computation')
        return TopicTask(request, cfg, common.usage_snapshot())
    return None


def on_message(msg, cfg, state):
    if str(msg.get('chat', {}).get('id')) != str(env('TELEGRAM_CHAT_ID')):
        return
    text = (msg.get('text') or '').strip()
    job = state.get('current')
    if text.startswith('/start') or text.startswith('/menu'):
        tg.send_menu('Панель управления включена. Выберите формат ролика или используйте «Стоп»/«Рестарт».')
    elif text in (BTN_SHORT, BTN_LONG) or text.startswith(('/short', '/long')):
        if state.get('control', {}).get('stopped'):
            tg.send('Система остановлена. Сначала нажмите «Рестарт».')
            return
        kind = 'short' if text == BTN_SHORT or text.startswith('/short') else 'long'
        _request_topics(kind, state)
    elif text == BTN_STOP or text.startswith('/stop'):
        _stop(state)
    elif text == BTN_RESTART or text.startswith('/restart'):
        _restart(state, cfg)
    elif text.startswith('/script') and job and job.get('status') == 'await_script_approval':
        try:
            _send_script(job)
        except Exception as e:
            tg.send('Не удалось повторно отправить сценарий: ' + str(e)[:500])
    elif text.startswith('/preview') and job and job.get('status') == 'await_ready' and not job.get('artifact_run_id'):
        tg.send('Превью уже отправлено в Telegram. Временный artifact очищен после успешной передачи; откройте предыдущее сообщение с видео.')
    elif text.startswith('/preview') and job and job.get('status') == 'await_ready' and job.get('artifact_run_id'):
        try:
            result, folder = common.download_worker_artifact(job['artifact_run_id'])
            preview = folder / 'preview.mp4'
            if not preview.exists():
                raise RuntimeError('В сохранённом artifact нет preview.mp4')
            tg.send_video(preview, 'Повторная отправка превью: ' + str(job.get('title', 'ролик')) +
                          NL + yt.studio_url(job['video_id']),
                          [[{'text': '🌐 Опубликовать', 'callback_data': 'publish:' + job['id']}],
                           [{'text': '🔒 Оставить приватным', 'callback_data': 'keep_private:' + job['id']}]])
            shutil.rmtree(folder, ignore_errors=True)
            for temporary_key in ('voice_artifact_run_id', 'voice_seconds', 'worker_mode', 'updated', 'edit_started',
                                  'edit_parts', 'error', 'last_worker_conclusion'):
                job.pop(temporary_key, None)
            save_state(state)
            common.persist('video: preview resent')
        except Exception as e:
            tg.send('Не удалось повторно отправить превью: ' + str(e)[:1000])
    elif text.startswith('/adopt_worker'):
        parts = text.split()
        uncertain = state.get('control', {}).get('dispatch_uncertain')
        job = state.get('current')
        if not uncertain or not job or job.get('status') != 'dispatch_uncertain' or len(parts) != 2 or not parts[1].isdigit():
            tg.send('Команда: /adopt_worker RUN_ID. Используйте её только если проверили, что этот запуск относится к текущему заданию.')
        else:
            mode = job.get('worker_mode')
            if mode not in ('draft', 'voice', 'render'):
                tg.send('Не удалось определить этап задания. Автоматическое подключение запрещено; требуется ручная проверка.')
            else:
                run_id = int(parts[1])
                try:
                    status, conclusion = common.worker_status(run_id)
                    if status == 'completed':
                        tg.send('Этот worker уже завершён. Coordinator проверит его результат после снятия неопределённости.')
                    state['worker'] = {'run_id': run_id, 'job_id': job['id'], 'mode': mode, 'started': time.time()}
                    job['status'] = {'draft': 'worker_draft', 'voice': 'worker_voice', 'render': 'worker_render'}[mode]
                    if mode == 'draft':
                        job['generation_started'] = True
                        send_topics.set_topic_status(state, job['topic'], 'used')
                    state['control'].pop('dispatch_uncertain', None)
                    save_state(state)
                    common.persist('recovery: worker run adopted manually')
                    tg.send('Запуск worker привязан к заданию. Дальше coordinator будет отслеживать его статус. Run ID: ' + str(run_id))
                except Exception as e:
                    tg.send('Не удалось проверить указанный run_id: ' + str(e)[:700])
    elif text.startswith('/confirm_no_worker'):
        uncertain = state.get('control', {}).get('dispatch_uncertain')
        if not uncertain or not state.get('current') or state['current'].get('status') != 'dispatch_uncertain':
            tg.send('Нет задания с неопределённым запуском.')
        else:
            # This is an explicit user assertion after checking Actions; only then may the queue unblock.
            _archive_active_work(state, 'dispatch_confirmed_not_started')
            state.setdefault('control', {}).pop('dispatch_uncertain', None)
            state['control']['stopped'] = True
            state['control']['queue_active'] = False
            save_state(state)
            common.persist('recovery: user confirmed no worker run')
            tg.send('Подтверждение принято. Неопределённое задание архивировано без статуса «Использовано». Система остаётся остановленной; нажмите «Рестарт» для нового чистого цикла.')
    elif text.startswith('/usage'):
        tg.send(_usage_report())
    elif text.startswith('/status'):
        worker = state.get('worker')
        tg.send('Система: ' + ('ОСТАНОВЛЕНА' if state.get('control', {}).get('stopped') else 'работает') + NL +
                'Подбор тем: ' + ('идёт' if state.get('topic_request') else 'нет') + NL +
                'Текущий ролик: ' + (job.get('status') if job else 'нет') + NL +
                'Очередь: ' + str(len(state.get('queue', []))) + NL +
                'Worker: ' + (str(worker.get('run_id')) if worker else 'нет') + NL + 'Неопределённый запуск: ' + ('ДА' if state.get('control', {}).get('dispatch_uncertain') else 'нет') + NL +
                'Стадия последней ошибки: ' + (str(job.get('failed_stage')) if job and job.get('failed_stage') else 'нет') + NL +
                'Причина: ' + (str(job.get('error', ''))[:350] if job and job.get('error') else 'нет'))
    elif text.startswith('/skip'):
        if job and job.get('status') in ('failed', 'rejected') and not state.get('worker'):
            state['history'].append(job['topic']['title'])
            state['current'] = None
            save_state(state)
            common.persist('job: skipped by user')
            tg.send('Текущий ролик пропущен. Перехожу к следующему.')
            _start_next(state)
        else:
            tg.send('Пропустить можно только завершённое или ошибочное задание без активного worker.')
    elif job and job.get('status') == 'await_script_edit' and text == '/cancel_edit':
        job.pop('edit_parts', None)
        job['status'] = 'await_script_approval'
        save_state(state)
        common.persist('script: edit cancelled')
        _send_script(job)
    elif job and job.get('status') == 'await_script_edit' and text == '/done':
        _accept_edit(NL.join(job.get('edit_parts') or []).strip(), cfg, state, job)
    elif job and job.get('status') == 'await_script_edit' and text:
        parts = job.setdefault('edit_parts', [])
        if sum(len(x) for x in parts) + len(text) > 30000:
            tg.send('Превышен лимит 30 000 символов. Отправьте /cancel_edit и начните редакцию заново короче.')
        else:
            parts.append(text)
            save_state(state)
            common.persist('script: edit part received')
            tg.send('Часть редакции принята (%d частей, %d символов). Отправьте следующую часть или завершите редакцию:' %
                     (len(parts), sum(len(x) for x in parts)),
                     [[{'text': 'Завершить редакцию', 'callback_data': 'finish_edit:' + job['id']} ]])
    elif text.startswith('/reset'):
        tg.send('Автоматический сброс отключён, чтобы не потерять очередь и данные восстановления. Используйте /status, /stop или /skip.')


def handle(update, cfg, state):
    try:
        if 'callback_query' in update:
            on_callback(update['callback_query'], cfg, state)
        elif 'message' in update:
            on_message(update['message'], cfg, state)
    except Exception:
        log(traceback.format_exc())
        try:
            tg.send('Внутренняя ошибка обработки команды. Состояние сохранено; подробности находятся в Actions → poll logs.')
        except Exception:
            pass


def main():
    minutes = float(os.environ.get('POLL_MINUTES') or 290)
    loop = minutes > 0
    deadline = time.time() + minutes * 60
    cfg = load_config()
    state = load_state()
    if common.STATE_FILE.exists() and not common.STATE_ENC_FILE.exists():
        common.persist('state: migrated to encrypted storage')
    fingerprint = common.code_fingerprint()
    last_pull = time.time()
    failures = 0

    # Миграция старого одиночного current: не удаляем данные и не публикуем автоматически.
    old = state.get('current')
    if old and not state.get('worker') and old.get('status') in ('worker_draft', 'worker_voice', 'worker_render'):
        # The coordinator may have crashed after dispatch but before saving run_id.
        # Never requeue this stage automatically: that could create duplicate work/uploads.
        old['worker_mode'] = {'worker_draft': 'draft', 'worker_voice': 'voice', 'worker_render': 'render'}[old.get('status')]
        old['status'] = 'dispatch_uncertain'
        state.setdefault('control', {})['dispatch_uncertain'] = True
        save_state(state)
        common.persist('recovery: ambiguous worker dispatch')
        tg.send('Обнаружен этап worker без сохранённого run_id. Автоматический повтор заблокирован во избежание дубликата. Проверьте GitHub Actions → worker и используйте /adopt_worker RUN_ID, если запуск существует, либо /confirm_no_worker, если запуска нет.')
    if old and old.get('status') == 'cancelled':
        state.setdefault('legacy_jobs', []).append(old)
        state['current'] = None
        save_state(state)
        common.persist('migration: archived cancelled legacy job')
        if old.get('video_id'):
            tg.send('Обнаружен старый отменённый ролик %s. Он не удалён автоматически; при необходимости проверьте его в YouTube Studio.' % old['video_id'])
    elif old and old.get('status') == 'await_topic' and old.get('topics'):
        state['proposal'] = {'id': old.get('id') or uuid.uuid4().hex[:12], 'kind': old.get('kind', 'short'),
                             'topics': old['topics'], 'selected': [], 'created': old.get('created', time.time())}
        state['current'] = None
        save_state(state)
        common.persist('migration: topic proposal')
        proposal = state['proposal']
        proposal.setdefault('resolved', [])
        tg.send('Восстановлен прежний список тем. Выберите действие для отмеченных тем:',
                send_topics._proposal_buttons(proposal))
    elif old and old.get('status') == 'await_approval':
        old['status'] = 'await_ready'
        log('Миграция: старое await_approval переведено в await_ready; публикация не выполняется автоматически.')
        save_state(state)
        common.persist('migration: await_ready')
        if old.get('video_id'):
            tg.send('Найден ранее загруженный приватный ролик. Проверьте его в YouTube Studio: ' + yt.studio_url(old['video_id']),
                    [[{'text': '🌐 Опубликовать', 'callback_data': 'publish:' + old['id']}],
                     [{'text': '🔒 Оставить приватным', 'callback_data': 'keep_private:' + old['id']} ]])
    elif old and old.get('status') == 'await_insert' and old.get('draft'):
        old['status'] = 'await_script_approval'
        old['script_revision'] = max(1, int(old.get('script_revision', 0)))
        save_state(state)
        common.persist('migration: script approval')
        _send_script(old)
    elif old and old.get('status') == 'producing' and not state.get('worker'):
        old['status'] = 'queued_draft'
        save_state(state)
        common.persist('migration: interrupted job')

    tg.send_menu('Бот запущен. /status — состояние. «Стоп» сбрасывает текущий цикл; «Рестарт» возобновляет сохранённое задание после ошибки.')
    topic_task = None
    try:
        while True:
            cfg = load_config()
            if not state.get('topic_request') and not _topic_busy(state) and not state.get('control', {}).get('stopped'):
                kind = send_topics.scheduled_kind(cfg, state)
                if kind:
                    _request_topics(kind, state, scheduled=True)
            topic_task = _tick_topics(cfg, state, topic_task)
            try:
                updates = tg.get_updates(state.get('tg_offset', 0), (2 if topic_task else LONG_POLL_SECONDS) if loop else 0)
                failures = 0
            except Exception as e:
                failures += 1
                log('Telegram getUpdates:', repr(e)[:300])
                if not loop or failures >= 20:
                    raise
                time.sleep(min(5 * failures, 60))
                continue
            for update in updates:
                if update['update_id'] < state.get('tg_offset', 0):
                    continue
                state['tg_offset'] = update['update_id'] + 1
                handle(update, cfg, state)
                save_state(state)
                common.persist('state: telegram update')
            try:
                _worker_finished(state)
                if not state.get('control', {}).get('stopped'):
                    _resume_current(state)
                    _notify_queue_finished(state)
            except Exception:
                log('Worker coordinator error:', traceback.format_exc())
            if not loop or time.time() >= deadline:
                break
            if time.time() - last_pull > 3600:
                last_pull = time.time()
                common.pull_latest()
                if common.code_fingerprint() != fingerprint:
                    log('Код обновился: завершаю цикл, следующий запуск возьмёт новую версию.')
                    break
    finally:
        if topic_task is not None:
            topic_task.close()
    save_state(state)
    common.persist('state: poll exit')


if __name__ == '__main__':
    main()
