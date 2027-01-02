# Telegram coordinator. Только этот процесс владеет state.json; worker возвращает результаты через artifacts.
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import datetime
import json
import os
import re
import random
import shutil
import time
import traceback
from threading import Event
import uuid

import common
import observability
import codex_smart as smart
import llm
import long_form
import pipeline
import send_topics
from topic_task import TopicTask
from shot_beats import recent_assets
import tg
import progress_panel
import requests
import yt
import final_archive
import youtube_schedule
from buffer_report import format_buffer
from common import (BTN_LONG, BTN_SHORT, BTN_STOP, BTN_RESTART, NL, env,
                    load_config, load_state, log, save_state)

LONG_POLL_SECONDS = 25
import art_bridge

ACTIVE_WORKER_STATES = ('worker_draft', 'worker_voice', 'worker_render')


def _authorized(update):
    callback = update.get('callback_query')
    event = callback if callback is not None else update.get('message')
    if not isinstance(event, dict):
        return False
    msg = event.get('message') if callback is not None else event
    chat = (msg or {}).get('chat') or {}
    sender = event.get('from') or {}
    # In a private chat the sender ID is the chat ID. Groups need a separate owner.
    chat_id = str(env('TELEGRAM_CHAT_ID') or '').strip()
    owner = os.getenv('TELEGRAM_OWNER_ID', '').strip() or chat_id
    return (owner.isascii() and owner.isdecimal() and owner != '0'
            and str(chat.get('id')) == chat_id and not sender.get('is_bot')
            and str(sender.get('id')) == owner)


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
    lines.extend(['', 'SOURCE: ' + str(job.get('topic', {}).get('source_url', '')), 'EDITORIAL REVIEW'])
    lines.extend(d.get('review_notes') or ['Manual review required'])
    return NL.join(lines)


def _send_script(job):
    from pathlib import Path
    path = common.WORK / ('script-' + job['id'] + '.txt')
    path.parent.mkdir(exist_ok=True)
    manual = job.get('manual_script')
    path.write_text(manual or _script_text(job), encoding='utf-8')
    buttons = [[{'text': 'Согласовано', 'callback_data': 'approve_script:' + job['id'] + ':' + str(job.get('script_revision', 1))}],
               [{'text': 'Редакция', 'callback_data': 'edit_script:' + job['id'] + ':' + str(job.get('script_revision', 1))}]]
    if not manual and job.get('kind') == 'short':
        buttons.append([{'text': 'Согласовать · резервная графика без ImageGen',
                         'callback_data': 'approve_basic:' + job['id'] + ':' + str(job.get('script_revision', 1))}])
    try:
        if manual:
            tg.send_document(path, 'Последний черновик для ручной проверки')
            tg.send('Черновик не прошёл проверку: ' + job['manual_script_error'] +
                    NL + 'Нажмите «Редакция» и пришлите исправленный полный текст.', buttons[1:])
            return
        tg.send_document(path, ('Shorts' if job.get('kind') == 'short' else 'Длинное видео') +
                         ' · Сценарий для согласования (версия %d): %s' %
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

def _progress(state, text, **options):
    try:
        return progress_panel.update(state, text, tg, str(env('TELEGRAM_CHAT_ID')), log, **options)
    except Exception as exc:
        log('Ошибка уведомления о прогрессе', type(exc).__name__)
        return False


def _refresh_progress(state, cfg, *, requested=False):
    job = state.get('current') or {}
    active = bool(job or state.get('topic_request') or state.get('proposal') or state.get('worker'))
    previous = state.get('bot_status') or {}
    if not active and not requested and not previous.get('active') and not state.get('recovery_prompt'):
        return
    try:
        text = (progress_panel.describe(state, _studio_status(job), send_topics.schedule_status(cfg, state) if isinstance(cfg, dict) else '',
                                        dispatch=bool(_dispatch)) if active or requested else '')
        changed = _progress(state, text, replace=requested)
        if progress_panel.clear_prompt(state, tg, str(env('TELEGRAM_CHAT_ID'))):
            changed = True
        if active and state.get('bot_status'):
            state['bot_status']['active'] = True
        if changed and not requested:  # /status is saved with the Telegram cursor.
            save_state(state)
            common.persist('telegram: status panel')
    except Exception as exc:
        log('Ошибка панели статуса', type(exc).__name__)


# One process-local slot. The persisted worker_* job without a run ID is
# the recovery record, never an instruction to submit again on startup.
_dispatch_pool = ThreadPoolExecutor(max_workers=1)
_dispatch = None


def _dispatch_key(job):
    return (job.get('id'), job.get('worker_mode'), job.get('script_revision'),
            job.get('dispatch_request_id'))


def _start_worker(state, job, mode):
    global _dispatch
    control = state.get('control', {})
    if (_dispatch or state.get('worker') or state.get('current') is not job
            or control.get('stopped') or control.get('stop_pending')
            or control.get('dispatch_uncertain') or job.get('status') in ACTIVE_WORKER_STATES):
        return False
    job.pop('failed_stage', None)
    job['_usage_baseline'] = common.usage_snapshot()
    job['dispatch_request_id'] = uuid.uuid4().hex
    job['worker_mode'] = mode
    job['dispatch_requested_at'] = time.time()
    job['status'] = {'draft': 'worker_draft', 'voice': 'worker_voice', 'render': 'worker_render'}[mode]
    job['updated'] = time.time()
    save_state(state)
    if common.persist('job: worker queued') is False:
        raise RuntimeError('Не удалось подтвердить сохранение намерения запуска')
    # No mutable references into coordinator state cross the thread boundary.
    snapshot = json.loads(json.dumps(job))
    # A mix reuses the result artifact. Large shot metadata stays with the coordinator.
    snapshot.pop('assets', None)
    snapshot.pop('generation', None)
    if snapshot.get('editor_receipt'):
        snapshot.pop('fact_notes', None)
    if mode == 'render' and job.get('kind') == 'short' and not job.get('mix_run'):
        snapshot['recent_visual_assets'] = recent_assets(state, job['id'])
    try:
        future = _dispatch_pool.submit(common.dispatch_worker, mode, snapshot)
    except Exception:
        # Thread startup can fail after enqueue. Quarantine the submission.
        _dispatch_pool.shutdown(wait=False, cancel_futures=True)
        job['status'] = 'dispatch_uncertain'
        state.setdefault('control', {})['dispatch_uncertain'] = True
        save_state(state)
        common.persist('worker: dispatch submission uncertain')
        raise
    _dispatch = (_dispatch_key(job), future)
    return True


def _tick_dispatch(state):
    global _dispatch
    if not _dispatch or not _dispatch[1].done():
        return
    key, future = _dispatch
    _dispatch = None
    job = state.get('current')
    mode = key[1]
    if (state.get('worker') or not job or key != _dispatch_key(job)
            or job.get('status') != 'worker_' + mode):
        # Never attach/cancel a stale run against a different job or revision.
        state.setdefault('control', {}).update(stopped=True, dispatch_uncertain=True)
        save_state(state)
        common.persist('worker: stale dispatch result')
        tg.send('Привязка запуска изменилась. Автоматический запуск заблокирован. Проверьте Actions.')
        return
    try:
        run_id = future.result()
        if type(run_id) is not int or run_id <= 0:
            raise ValueError('Invalid run ID')
    except Exception as exc:
        job['status'] = 'dispatch_uncertain'
        job['error'] = type(exc).__name__
        state.setdefault('control', {})['dispatch_uncertain'] = True
        save_state(state)
        common.persist('worker: dispatch outcome uncertain')
        tg.send('Запуск не подтверждён. Повтор заблокирован. Проверьте Actions → worker перед /adopt_worker RUN_ID или /confirm_no_worker.')
        return
    state['worker'] = {'run_id': run_id, 'job_id': job['id'], 'mode': mode, 'started': time.time()}
    if mode == 'draft':
        job['generation_started'] = True
        send_topics.set_topic_status(state, job['topic'], 'used')
    control = state.get('control', {})
    if control.get('stop_pending') or control.get('stopped'):
        _stop(state)  # persists the bound ID before cancellation
        return
    save_state(state)
    common.persist('job: worker dispatched')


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
    except Exception:
        job['error'] = traceback.format_exc()[-5000:]
        job['status'] = 'dispatch_uncertain'
        job['generation_started'] = False
        state.setdefault('control', {})['dispatch_uncertain'] = True
        save_state(state)
        common.persist('queue: dispatch outcome uncertain')
        tg.send('GitHub не подтвердил ID запуска worker. Запуск мог быть принят, поэтому я не запускаю повторно и не помечаю тему использованной. Проверьте Actions → worker. До выяснения новый worker не будет запущен. ' + job['error'][-1000:])



def _retain_master(job, run_id):
    job['archive_pending'] = True
    job['artifact_run_id'] = int(run_id)


def _archive_notice(job):
    return (f"Архив MP4 не подтверждён. Зашифрованный файл хранится в Actions "
            f"→ run {job['artifact_run_id']} → worker-output (2 дня). Для восстановления нужен координатор.")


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
    if final_archive.configured(load_config()) or job.get('archive_pending'):
        _retain_master(job, worker['run_id'])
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
                'Причина восстановления: ' + reason +
                (NL + _archive_notice(job) if job.get('archive_pending') else ''), buttons)
    except Exception as send_error:
        log('Не удалось отправить уведомление о восстановленном видео:', repr(send_error))
    return True

def _mix_panel(job, path):
    suffix = ':' + job['id'] + ':' + str(job['mix_run'])
    def button(label, action):
        return {'text': label, 'callback_data': action + suffix}
    track = job.get('track')
    rows = []
    if track:
        caption = '%s — %s, %s дБ. Источник %s. Права %s. Атрибуция %s.' % (
            track['title'], track['author'], job['mix_level'], track['source'],
            track['rights'], track['attribution'])
        rows.append([button('Тише', 'quieter'), button('Громче', 'louder')])
    else:
        caption = 'Только голос. Музыка отключена.' if job.get('voice_only') else 'Нет проверенной музыки. Загрузка заблокирована.'
    rows.append([button('Заменить музыку', 'replace_music'), button('Без музыки', 'no_music')])
    if track or job.get('voice_only'):
        rows.append([button('Права проверены · загрузить приватно', 'accept_mix')])
    coverage = job.get('visual_coverage')
    if coverage and job.get('visual_recovery'):
        caption += NL + 'Анимированный фон с субтитрами, без внешних клипов.'
    elif coverage:
        caption += NL + ('Видеоряд: клипы %.1f%%, схемы и типографика %.1f%%, без подходящего кадра %.2f с.'
                         % (coverage['media_percent'], coverage['graphic_percent'], coverage['gap_seconds']))
        if 'physical_percent' in coverage:
            caption += NL + ('Движение персонажей %.1f%%, предметов и механизмов %.1f%%, вставки %.1f%%.'
                             % (coverage['character_percent'], coverage['object_percent'], coverage['editorial_percent']))
        elif 'motion_percent' in coverage:
            caption += NL + ('Планы с проверенным движением после сигнала занимают %.1f%% ролика. Статичные планы %.2f с.'
                             % (coverage['motion_percent'], coverage['hold_seconds']))
        if 'active_frame_percent' in coverage:
            caption += NL + ('Изменения в области действия обнаружены в %.1f%% замеров.' % coverage['active_frame_percent'])
        if 'anime_percent' in coverage:
            caption += NL + ('Аниме без схем %.1f%%. Постепенное появление деталей %.2f с.'
                             % (coverage['anime_percent'], coverage['reveal_seconds']))
    if job.get('art_receipt') and job.get('assets'):
        caption += NL + f"Таймкоды — /shot. Замена — /shot N, номер плана от 1 до {len(job['assets'])}."
    if job.get('visual_recovery'):
        caption = 'Резервная сборка · программная графика без ImageGen.' + NL + caption
    tg.send_video(path, caption, rows)


def _change_mix(state, job, action, parts):
    if (job.get('status') != 'await_mix' or state.get('worker') or job.get('video_id')
            or parts[2:] != [str(job.get('mix_run'))]):
        return
    if action == 'accept_mix':
        if not job.get('track') and not job.get('voice_only'):
            return
        job['approve_mix'] = job['mix_hash']
    else:
        job.pop('approve_mix', None)
        if action in ('quieter', 'louder'):
            if not job.get('track'):
                return
            level = job['mix_level'] + (3 if action == 'louder' else -3)
            if not -24 <= level <= -18:
                tg.send('Достигнута граница диапазона от −24 до −18 дБ.')
                return
            job['mix_level'] = level
        elif action == 'replace_music':
            if job.get('track') and job['track_count'] < 2:
                tg.send('В каталоге пока нет второго разрешённого трека.')
                return
            job['mix_index'] += 1
            job['voice_only'] = False
        else:
            job['voice_only'] = True
    _start_worker(state, job, 'render')


def _tick_art_cancellations(cfg, state, task, pool):
    outbox = state.get('art_cancellations') or {}
    if task and task[1] is not None:
        key, future, _ = task
        if not future.done():
            return task
        try:
            future.result()
        except Exception as error:
            log('Отмена арта ожидает доставки:', type(error).__name__)
            return key, None, time.monotonic()+60
        marker = outbox.pop(key, None)
        if marker is not None:
            try:
                save_state(state)
                if common.persist('art: cancellation delivered') is False:
                    raise RuntimeError('Состояние не сохранено')
            except Exception:
                outbox[key] = marker
                save_state(state)
                return key, None, time.monotonic()+60
        task = None
    if not outbox or not cfg.get('art_bridge_repo'):
        return task
    if task and time.monotonic() < task[2]:
        return task
    key = next(iter(outbox))
    marker = dict(outbox[key])

    def deliver():
        art_bridge.Bridge(cfg).cancel(marker)

    return key, pool.submit(deliver), 0


def _repair_art(state, job, shots):
    if (state.get('control', {}).get('stopped') or job.get('kind') != 'short' or state.get('worker') or job.get('video_id') or not job.get('art_receipt')
            or not art_bridge.pointer_ok(job.get('art_request'), job['id'], art_bridge.draft_id(job),
                                         job.get('voice_artifact_run_id'))
            or job.get('art_repairs', 0) >= 8 or not shots
            or any(type(n) is not int or not 1 <= n <= 640 for n in shots)):
        return False
    job['art_epoch'] = dict(shots=sorted(set(shots)), receipt=job.pop('art_receipt'))
    job['art_repairs'] = job.get('art_repairs', 0) + 1
    job['status'] = 'await_art'
    for key in ('approve_mix', 'mix_run', 'mix_hash', 'assets', 'visual_coverage', 'error',
                'failure_traceback', 'failed_stage', 'last_worker_conclusion', 'repair_shots'):
        job.pop(key, None)
    save_state(state)
    common.persist('art: request selected replacements')
    tg.send('Жду новые иллюстрации для планов ' + ', '.join(map(str, shots)) +
            '. Остальные иллюстрации и озвучка сохранены.')
    return True


def _bridge_code(error):
    # Only emit fixed diagnostics. Never forward provider payloads or credentials.
    message = str(error)
    for fragment, code in (
        ('версии правок движения', 'MOTION_HASH_MISMATCH'),
        ('версия правок движения', 'MOTION_HASH_MISMATCH'),
        ('Результат не подтверждён', 'RECEIPT_SCHEMA_INVALID'),
        ('Хеш каталога', 'CATALOG_HASH_MISMATCH'),
        ('CATALOG_DUPLICATE_BASE','CATALOG_DUPLICATE_BASE'),
        ('CATALOG_ASSET_MISSING','CATALOG_ASSET_MISSING'),
        ('CATALOG_ASSET_SIZE_MISMATCH','CATALOG_ASSET_SIZE_MISMATCH'),
        ('CATALOG_ASSET_HASH_MISMATCH','CATALOG_ASSET_HASH_MISMATCH'),
        ('CATALOG_MEDIA_INVALID','CATALOG_MEDIA_INVALID'),
        ('CATALOG_REVISION_STALE','CATALOG_REVISION_STALE'),
        ('BRIDGE_VALIDATOR_UNAVAILABLE','BRIDGE_VALIDATOR_UNAVAILABLE'),
        ('VALIDATOR_UPDATED','VALIDATOR_UPDATED'),
        ('CATALOG_SCHEMA_INVALID', 'CATALOG_SCHEMA_INVALID'),
        ('Каталог не покрывает', 'CATALOG_SCHEMA_INVALID'),
        ('Проверка слоёв', 'REVIEW_VERSION_MISMATCH'),
        ('Повторяется жест', 'GESTURE_REPEAT'),
        ('покрытие анимацией', 'MOTION_COVERAGE'),
        ('визуальный контроль', 'VISUAL_QA_FAILED'),
        ('профилю', 'ROLE_MISMATCH'),
        ('отменён', 'CANCELLED'),
        ('request_digest:', 'EDITOR_REQUEST_MISMATCH'),
        ('fact_checked:', 'EDITOR_FACTS_MISSING'),
        ('scenes.', 'EDITOR_SCRIPT_STRUCTURE'),
        ('mid_hook:', 'EDITOR_HOOK_TIMING'),
        ('narration:', 'EDITOR_NARRATION_LENGTH'),
        ('HOOK_EVIDENCE', 'HOOK_EVIDENCE'),
        ('SHOT_MOTION_MISMATCH', 'SHOT_MOTION_MISMATCH'),
        ('LAYER_TYPE_INVALID','LAYER_TYPE_INVALID'),
        ('INDEPENDENT_REVIEW_REQUIRED','INDEPENDENT_REVIEW_REQUIRED'),
        ('SIGNAL_CONFLICT','SIGNAL_CONFLICT'),
        ('REPAIR_LIMIT','REPAIR_LIMIT'),
        ('SAMPLE_RENDER_FAILED','SAMPLE_RENDER_FAILED'),
        ('SAMPLE_VERSION_INVALID','SAMPLE_VERSION_INVALID'),
        ('HTTP ', 'BRIDGE_HTTP'),
        ('временно недоступен','BRIDGE_UNAVAILABLE')):
        if fragment in message:
            return code
    return 'INVALID_RESPONSE' if isinstance(error, (ValueError,TypeError,KeyError)) else 'BRIDGE_ERROR'


def _late_layers(job):
    ref = job.get('art_request') or {}
    info = job.get('art_wait') or {}
    return (job.get('art_retry_paused') and job.get('bridge_code') == 'ART_WAIT_TIMEOUT'
            and job.get('status') == 'await_art' and not job.get('art_epoch')
            and not ref.get('motion_review') and ref.get('motion_version') == 6
            and info.get('key') == ref.get('key') and info.get('reconciled')
            and 0 <= time.time() - info.get('last_observed', 0) < 6 * 3600)


def _studio_status(job):
    if not job:
        return ''
    stage = job.get('status')
    if stage == 'await_editor':
        label = 'ожидаю редакцию и подтверждение источников'
    elif stage == 'await_art':
        label = ('нет ответа от студии · проверяю готовый пакет каждые 3 мин' if _late_layers(job)
                 else 'проверка приостановлена' if job.get('art_retry_paused') else 'ожидаю режиссуру, ImageGen ещё не запущен'
                 if (job.get('art_request') or {}).get('motion_review') else 'ожидаю каталог и независимую проверку')
    elif stage == 'queued_render':
        label = 'резервная сборка' if job.get('visual_recovery') else 'манифест проверен, файлы и рендер в очереди'
    else:
        return ''
    code = job.get('bridge_code')
    wait_info = job.get('art_wait') or {}
    last = wait_info.get('last_observed', wait_info.get('started'))
    stamp = (datetime.datetime.fromtimestamp(last, datetime.timezone.utc).strftime('%d.%m %H:%M UTC')
             if stage == 'await_art' and last else '')
    return ('Производство — ' + label + ((' · ' + code) if code else '') +
            ((' · последнее наблюдение ' + stamp) if stamp else '') + NL)


def _queue_editor(job):
    job.pop('visual_recovery', None)
    job.pop('editor_receipt', None)
    job.pop('editor_warning', None)
    job.pop('editor_warning_rev', None)
    job.pop('bridge_code', None)
    job['editor_wait_started'] = time.time()
    job['status'] = 'await_editor'
    job['editor_key'] = art_bridge.digest(smart.request(job))


def _tick_editor(cfg, state, task, pool):
    job = state.get('current') or {}
    pending = task and task[1] is not None and not task[1].done()
    if pending:
        return task
    if (job.get('status') != 'await_editor' or state.get('worker') or _dispatch
            or state.get('control', {}).get('stopped')):
        return None
    if not job.get('editor_wait_started'):
        job['editor_wait_started'] = time.time()
        save_state(state)
        common.persist('script: editor wait initialized')
    expired = job.get('kind') == 'short' and time.time() - job['editor_wait_started'] >= 20 * 60
    req = smart.request(job)
    key = art_bridge.digest(req)
    if key != job.get('editor_key'):
        raise ValueError('Изменилась редакция в очереди')
    if task and task[0] == key:
        if task[1] is None:
            if time.monotonic() < task[2]:
                return task
        else:
            try:
                result = task[1].result()
            except Exception as exc:
                code = _bridge_code(exc)
                log('Editor pending:', code)
                revision = getattr(exc, 'response_revision', None)
                if job.get('bridge_code') != code or job.get('editor_warning_rev') != revision:
                    job['bridge_code'] = code
                    job['editor_warning_rev'] = revision
                    job['editor_warning'] = True
                    save_state(state)
                    common.persist('script: editor pending')
                    detail = ('\n' + str(exc)[:1200]) if isinstance(exc, smart.EditorRejected) else ''
                    tg.send('Проверка редакции — ' + code + '. Текст сохранён. Ожидаю исправленный ответ.' + detail)
                return key, None, time.monotonic()+120
            if result:
                before = dict(job)
                before_cancellations = dict(state.get('art_cancellations', {}))
                manual = bool(result.get('manual_script'))
                job.update(result, status='await_script_approval')
                for field in ('editor_warning','editor_warning_rev','editor_key','bridge_code','editor_wait_started'):
                    job.pop(field, None)
                if manual:
                    # An invalid text must never become an approvable draft or carry a receipt.
                    job.pop('draft', None)
                    job.pop('editor_receipt', None)
                    job['script_revision'] = int(job.get('script_revision', 1)) + 1
                    marker = art_bridge.cancellation(job['id'], key)
                    state.setdefault('art_cancellations', {})[art_bridge.digest(marker)] = marker
                else:
                    for field in ('manual_script','manual_script_error'):
                        job.pop(field, None)
                save_state(state)
                if common.persist('script: editor manual fallback' if manual else 'script: reviewed by ChatGPT') is False:
                    job.clear()
                    job.update(before)
                    state['art_cancellations'] = before_cancellations
                    save_state(state)
                    return key, None, time.monotonic()+60
                _send_script(job)
                return None
            return key, None, time.monotonic()+60
    return key, pool.submit(lambda: smart.exchange(art_bridge.Bridge(cfg), req, cfg, expired=expired)), 0


# A long-lived poll can have old modules in memory even after persist() rebases.
# Compare the checkout that started this process, not the current working tree.
_reload_poll = Event()
_poll_revision = None


def _check_art_validator():
    if not _poll_revision:
        return
    try:
        local = common._git('rev-parse', '--verify', _poll_revision + ':src')
        branch = os.environ.get('GITHUB_REF_NAME') or 'main'
        remote = common.gh('api', 'repos/{owner}/{repo}/git/trees/' + branch,
                           '--jq', '.tree[] | select(.path=="src" and .type=="tree") | .sha',
                           timeout=12)
        expected = local.stdout.strip()
        current = remote.stdout.strip()
        if local.returncode or not all(art_bridge.sha_ok(v, art_bridge.COMMIT) for v in (expected, current)):
            raise RuntimeError
    except (OSError, RuntimeError):
        raise art_bridge.BridgeError('Art bridge временно недоступен') from None
    if current != expected:
        _reload_poll.set()
        raise art_bridge.BridgeError('VALIDATOR_UPDATED')


def _recovery_buttons(job):
    ref = job.get('art_request') or {}
    if job.get('kind') != 'short' or not ref.get('key'):
        return None
    return [[{'text': 'Собрать без ImageGen · резервная графика',
              'callback_data': 'recover:' + job['id'] + ':' + ref['key'][:16]}]]


def _recovery_notice(state, job, text):
    buttons = _recovery_buttons(job)
    result = tg.send(text, buttons)
    if buttons and isinstance(result, dict):
        chat = str(env('TELEGRAM_CHAT_ID'))
        progress_panel.clear_prompt(state, tg, chat, replaced=True)
        progress_panel.remember_prompt(state, result, chat, job)
        save_state(state)
        common.persist('telegram: recovery prompt')


def _recover_visuals(cfg, state, job, parts):
    """Reuse approved narration. A previous order, mix or publication cannot be resumed here."""
    ref = job.get('art_request') or {}
    voice = job.get('voice_artifact_run_id')
    control = state.get('control', {})
    if (job.get('kind') != 'short' or job.get('status') != 'await_art'
            or _dispatch or state.get('worker') or any(control.get(k) for k in
                ('stopped', 'stop_pending', 'dispatch_uncertain'))
            or any(job.get(k) for k in ('mix_run', 'approve_mix', 'video_id', 'art_receipt', 'manual_script'))
            or not voice or not job.get('draft')
            or not art_bridge.pointer_ok(ref, job['id'], art_bridge.draft_id(job), voice)
            or parts != [ref['key'][:16]] or (smart.enabled(cfg) and not smart.reviewed(job))):
        tg.send('Резервная сборка недоступна для этой версии. Проверьте /status.')
        return
    before = dict(job)
    cancellations = dict(state.get('art_cancellations', {}))
    marker = art_bridge.cancellation(job['id'], ref['draft_id'])
    state.setdefault('art_cancellations', {})[art_bridge.digest(marker)] = marker
    for field in ('art_request', 'art_receipt', 'art_wait', 'art_epoch', 'art_recheck',
                  'art_retry_paused', 'art_retry_after', 'art_transient_attempts', 'bridge_code',
                  'picture_run', 'repair_shots', 'art_replan_v6', 'art_wait_warning'):
        job.pop(field, None)
    job.update(status='queued_render', visual_recovery=True)
    try:
        save_state(state)
        if common.persist('art: switch to recovery with approved voice') is False:
            raise RuntimeError('Не удалось сохранить выбор резервной сборки')
    except Exception:
        job.clear()
        job.update(before)
        state['art_cancellations'] = cancellations
        save_state(state)
        raise
    tg.send('Соберу превью с программной графикой и прежней озвучкой. Загрузку нужно согласовать отдельно.')


def _art_wait(cfg, state, job, ref):
    tag = ref['key']
    info = job.get('art_wait')
    if not info or info.get('key') != tag:
        job['art_wait'] = dict(key=tag, started=time.time())
        save_state(state)
        common.persist('art: external wait started')
        return
    if (info.get('reconciled') and not info.get('revision_checked') and ref.get('motion_version',0) >= 5
            and not ref.get('motion_review')):
        # Pre-upgrade poll attempted a null revision even after a completed sample.
        info.pop('reconciled')
    elapsed = time.time() - info['started']
    warning, escalation = cfg.get('art_warning_minutes'), cfg.get('art_escalation_minutes')
    soft = (warning if type(warning) is int and 1 <= warning <= 1440 else 30) * 60
    hard = max(soft, (escalation if type(escalation) is int and 1 <= escalation <= 1440 else 90) * 60)
    stage = 'escalated' if elapsed >= hard else 'warned' if elapsed >= soft else None
    if stage == 'escalated' and not info.get('reconcile_due'):
        info['reconcile_due'] = True
        save_state(state)
        common.persist('art: reconciliation due')
    if (stage is None or info.get(stage) or info.get('escalated')
            or (info.get('warning_retry_after') or 0) > time.time()):
        return
    try:
        _recovery_notice(state, job, 'Озвучка готова. ' + ('Проверяю доставку задания повторно.'
                if stage == 'escalated' else 'Ещё жду графику. Можно продолжить ожидание.'))
    except Exception as error:
        info['warning_retry_after'] = time.time() + 60
        save_state(state)
        common.persist('art: warning delivery deferred')
        observability.emit('art_warning_delivery', reason=type(error).__name__, next_seconds=60, key=tag)
        return
    info[stage] = True
    info.pop('warning_retry_after', None)
    save_state(state)
    common.persist('art: external wait ' + stage)
    observability.emit('art_external_wait', reason=stage.upper(), key=tag,
                       next_seconds=0 if stage == 'escalated' else max(0, hard-elapsed))


def _tick_art(cfg, state, task, pool):
    job = state.get('current') or {}
    ref = job.get('art_request')
    pending = task and task[1] is not None and not task[1].done()
    if (_reload_poll.is_set() or job.get('status') != 'await_art' or not ref or state.get('worker') or _dispatch
            or state.get('control',{}).get('stopped') or state.get('control',{}).get('stop_pending')):
        return task if pending else None
    epoch = job.get('art_epoch',0)
    identity = (job['id'], art_bridge.draft_id(job), job.get('voice_artifact_run_id'), ref.get('key'), epoch)
    late = _late_layers(job)
    if job.get('art_retry_paused') and not late:
        return task if pending else None
    if not art_bridge.pointer_ok(ref,*identity[:3]) or not art_bridge.enabled(cfg):
        return task if pending else None
    if not late:
        _art_wait(cfg, state, job, ref)
    if pending:
        return task
    if task and task[0] == identity:
        if task[1] is None:
            if time.monotonic() < task[2]:
                return task
        else:
            try:
                result = task[1].result()
                updated, receipt = result[:2]
                observability.emit('art_check_complete', since=task[2] or None, key=ref['key'],
                                   reason='RECEIPT' if receipt else 'WAITING')
                if len(result) > 2:
                    job['art_wait'].update(reconciled=True, revision_checked=True, last_observed=time.time(),
                                           delivery='resent' if result[2] else 'reconciled')
                    save_state(state)
                    common.persist('art: delivery reconciled')
                    observability.emit('art_signal_reconcile',
                                       reason='RESENT' if result[2] else 'NO_REPLACEMENT', key=ref['key'])
            except Exception as error:
                if _reload_poll.is_set():
                    return None
                code = _bridge_code(error)
                if late:
                    if code.startswith('BRIDGE_'):
                        if job['art_wait'].get('last_check_error') != code:
                            job['art_wait']['last_check_error'] = code
                            save_state(state)
                            common.persist('art: late verification deferred ' + code)
                            detail = ('Для проверки клипов недоступны FFmpeg или FFprobe.'
                                      if code == 'BRIDGE_VALIDATOR_UNAVAILABLE'
                                      else 'Не удалось прочитать или проверить ответ студии.')
                            tg.send(detail + ' Код ' + code + '. Повторю проверку через 3 минуты.')
                        return identity, None, time.monotonic() + 180
                    job.update(bridge_code=code)
                    save_state(state)
                    common.persist('art: late validation paused')
                    _recovery_notice(state, job, 'Поздний пакет не прошёл проверку — ' + code +
                                     '. После исправления нажмите «Рестарт».')
                    return None
                if (isinstance(error, art_bridge.DuplicateBaseError)
                        and error.repair_ref and error.repair_receipt and job.get('kind') == 'short'):
                    before = dict(job)
                    job.update(art_request=error.repair_ref, art_receipt=error.repair_receipt)
                    job.pop('art_epoch', None)
                    if _repair_art(state, job, error.shots):
                        return None
                    job.clear()
                    job.update(before)
                    code = 'ART_REPLACEMENT_LIMIT'
                if code in ('SAMPLE_RENDER_FAILED', 'REPAIR_LIMIT', 'ART_REPLACEMENT_LIMIT') or (
                        job['art_wait'].get('reconcile_due') and not code.startswith('BRIDGE_')):
                    job.update(bridge_code=code, art_retry_paused=True)
                    save_state(state)
                    common.persist('art: validation paused')
                    _recovery_notice(state, job, 'Проверка графики приостановлена — ' + code +
                                     '. После исправления нажмите «Рестарт» для перепроверки.')
                    return None
                if job.get('bridge_code') != code:
                    job.update(bridge_code=code, art_wait_warning=True)
                    job['art_wait']['last_observed'] = time.time()
                    save_state(state)
                    common.persist('art: pending verification ' + code)
                    guidance = 'Повторно проверю ответ без перезапуска генерации.'
                    tg.send('Проверка иллюстраций — ' + code + '. Озвучка сохранена. ' + guidance)
                    log('Art bridge pending', code)
                if code.startswith('BRIDGE_'):
                    attempts = min(job.get('art_transient_attempts', 0) + 1, 4)
                    job['art_transient_attempts'] = attempts
                    if attempts == 4:
                        job.update(bridge_code='BRIDGE_RECHECK_PAUSED', art_retry_paused=True)
                        save_state(state)
                        common.persist('art: transient retry limit')
                        tg.send('Временная недоступность сохраняется после четырёх проверок. Озвучка сохранена. '
                                'Когда доступ восстановится, нажмите «Рестарт» для проверки того же заказа.')
                        return None
                    delay = 15 * 2 ** (attempts - 1) + random.uniform(0, 5)
                    job['art_retry_after'] = time.time() + delay
                    save_state(state)
                    common.persist('art: retry deadline')
                    observability.emit('art_recheck', reason=code, attempt=attempts,
                                       next_seconds=delay, key=ref['key'])
                else:
                    delay = 180
                return identity, None, time.monotonic() + delay
            info = job['art_wait']
            if late and (updated != ref or not receipt):
                return identity, None, time.monotonic() + 180
            # Consume a late result before applying the deadline. Restart opens a fresh window.
            if (not receipt and updated == ref and info.get('reconciled')
                    and time.time() - info.get('last_observed', info['started']) >= 15 * 60):
                job.update(art_retry_paused=True, bridge_code='ART_WAIT_TIMEOUT')
                save_state(state)
                common.persist('art: paused after unanswered delivery')
                message = ('Нет готового пакета графики. Проверьте, включено ли производство по событиям GitHub. '
                           'Ещё до 6 часов после повторного запроса проверяю ответ каждые 3 минуты. '
                           'Повторно генерацию не запускаю.' if _late_layers(job) else
                           'Графика не получена. Пауза. «Рестарт» проверит тот же заказ.')
                _recovery_notice(state, job, message)
                return None
            before = dict(job)
            job.pop('art_transient_attempts', None)
            job.pop('art_retry_after', None)
            job.pop('art_wait_warning', None)
            job.pop('bridge_code', None)
            job['art_request'] = updated
            if updated != ref and job.get('art_replan_v6'):
                job.pop('art_replan_v6', None)
            job.pop('art_epoch',None)
            if receipt:
                recovered = job.get('art_recheck') or {}
                if (art_bridge.digest(receipt) == recovered.get('receipt')
                        and recovered.get('reason') not in ('BRIDGE_HTTP', 'BRIDGE_UNAVAILABLE')):
                    job.update(bridge_code='AWAIT_REPAIRED_RECEIPT', art_wait_warning=True)
                    if info.get('reconcile_due'):
                        job['art_retry_paused'] = True
                        save_state(state)
                        common.persist('art: unchanged rejected receipt paused')
                        _recovery_notice(state, job, 'Пакет не исправлен. Проверка приостановлена до «Рестарт».')
                        return None
                    if before.get('bridge_code') != job['bridge_code']:
                        save_state(state)
                        common.persist('art: waiting for corrected revision')
                        tg.send('Нужен исправленный пакет иллюстраций на новой ревизии. Озвучка сохранена.')
                    return identity, None, time.monotonic() + 180
                job.pop('art_retry_paused', None)
                job.update(art_receipt=receipt,status='queued_render')
                job.pop('art_wait', None)
            if updated != ref or epoch or receipt or 'art_retry_after' in before:
                save_state(state)
                if common.persist('art: receipt accepted' if receipt else 'art: renewed') is False:
                    job.clear()
                    job.update(before)
                    save_state(state)
            return (identity[0],identity[1],identity[2],job['art_request']['key'],
                    job.get('art_epoch',0)), None, time.monotonic() + (0 if updated != ref else 60)

    if task is None and (job.get('art_retry_after') or 0) > time.time():
        return identity, None, time.monotonic() + min(job['art_retry_after'] - time.time(), 185)
    snapshot = dict(ref)
    saved_job = dict(job, art_wait=dict(job.get('art_wait') or {}))

    def check():
        bridge = art_bridge.Bridge(cfg)
        if late:
            # Read only. No sample dispatch, repair, replay or replan during a timeout.
            result = bridge._json(bridge._path(snapshot['key'], 'receipt.json'),
                                  limit=art_bridge.CONTROL_BYTES, raw=True, missing=True)
            if result is None or bridge.cancelled(snapshot):
                return snapshot, None
            return snapshot, bridge._accept_receipt(snapshot, result)
        try:
            if saved_job.get('kind') == 'short' and not epoch:
                updated, receipt = bridge.pending_short(snapshot, saved_job)
            else:
                updated, receipt = bridge.status(snapshot,epoch)
            recheck = saved_job.get('art_recheck') or {}
            reason = recheck.get('reason')
            if (receipt and updated == snapshot and cfg.get('studio_event_branch')
                    and art_bridge.digest(receipt) == recheck.get('receipt')
                    and reason in common.ART_FAILURE_CODES and not reason.startswith('BRIDGE_')):
                _check_art_validator()
                current = bridge._json(bridge._path(snapshot['key'], 'receipt.json'),
                                       limit=art_bridge.CONTROL_BYTES, raw=True, missing=True)
                if (isinstance(current, dict) and all(current.get(k) == v for k, v in receipt.items())
                        and not bridge.cancelled(snapshot)):
                    bridge.repair('layers', snapshot['key'], art_bridge.digest(current), reason)
            info = saved_job.get('art_wait') or {}
            if (receipt is None and info.get('reconcile_due') and not info.get('reconciled')
                    and not epoch and updated == snapshot
                    and not bridge.cancelled(snapshot)):
                if not cfg.get('studio_event_branch'):
                    return updated, receipt, False
                if snapshot.get('motion_version', 0) >= 5 and not snapshot.get('motion_review'):
                    sent = bridge.replay_layers(snapshot)
                else:
                    sent = bridge.notify('motion' if snapshot.get('motion_review') else 'layers',
                                         snapshot['key'], retry_from={None}, replay=True)
                return updated, receipt, sent
            return updated, receipt
        except (art_bridge.BridgeError, ValueError, TypeError, KeyError) as error:
            code = _bridge_code(error)
            if isinstance(error, art_bridge.DuplicateBaseError) and saved_job.get('kind') == 'short':
                # The coordinator requests an exact subset using the existing immutable parent.
                _check_art_validator()
                raise
            # Never resubmit network failures, cancellations or malformed references.
            if (not epoch and cfg.get('studio_event_branch') and code in {
                    'MOTION_HASH_MISMATCH','RECEIPT_SCHEMA_INVALID','CATALOG_HASH_MISMATCH',
                    'CATALOG_SCHEMA_INVALID','CATALOG_DUPLICATE_BASE','CATALOG_ASSET_MISSING','CATALOG_ASSET_SIZE_MISMATCH',
                    'CATALOG_ASSET_HASH_MISMATCH','REVIEW_VERSION_MISMATCH','GESTURE_REPEAT',
                    'MOTION_COVERAGE','VISUAL_QA_FAILED','ROLE_MISMATCH','SHOT_MOTION_MISMATCH',
                    'LAYER_TYPE_INVALID','INDEPENDENT_REVIEW_REQUIRED','INVALID_RESPONSE','CATALOG_MEDIA_INVALID',
                    'CATALOG_REVISION_STALE'}
                    and not bridge.cancelled(snapshot)):
                key = snapshot['key']
                revision = getattr(error, 'response_revision', None)
                motion = snapshot.get('motion_review')
                path = ('/contents/motion/'+key+'/direction.json' if motion else bridge._path(key,'receipt.json'))
                response = bridge._json(path, limit=art_bridge.CONTROL_BYTES, raw=True, missing=True)
                _check_art_validator()
                if (response is not None and getattr(error, 'response_key', None) == key
                        and revision == art_bridge.digest(response) and not bridge.cancelled(snapshot)):
                        bridge.repair('motion' if motion else 'layers', key, revision, code)
            raise

    started = time.monotonic()
    return identity, pool.submit(check), started


def _worker_finished(state, status_result=None):
    worker = state.get('worker')
    if not worker:
        return
    try:
        status, conclusion = (status_result.result() if status_result is not None
                              else common.worker_status(worker['run_id']))
    except Exception as e:
        log('Проверка worker:', type(e).__name__)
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
            if (isinstance(control_meta, dict) and control_result.get('ok') is True
                    and control_result.get('mode') == 'render' and control_result.get('job_id') == job['id']
                    and isinstance(control_meta.get('assets'), list)):
                job['assets'] = control_meta['assets']
            shutil.rmtree(control_folder, ignore_errors=True)
        except Exception as control_error:
            log('Не удалось забрать artifact остановленного worker:', repr(control_error))
        if job and not job.get('video_id'):
            _recover_upload_from_youtube(state, job, worker, 'Stop при недоступном artifact')
        if mode == 'render' and job.get('video_id') and final_archive.configured(load_config()):
            _retain_master(job, worker['run_id'])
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
        tg.send('Worker завершён, остановка подтверждена. Текущая задача и очередь очищены; приватные видео сохранены. Для нового задания выберите «▶ Шортс сейчас» или «▶ Длинное видео сейчас».' +
                (NL + _archive_notice(job) if job.get('archive_pending') else ''))
        return
    if control.pop('restart_pending', False):
        # Compatibility with an older bot version that cancelled a worker on Restart.
        # Treat its completion as a resumable stage, never as a Stop/archive operation.
        control['stopped'] = False
        control['resume_pending'] = True
        save_state(state)
        common.persist('control: legacy restart converted to resume')
    if conclusion != 'success':
        repair_shots = []
        failure_stage = 'unknown'
        failure_reason = 'Worker завершился: ' + str(conclusion)
        failure_traceback = ''
        failed_art = None
        try:
            failed_result, failed_folder = common.download_worker_artifact(worker['run_id'])
            common.merge_worker_usage(failed_folder, job.get('_usage_baseline'), worker.get('run_id'))
            if isinstance(failed_result, dict):
                failure_stage = str(failed_result.get('failed_stage') or failure_stage)
                if (mode == 'render' and failed_result.get('mode') == mode
                        and failed_result.get('job_id') == job['id'] and not job.get('mix_run')):
                    if failed_result.get('picture_cached'):
                        job['picture_run'] = int(worker['run_id'])
                    if failure_stage == 'verify_object_motion':
                        repair_shots = failed_result.get('repair_shots') or []
                    if failure_stage in ('restore_private_art', 'search_video_assets'):
                        reason = failed_result.get('reason_code')
                        receipt = job.get('art_receipt')
                        if (reason in common.ART_FAILURE_CODES and isinstance(receipt, dict)
                                and failed_result.get('voice_run_id') == job.get('voice_artifact_run_id')
                                and failed_result.get('art_receipt_digest') == art_bridge.digest(receipt)
                                and art_bridge.pointer_ok(job.get('art_request'), job['id'],
                                          art_bridge.draft_id(job), job.get('voice_artifact_run_id'))):
                            failed_art = dict(receipt=art_bridge.digest(receipt), reason=reason)
                failure_reason = str(failed_result.get('error') or failure_reason)
                failure_traceback = str(failed_result.get('traceback') or '')[-5000:]
            receipt_path = failed_folder / 'upload_receipt.json'
            receipt = None
            if mode == 'render' and receipt_path.exists():
                receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            elif mode == 'render' and failed_art is None:
                # Search is best-effort only. A missing result never authorizes a new upload.
                receipt = yt.find_upload_by_job(job.get('id'))
            if mode == 'render' and receipt:
                if receipt.get('video_id'):
                    job.update({k: receipt[k] for k in ('video_id', 'title', 'seconds') if receipt.get(k) is not None})
                    job['status'] = 'await_ready'
                    job['artifact_run_id'] = int(worker['run_id'])
                    if final_archive.configured(load_config()):
                        _retain_master(job, worker['run_id'])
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
                               'YouTube Studio: ' + yt.studio_url(job['video_id']) +
                               (NL + _archive_notice(job) if job.get('archive_pending') else ''))
                    if preview.exists():
                        tg.send_video(preview, caption, buttons)
                    else:
                        tg.send(caption, buttons)
                    shutil.rmtree(failed_folder, ignore_errors=True)
                    return
            shutil.rmtree(failed_folder, ignore_errors=True)
        except Exception as usage_error:
            log('Не удалось забрать usage из failed worker:', repr(usage_error))
        if failed_art is not None and (job.get('art_recheck') or {}).get('receipt') != failed_art['receipt']:
            job.update(status='await_art', art_recheck=failed_art, bridge_code=failed_art['reason'])
            job.pop('art_receipt', None)
            state['worker'] = None
            save_state(state)
            common.persist('art: automatic worker recheck')
            tg.send('Сбой проверки иллюстраций — ' + failed_art['reason'] +
                    '. Проверю ту же ревизию. Озвучка сохранена.')
            return
        if failed_art is None and _recover_upload_from_youtube(state, job, worker, 'worker завершился с ошибкой или artifact недоступен'):
            return
        can_resume = mode != 'render' and state.get('control', {}).get('resume_pending')
        job['status'] = ({'draft': 'queued_draft', 'voice': 'queued_voice', 'render': 'queued_render'}[mode] if can_resume else 'failed')
        state.setdefault('control', {}).pop('resume_pending', None)
        job['last_worker_conclusion'] = conclusion
        job['failed_stage'] = failure_stage
        job['error'] = failure_reason
        if failure_traceback:
            job['failure_traceback'] = failure_traceback
        state['worker'] = None
        save_state(state)
        if (repair_shots and not job.get('art_repairs') and not state['control'].get('stopped')
                and _repair_art(state, job, repair_shots)):
            return
        if repair_shots:
            job['repair_shots'] = repair_shots
            save_state(state)
        common.persist('worker: failed')
        if not state.get('control', {}).get('stopped'):
            detail = ('\nСтадия: ' + failure_stage + '\nПричина: ' + failure_reason[:900])
            if failure_traceback:
                detail += '\nФрагмент журнала: ' + failure_traceback[-700:]
            tg.send('Сборка завершилась с ошибкой (' + str(conclusion) + '). Задание сохранено.' +
                    detail + ('\nДля повторной замены проблемных планов отправьте /shot.' if repair_shots
                              else '\nПосле исправления нажмите «Рестарт».'))
        return
    state.setdefault('control', {}).pop('resume_pending', None)
    try:
        result, folder = common.download_worker_artifact(worker['run_id'])
        common.merge_worker_usage(folder, job.get('_usage_baseline'), worker.get('run_id'))
        if not result.get('ok'):
            raise RuntimeError(result.get('traceback') or result.get('error') or 'Worker вернул ошибку')
        result_id = (result.get('job') or {}).get('id') if mode == 'draft' else result.get('job_id')
        if result.get('mode') != mode or result_id != job['id']:
            raise RuntimeError('Результат worker относится к другому заданию или этапу')
        if result.get('generation'):
            stage = 'mix' if mode == 'render' and job.get('mix_run') else mode
            job.setdefault('generation', {})[stage] = result['generation']
        if mode == 'draft':
            common.increment_usage('drafts_generated')
            job.update(result['job'])
            if result['job'].get('manual_script'):
                for key in ('draft', 'voice_artifact_run_id', 'approve_mix', 'mix_run', 'claims_for'):
                    job.pop(key, None)
            else:
                job.pop('manual_script', None)
                job.pop('manual_script_error', None)
            job['status'] = 'await_script_approval'
            job['script_revision'] = int(job.get('script_revision', 0)) + 1
            job.pop('error', None)
            state['worker'] = None
            if smart.enabled(load_config()):
                _queue_editor(job)
                save_state(state)
                common.persist('script: awaiting ChatGPT')
                shutil.rmtree(folder, ignore_errors=True)
                return
            save_state(state)
            common.persist('script: generated')
            _send_script(job)
            shutil.rmtree(folder, ignore_errors=True)
        elif mode == 'voice':
            common.increment_usage('voice_tracks_generated')
            if not (folder / 'audio_manifest.json').exists():
                raise RuntimeError('Voice worker завершился без audio_manifest.json')
            job['voice_artifact_run_id'] = int(worker['run_id'])
            job.pop('repair_shots', None)
            job.pop('art_repairs', None)
            job.pop('picture_run', None)
            job['voice_seconds'] = (result.get('audio') or {}).get('audio_seconds')
            request = result.get('art_request')
            if job.get('visual_recovery') is True and job.get('kind') == 'short' and request is None:
                job['status'] = 'queued_render'
            elif art_bridge.enabled(load_config()) or request is not None:
                if not art_bridge.pointer_ok(request,job['id'],art_bridge.draft_id(job),int(worker['run_id'])):
                    raise art_bridge.BridgeError('Запрос иллюстраций отсутствует либо относится к другой озвучке')
                job['art_request'] = request
                job.pop('art_receipt',None)
                job.pop('art_epoch',None)
                job['status'] = 'await_art'
            else:
                job['status'] = 'queued_render'
            state['worker'] = None
            save_state(state)
            committed = common.persist('voice: generated')
            shutil.rmtree(folder, ignore_errors=True)
            if job['status'] != 'await_art' and committed is not False:
                _start_worker(state, job, 'render')
        else:
            meta = result['meta']
            if not job.get('mix_run'):
                common.increment_usage('videos_rendered')
            if meta.get('review_mix'):
                job.update(meta)
                job['mix_run'] = int(worker['run_id'])
                if result.get('picture_cached'):
                    job['picture_run'] = job['mix_run']
                job['status'] = 'await_mix'
                state['worker'] = None
                save_state(state)
                common.persist('mix: preview ready')
                try:
                    _mix_panel(job, folder / 'preview.mp4')
                except Exception:
                    tg.send('Не удалось доставить превью. Повторите /preview.')
                finally:
                    shutil.rmtree(folder, ignore_errors=True)
                return
            job.update(meta)
            job['status'] = 'await_ready'
            job['artifact_run_id'] = int(worker['run_id'])
            job['checked_at'] = time.time()
            archive_root = final_archive.configured(load_config())
            if archive_root or meta.get('archive_requested') is True:
                _retain_master(job, worker['run_id'])
            state['worker'] = None
            save_state(state)
            common.persist('video: generated')
            if job.get('archive_pending') and final_archive.archive(archive_root, folder, job):
                job.pop('archive_pending')
                save_state(state)
                common.persist('video: master archived')
            preview = folder / 'preview.mp4'
            if not preview.exists():
                raise RuntimeError('В artifact отсутствует preview.mp4')
            warning = (NL + 'ВНИМАНИЕ: ' + meta['warning']) if meta.get('warning') else ''
            caption = ('Видео собрано и загружено на YouTube в приватном режиме.' + NL +
                       'Название: ' + str(meta.get('title', '')) + NL +
                       'Длительность: ' + str(meta.get('seconds', '?')) + ' сек.' + warning + NL +
                       'Проверка/настройка публикации: ' + yt.studio_url(meta['video_id']) +
                       (NL + _archive_notice(job) if job.get('archive_pending') else ''))
            buttons = [[{'text': '🌐 Опубликовать', 'callback_data': 'publish:' + job['id']}],
                       [{'text': '🔒 Оставить приватным', 'callback_data': 'keep_private:' + job['id']}]]
            if job.get('kind') == 'long' and youtube_schedule.allowed():
                buttons.insert(1, [{'text': 'Права проверены · планирование',
                                    'callback_data': 'claims_ok:' + job['id'] + ':' + job['video_id']}])
            tg.send_video(preview, caption, buttons)
            # Telegram уже получил превью; временный artifact больше не нужен.
            if not job.get('archive_pending') and common.delete_worker_artifact(worker['run_id']):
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
        if job.get('status') not in ('await_script_approval', 'await_editor', 'await_ready', 'await_mix', 'dispatch_uncertain'):
            job['status'] = 'failed'
        job['error'] = details
        save_state(state)
        common.persist('worker: artifact processing failed')
        tg.send('Не удалось передать результат в Telegram. Состояние сохранено; повторный рендер не запускаю.' + NL + details[-1000:] + NL + 'Для повторной отправки используйте /script или /preview.')


def _begin_edit(job):
    job['status'] = 'await_script_edit'
    job['edit_started'] = time.time()
    job.pop('edit_token', None)
    job.pop('edit_rejected', None)
    job['edit_parts'] = []
    tg.send('Отправьте исправленный полный сценарий текстом. Если он длинный, отправьте несколько сообщений подряд. После последней части нажмите «Завершить редакцию». Общий предел — 30 000 символов. Старый сценарий сохранён до успешной обработки.')


def _accept_edit(text, cfg, state, job):
    if not text or len(text) > 30000:
        tg.send('Редакция должна содержать от 1 до 30 000 символов. Сократите текст и отправьте его заново.')
        return
    if smart.enabled(cfg):
        job.update(manual_script=text, script_revision=int(job.get('script_revision',1))+1)
        for field in ('draft','edit_parts','edit_rejected','art_request','art_receipt','art_epoch',
                      'voice_artifact_run_id','approve_mix','mix_run','claims_for'):
            job.pop(field,None)
        _queue_editor(job)
        save_state(state)
        common.persist('script: edit awaiting ChatGPT')
        tg.send('Ваша редакция сохранена. ChatGPT проверит факты и структуру до согласования.')
        return
    previous = json.loads(json.dumps(job.get('draft') or {}, ensure_ascii=False))
    manual = {key: job[key] for key in ('manual_script', 'manual_script_error') if key in job}
    try:
        if job.get('kind') == 'long':
            long_form.apply_edited_draft(job, cfg, text)
        else:
            pipeline.apply_edited_draft(job, cfg, text)
        job['script_revision'] = int(job.get('script_revision', 1)) + 1
        for key in ('art_request','art_receipt','art_epoch'):
            job.pop(key,None)
        job.pop('edit_parts', None)
        job.pop('edit_rejected', None)
        job.pop('manual_script', None)
        job.pop('manual_script_error', None)
        job['status'] = 'await_script_approval'
        job['updated'] = time.time()
        save_state(state)
        common.persist('script: edited')
        _send_script(job)
    except Exception:
        job['draft'] = previous
        job.update(manual)
        job['edit_parts'] = [text]
        job['edit_rejected'] = True
        job['edit_token'] = uuid.uuid4().hex[:12]
        job['status'] = 'await_script_edit'
        save_state(state)
        common.persist('script: edit rejected')
        tg.send('Не удалось преобразовать редакцию. Исходный сценарий и ваш текст сохранены. '
                'Повторите редакцию кнопкой или отправьте новый полный текст.' + NL + traceback.format_exc()[-1000:],
                [[{'text': 'Повторить редакцию', 'callback_data': 'finish_edit:' + job['id'] + ':' + job['edit_token']} ]])


def _finish_publication(state, job, decision):
    if job.get('artifact_run_id') and not job.get('archive_pending'):
        common.delete_worker_artifact(job['artifact_run_id'])
        job.pop('artifact_run_id', None)
    job['status'] = 'completed'
    job['completed_at'] = time.time()
    for temporary_key in ('worker_mode', 'updated', 'edit_started', 'edit_parts',
                          'voice_artifact_run_id', 'voice_seconds', '_usage_baseline', 'error', 'last_worker_conclusion'):
        job.pop(temporary_key, None)
    state.setdefault('completed', []).append(job.copy())
    state.setdefault('history', []).append(job['topic']['title'])
    state['current'] = None
    save_state(state)
    common.persist('job: ' + job['publication_decision'])
    tg.send(decision + NL + 'Перехожу к следующему заданию, если оно есть.')
    _start_next(state)


def _can_schedule(state, job):
    if (not youtube_schedule.allowed() or not job or job.get('status') != 'await_ready'
            or job.get('kind') not in ('short', 'long') or not job.get('video_id')
            or job.get('claims_for') != job['video_id'] or job.get('publication_decision')
            or state.get('worker') or state.get('control', {}).get('stopped')
            or state.get('control', {}).get('stop_pending')
            or state.get('control', {}).get('dispatch_uncertain')):
        return False
    if job['kind'] == 'short':
        if job.get('mix_run'):
            return bool(job.get('approve_mix') and job['approve_mix'] == job.get('mix_hash'))
        return job.get('voice_only_for') == job['video_id']
    return True


def _schedule_command(state, job, text):
    if not _can_schedule(state, job) or (job.get('schedule_intent') or {}).get('phase') == 'sending':
        tg.send('Расписание недоступно. Для ожидающего ответа используйте /schedule_status.')
        return
    try:
        publish_at = youtube_schedule.normalize_time(text, future=True)
    except ValueError as error:
        tg.send(str(error))
        return
    nonce = uuid.uuid4().hex[:12]
    binding = f"{job['id']}:{job['video_id']}:{nonce}"
    if len(('sconfirm:' + binding).encode()) > 64:
        tg.send('Для этого видео задайте расписание напрямую в Studio.')
        return
    job['schedule_intent'] = dict(video_id=job['video_id'], publish_at=publish_at,
                                  phase='draft', nonce=nonce)
    save_state(state)
    common.persist('schedule: draft')
    tg.send(f"Видео {job['video_id']} станет публичным {publish_at} (UTC). "
            'Подтвердите время и то, что видео ранее не публиковалось.',
            [[{'text': 'Подтвердить расписание', 'callback_data': 'sconfirm:' + binding}],
             [{'text': 'Отменить намерение', 'callback_data': 'scancel:' + binding}]])


def _reconcile_schedule(state, job):
    intent = (job or {}).get('schedule_intent') or {}
    if (not _can_schedule(state, job) or intent.get('phase') != 'sending'
            or intent.get('video_id') != job.get('video_id')):
        tg.send('Нет ожидающего подтверждения расписания для текущего видео.')
        return
    try:
        matches = youtube_schedule.is_scheduled(intent['video_id'], intent['publish_at'])
    except Exception:
        matches = False
    if matches:
        _complete_schedule(state, job, intent)
    else:
        tg.send(f"Расписание для {intent['video_id']} пока не подтверждено. "
                'Проверьте точный ID и время в Studio. Повторная запись заблокирована.')


def _complete_schedule(state, job, intent):
    intent['phase'] = 'scheduled'
    job['publication_decision'] = 'scheduled'
    _finish_publication(state, job, f"YouTube подтвердил расписание для {intent['video_id']} "
                                    f"на {intent['publish_at']} (UTC).")


def _confirm_schedule(state, job, intent):
    if not _can_schedule(state, job):
        tg.send('Для этого видео расписание больше недоступно.')
        return
    if intent['phase'] == 'sending':
        _reconcile_schedule(state, job)
        return
    if intent['phase'] != 'draft':
        return
    try:
        youtube_schedule.normalize_time(intent['publish_at'], future=True)
    except ValueError as error:
        tg.send(str(error))
        return
    intent['phase'] = 'sending'
    save_state(state)
    # An interrupted write or a replay may only reconcile this exact ID and time.
    if common.persist('schedule: authorized') is False:
        tg.send('Не удалось сохранить разрешение. Расписание не отправлено.')
        return
    try:
        matches = youtube_schedule.schedule(intent['video_id'], intent['publish_at'])
    except youtube_schedule.IncompleteVideoStatus as error:
        intent['phase'] = 'draft'
        save_state(state)
        common.persist('schedule: preflight rejected')
        tg.send(str(error) + '. Расписание не отправлено. Проверьте настройки в Studio.')
        return
    except Exception:
        matches = False
    if matches:
        _complete_schedule(state, job, intent)
    else:
        _reconcile_schedule(state, job)


def on_callback(cb, cfg, state):
    if not _authorized({'callback_query': cb}):
        return
    if state.get('control', {}).get('stop_pending') or state.get('control', {}).get('stopped'):
        tg.answer_callback(cb.get('id'))
        return
    callback_id = str(cb.get('id') or '')
    if not callback_id:
        return
    processed = state.setdefault('processed_callbacks', [])
    if callback_id in processed:
        log('Повторный Telegram callback пропущен')
        tg.answer_callback(callback_id)
        return
    # An acknowledgement confirms receipt only. Keep the durable guard before actions.
    try:
        tg.answer_callback(callback_id)
    except Exception as exc:
        log('Ошибка подтверждения Telegram:', type(exc).__name__)
    parts = (cb.get('data') or '').split(':')
    proposal = state.get('proposal')
    if (len(parts) == 3 and parts[0] == 'toggle' and proposal and proposal.get('id') == parts[1]
            and re.fullmatch(r'[0-9]{1,3}', parts[2])):
        index = int(parts[2])
        if index < len(proposal['topics']) and index not in proposal.get('resolved', []):
            # This action has no external side effect apart from its UI. Save the
            # cursor, callback guard and new selection in a single snapshot.
            selected = set(proposal.get('selected', [])) ^ {index}
            proposal['selected'] = sorted(selected)
            state['processed_callbacks'] = (processed + [callback_id])[-500:]
            save_state(state)
            common.persist('topics: selection changed')
            try:
                tg.call('editMessageReplyMarkup', chat_id=cb['message']['chat']['id'],
                        message_id=cb['message']['message_id'],
                        reply_markup=json.dumps({'inline_keyboard': send_topics._proposal_buttons(proposal)}))
            except Exception as error:
                log('Не удалось обновить клавиатуру тем:', type(error).__name__)
            return True
    # Durable at-most-once guard: record the callback before any state transition or
    # external side effect. If processing is interrupted, the user can press the button again.
    processed.append(callback_id)
    state['processed_callbacks'] = processed[-500:]
    save_state(state)
    common.persist('telegram: callback accepted')
    if len(parts) < 2:
        return
    act, ref = parts[0], parts[1]
    if act in ('toggle', 'queue', 'skip', 'defer', 'reject'):
        if not proposal or proposal.get('id') != ref:
            tg.send('Эта кнопка выбора тем устарела.')
            return
        selected = sorted(set(proposal.get('selected', [])))
        resolved = set(proposal.get('resolved', []))
        if act == 'toggle':
            tg.send('Не удалось определить тему или она уже обработана.')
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
        label = 'Shorts' if kind == 'short' else 'Длинное видео'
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
        tg.send(label + '. В очередь добавлено роликов: %d. Каждая тема получит статус «Использовано» при фактическом старте своего задания. Генерация строго последовательная.' % count)
        _start_next(state)
        return

    job = state.get('current')
    if not job or job.get('id') != ref:
        tg.send('Эта кнопка устарела: активная задача уже изменилась.')
        return
    if act == 'recover':
        _recover_visuals(cfg, state, job, parts[2:])
        return
    if act in ('approve_script', 'approve_basic', 'edit_script') and parts[2:] != [str(job.get('script_revision', 1))]:
        tg.send('Кнопка относится к старой версии. Запросите актуальную через /script.')
        return
    if act in ('quieter', 'louder', 'replace_music', 'no_music', 'accept_mix'):
        _change_mix(state, job, act, parts)
        return
    if act in ('sconfirm', 'scancel'):
        intent = job.get('schedule_intent') or {}
        if (not intent or intent.get('video_id') != job.get('video_id')
                or parts[2:] != [intent.get('video_id'), intent.get('nonce')]):
            tg.send('Кнопка относится к другому видео или расписанию.')
            return
        if act == 'scancel':
            if intent.get('phase') == 'draft':
                job.pop('schedule_intent')
                save_state(state)
                common.persist('schedule: cancelled locally')
                tg.send('Намерение отменено.')
            else:
                tg.send('Запрос уже отправлен. Проверьте расписание через /schedule_status или Studio.')
            return
        _confirm_schedule(state, job, intent)
        return
    if act == 'schedule_help' and parts[2:] == [job.get('video_id')] and _can_schedule(state, job):
        tg.send(f"Введите /schedule и дату ISO 8601 для {job['video_id']}, "
                'например /schedule 2027-01-05T18:30:00+07:00.')
        return
    if act == 'claims_ok' and job.get('status') == 'await_ready' and job.get('kind') in ('short', 'long'):
        if (not job.get('video_id') or parts[2:] != [job['video_id']]
                or (job['kind'] == 'short' and job.get('mix_run')
                    and (not job.get('approve_mix') or job['approve_mix'] != job.get('mix_hash')))
                or (job['kind'] == 'short' and not job.get('mix_run')
                    and job.get('voice_only_for') != job['video_id'])):
            return
        job['claims_for'] = job['video_id']
        save_state(state)
        common.persist('music: owner reviewed claims')
        buttons = [[{'text': 'Опубликовать', 'callback_data': 'publish:' + ref + ':' + job['video_id']}],
                   [{'text': 'Оставить приватным', 'callback_data': 'keep_private:' + ref}]]
        if _can_schedule(state, job):
            buttons.insert(1, [{'text': 'Запланировать', 'callback_data': 'schedule_help:' + ref + ':' + job['video_id']}])
        tg.send('Проверка отмечена. Публикация требует отдельного решения.', buttons)
        return
    if act == 'voice_only' and not job.get('mix_run') and job.get('kind') == 'short' and job.get('status') == 'await_ready':
        if not job.get('video_id') or parts[2:] != [job['video_id']]:
            tg.send('Решение относится к другому видео.')
            return
        job['voice_only_for'] = job['video_id']
        save_state(state)
        common.persist('music: voice-only decision')
        tg.send('Проверьте права и отсутствие претензий в Studio. Публикация требует отдельного решения.',
                [[{'text': 'Проверено, претензий нет', 'callback_data': 'claims_ok:' + job['id'] + ':' + job['video_id']}],
                 [{'text': 'Оставить приватным', 'callback_data': 'keep_private:' + job['id']}]])
        return
    if act == 'finish_edit' and job.get('status') == 'await_script_edit':
        if not job.get('edit_token') or parts[2:] != [job['edit_token']]:
            tg.send('Завершите редакцию кнопкой последней части или командой /done.')
            return
        _clear_inline_buttons(cb)
        text = NL.join(job.get('edit_parts') or []).strip()
        if not text:
            tg.send('Сначала отправьте текст редакции.')
            return
        _accept_edit(text, cfg, state, job)
    elif act in ('approve_script', 'approve_basic') and job.get('status') == 'await_script_approval':
        if act == 'approve_basic' and job.get('kind') != 'short':
            return
        if job.get('manual_script'):
            tg.send('Сначала исправьте черновик через «Редакция» и пройдите проверку сценария.')
            return
        if smart.enabled(cfg) and not smart.reviewed(job):
            job['script_revision'] = job.get('script_revision',1)+1
            _queue_editor(job)
            save_state(state)
            common.persist('script: require current review')
            tg.send('Проверяю эту версию перед согласованием. Дождитесь нового сценария.')
            return
        if job.get('hook_edit_revision') == job.get('script_revision', 1):
            tg.send('Сначала отредактируйте сценарий, чтобы исправить время второго хука.')
            return
        job.pop('hook_edit_revision', None)
        if act == 'approve_basic':
            job['visual_recovery'] = True
        else:
            job.pop('visual_recovery', None)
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
        if job.get('schedule_intent'):
            tg.send('Сначала отмените черновик расписания или проверьте отправленный запрос через /schedule_status.')
            return
        if act == 'publish':
            if not job.get('video_id'):
                tg.send('Нет идентификатора приватного видео. Публикация заблокирована.')
                return
            if job.get('kind') not in ('short', 'long'):
                tg.send('Неизвестен формат старого задания. Оставьте видео приватным и проверьте его в Studio.')
                return
            if job.get('kind') == 'short' and job.get('mix_run'):
                if not job.get('approve_mix') or job['approve_mix'] != job.get('mix_hash'):
                    tg.send('Версия звука не подтверждена. Публикация заблокирована.')
                    return
                if job.get('claims_for') != job['video_id'] or parts[2:] != [job['video_id']]:
                    tg.send('Вручную проверьте права и отсутствие претензий Content ID в YouTube Studio.',
                            [[{'text': 'Проверено, претензий нет', 'callback_data': 'claims_ok:' + ref + ':' + job['video_id']}],
                             [{'text': 'Оставить приватным', 'callback_data': 'keep_private:' + ref}]])
                    return
            elif job.get('kind') == 'short' and (job.get('voice_only_for') != job['video_id'] or job.get('claims_for') != job['video_id'] or parts[2:] != [job['video_id']]):
                tg.send('Для Shorts нет подтверждённой музыкальной дорожки. Видео остаётся приватным.',
                        [[{'text': 'Без музыки', 'callback_data': 'voice_only:' + ref + ':' + job['video_id']}],
                         [{'text': 'Оставить приватным', 'callback_data': 'keep_private:' + ref}]])
                return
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
        _finish_publication(state, job, decision)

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
    job = state.get('current') or {}
    if job.get('editor_key'):
        marker = art_bridge.cancellation(job['id'], job['editor_key'])
        state.setdefault('art_cancellations',{})[art_bridge.digest(marker)] = marker
    if job.get('draft') and (job.get('art_request') or
            job.get('worker_mode') == 'voice' and art_bridge.enabled(load_config())):
        marker = art_bridge.cancellation(job['id'], art_bridge.draft_id(job))
        state.setdefault('art_cancellations',{})[art_bridge.digest(marker)] = marker
    if control.get('dispatch_uncertain') and not state.get('worker'):
        control['stopped'] = True
        control['stop_pending'] = True
        save_state(state)
        common.persist('control: stopped while dispatch uncertain')
        tg.send('Остановка зафиксирована, но задание с неопределённым запуском сохранено. Сначала проверьте GitHub Actions. Используйте /adopt_worker RUN_ID или /confirm_no_worker; иначе безопасно очистить состояние нельзя.')
        return
    control['stopped'] = True
    control['stopped_at'] = time.time()
    control['queue_active'] = False
    control['queue_finished_notified'] = False
    if _dispatch:
        control['stop_pending'] = True
        save_state(state)
        common.persist('control: stop during dispatch')
        tg.send('Остановка сохранена. Запрошу отмену после подтверждения номера запуска.')
        return
    worker = state.get('worker')
    if worker:
        # API cancellation is asynchronous. Keep worker/current until Actions confirms completion.
        control['stop_pending'] = True
        save_state(state)
        common.persist('control: stop requested')
        try:
            cancelled = common.cancel_worker(worker.get('run_id'))
        except Exception:
            cancelled = False
        tg.send('Запрошена остановка worker. GitHub Actions ещё должен подтвердить завершение; до этого текущая задача и run_id сохраняются, новый worker не запускается. Уже загруженные видео не удаляются. После подтверждения остановки можно нажать «Рестарт». ' +
                 ('Запрос отмены принят API.' if cancelled else 'Не удалось подтвердить запрос отмены; coordinator продолжит отслеживать worker.'))
        return
    intent = ((state.get('current') or {}).get('schedule_intent') or {})
    _archive_active_work(state, 'stopped_by_user')
    control.pop('stop_pending', None)
    control['stopped'] = False
    control['queue_active'] = False
    control['queue_finished_notified'] = False
    save_state(state)
    common.persist('control: stopped and reset')
    if intent.get('phase') == 'sending':
        tg.send(f"Остановка выполнена. Попытка для {intent['video_id']} сохранена в архиве. "
                'Проверьте и при необходимости измените расписание в YouTube Studio.')
    else:
        tg.send('Остановка выполнена. Текущая задача и очередь сброшены; загруженные видео сохранены приватными. Для нового задания выберите «▶ Шортс сейчас» или «▶ Длинное видео сейчас».')



def _restart(state, cfg):
    if _dispatch:
        tg.send('Ожидаю подтверждение запуска. Повтор не отправлен.')
        return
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

    control['stopped'] = False
    control.pop('resume_pending', None)
    control.pop('stop_pending', None)
    control.pop('restart_pending', None)
    control.pop('dispatch_uncertain', None)
    control['restarted_at'] = time.time()

    job = state.get('current')
    if job:
        status = job.get('status')
        if status == 'art_stopped':
            _stop(state)
            return
        if status == 'await_art':
            ref = job.get('art_request') or {}
            # Only the operator's explicit restart migrates a saved v5 Shorts order.
            # Do not silently regenerate material on a poll deployment.
            if (job.get('kind') == 'short' and cfg.get('codex_smart') is True
                    and ref.get('motion_version') == 5 and not job.get('art_receipt')
                    and not job.get('art_epoch')):
                job['art_replan_v6'] = True
            for key in ('art_wait', 'art_retry_paused', 'art_retry_after', 'art_transient_attempts', 'bridge_code'):
                job.pop(key, None)
            save_state(state)
            common.persist('art: operator recheck')
            tg.send('Пересчитаю только визуальный план по новому стандарту. Сценарий и озвучка сохранены.'
                    if job.get('art_replan_v6') else 'Проверю существующий заказ. Озвучка и привязка сохранены.')
            return
        if status == 'failed':
            mode = job.get('worker_mode')
            if (mode == 'voice' and job.get('kind') == 'short' and job.get('draft')
                    and job.get('failed_stage') == 'validate_voice_duration'
                    and re.match(r"^(?:RuntimeError\(['\"])?Второй хук начинается на \d+\.\d сек\., "
                                 r"а должен начинаться на 24–36 сек\.", str(job.get('error', '')))):
                revision = int(job.get('script_revision', 1)) + 1
                job.update(status='await_script_approval', script_revision=revision,
                           hook_edit_revision=revision)
                for key in ('voice_artifact_run_id', 'mix_run', 'approve_mix', 'claims_for',
                            'error', 'last_worker_conclusion', 'failed_stage', 'failure_traceback'):
                    job.pop(key, None)
                save_state(state)
                common.persist('script: hook timing requires edit')
                tg.send('Второй хук вышел за 24–36 секунд. Отредактируйте сохранённый сценарий '
                        'и нацельтесь на 28–32 секунды, затем согласуйте новую редакцию.')
                _send_script(job)
                return
            if mode == 'render' and job.get('failed_stage') in ('restore_mix', 'mix_preview') and job.get('mix_run'):
                job.pop('approve_mix', None)
                job['status'] = 'await_mix'
                save_state(state)
                common.persist('mix: retry requires review')
                tg.send('Проверьте /preview. Если срок хранения истёк, повторная загрузка заблокирована.')
                return
            if mode == 'render' and (job.get('video_id') or job.get('failed_stage') not in {
                    'restore_voice_artifact', 'restore_private_art', 'render_remotion_visuals', 'verify_object_motion',
                    'search_video_assets', 'download_video_assets',
                    'render_scene_segments', 'concatenate_scene_segments', 'prepare_kinetic_subtitles',
                    'encode_final_video', 'verify_final_video', 'encode_telegram_preview'}):
                if not job.get('video_id') and _recover_upload_from_youtube(state, job, {'mode': mode}, 'Рестарт'):
                    return
                tg.send('Повторная сборка заблокирована. Проверьте приватные загрузки в YouTube Studio.')
                return
            if (mode == 'render' and job.get('failed_stage') in ('restore_private_art', 'search_video_assets')
                    and job.get('draft') and job.get('art_receipt')
                    and art_bridge.pointer_ok(job.get('art_request'), job['id'],
                                              art_bridge.draft_id(job), job.get('voice_artifact_run_id'))):
                # Recheck an old receipt before dispatch: the pinned files may be
                # truncated or violate the renderer's no-repeat rule.
                for key in ('art_receipt', 'picture_run', 'error', 'failed_stage',
                            'failure_traceback', 'last_worker_conclusion', 'bridge_code', 'art_wait_warning'):
                    job.pop(key, None)
                job['status'] = 'await_art'
                save_state(state)
                common.persist('art: recheck failed restore')
                tg.send('Озвучка и сценарий сохранены. Повторно проверяю файлы иллюстраций; '
                        'сборка начнётся только после проверки каталога.')
                return
            if mode == 'render' and job.get('failed_stage') == 'restore_voice_artifact':
                mode = 'voice'
                job.pop('voice_artifact_run_id', None)
                job.pop('failed_stage', None)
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
        elif job.get('status') == 'await_editor':
            tg.send('Проверка ChatGPT в очереди. Повторно сценарий не генерирую.')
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
                    attempts = values.get('attempts', values.get('requests', 0))
                    cost = ''
                    if model.startswith('cloudflare/'):
                        unknown = max(0, attempts - values.get('priced_requests', 0))
                        cost = ' · ≈%.2f Neurons' % (values.get('neuron_micros', 0) / 1e6)
                        if unknown:
                            cost += ' · без данных: %d' % unknown
                    lines.append('  %s: %s токенов / %s попыток%s' %
                                 (model, format(int(values.get('total_tokens', 0)), ','), attempts, cost))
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


def _edit_scene(job, text, cfg, state):
    import editorial
    parts = text.split(maxsplit=2)
    if not job or job.get('status') != 'await_script_approval' or state.get('worker'):
        tg.send('Редакция доступна только до согласования сценария.')
        return
    if job.get('manual_script'):
        tg.send('Для этого черновика нужна редакция полного текста через кнопку «Редакция».')
        return
    draft = json.loads(json.dumps(job['draft']))
    scenes = editorial.scenes(draft)
    if (len(parts) != 3 or not parts[1].isascii() or not parts[1].isdigit()
            or len(parts[1]) > 3 or not 1 <= int(parts[1]) <= len(scenes) or len(parts[2]) > 1500):
        tg.send('Формат /scene 2 новый текст сцены')
        return
    index = int(parts[1]) - 1
    scenes[index]['narration'] = parts[2]
    for key in ('storyboard', 'art_direction', 'mechanism', 'semantic_motion'):
        scenes[index].pop(key, None)
    if index == 0:
        draft.pop('opening_options', None)
    if not pipeline._script_roles_ok(scenes):
        tg.send('Проверьте хуки, вопрос и призыв к действию.')
        return
    if job.get('kind') == 'short':
        errors = pipeline._edited_script_validation_errors(draft, cfg['short'], cfg.get('tts_rate'))
        if errors:
            tg.send(NL.join(errors))
            return
    context = pipeline.news_context(job['topic'])
    if job['topic'].get('kind') == 'news':
        evidence = {'scenes': scenes}
        pipeline._record_opening_evidence(evidence, job['topic'], context)
        draft['opening_evidence'] = evidence['opening_evidence']
    draft['review_notes'] = editorial.review(draft, job['topic'], context, cfg)
    job.update(draft=draft, fact_notes=editorial.fact_notes(draft), script_revision=job.get('script_revision', 1)+1)
    for key in ('voice_artifact_run_id', 'approve_mix', 'mix_run', 'claims_for',
                'art_request','art_receipt','art_epoch'):
        job.pop(key, None)
    if smart.enabled(cfg):
        _queue_editor(job)
        save_state(state)
        common.persist('script: scene awaiting ChatGPT')
        tg.send('Сцена сохранена. Жду проверку новой редакции.')
        return
    save_state(state)
    common.persist('script: scene edited')
    _send_script(job)


def _plan(state, now, weekly):
    import datetime
    today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
    start = today - datetime.timedelta(days=today.weekday() if weekly else 0)
    rows = ['План UTC']
    counts = {}
    for item in state.get('completed', []):
        when = datetime.datetime.fromtimestamp(item.get('completed_at') or 0, datetime.timezone.utc).date()
        key = (when, item.get('kind'))
        counts[key] = counts.get(key, 0) + 1
    longs = 0
    for i in range(7 if weekly else 1):
        day = start + datetime.timedelta(days=i)
        longs += counts.get((day, 'long'), 0)
        rows.append(f"{day} · Shorts {counts.get((day, 'short'), 0)}/3 · Long {counts.get((day, 'long'), 0)}")
    if weekly:
        rows.append(f'Long за неделю {longs}/2. Дни не назначены.')
    return NL.join(rows)
def _topic_busy(state):
    return any(state.get(key) for key in ('current', 'queue', 'proposal', 'worker'))


def _request_topics(kind, state, scheduled=False, query=None, *, schedule_request=None):
    if state.get('control', {}).get('stopped') or any(state.get(k) for k in ('current', 'queue', 'worker')):
        if not scheduled:
            tg.send('Есть незавершённое задание. Формат сохранён. Проверьте /status. Для сброса всей очереди нажмите «Стоп».')
        return
    pending = state.get('proposal') or state.get('topic_request')
    if pending and (scheduled or (pending.get('kind') == kind and not query)):
        if not scheduled:
            if state.get('proposal'):
                send_topics.send_proposal(state['proposal'])
            else:
                tg.send('Подбор тем уже идёт.')
        return
    # A new request ID invalidates both stale inline buttons and late subprocess results.
    if not scheduled:
        _progress(state, 'Команда получена. Подбираю темы для ' + ('Shorts.' if kind == 'short' else 'длинного видео.'), replace=True)
    state['proposal'] = None
    state['topic_request'] = {'id': uuid.uuid4().hex[:12], 'kind': kind,
                              'blocked': send_topics.blocked_topics(state), 'query': query}
    if schedule_request is not None:
        cfg, slot, now = schedule_request
        state['topic_request']['slot'] = slot.key
        send_topics.record_scheduled_slot(cfg, state, slot, now)
    elif scheduled:
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        if state.get('scheduled_offers', {}).get('date') != today:
            state['scheduled_offers'] = {'date': today, 'formats': []}
        state['scheduled_offers']['formats'].append(kind)
    save_state(state)
    common.persist('topics: request accepted')


def _schedule_topics(cfg, state, now=None):
    now = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    # Avoid asking the scheduler while an existing request or job owns the queue.
    if state.get('topic_request') or _topic_busy(state) or state.get('control', {}).get('stopped'):
        return
    slot = send_topics.scheduled_slot(cfg, state, now)
    if slot:
        _request_topics(slot.kind, state, scheduled=True, schedule_request=(cfg, slot, now))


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
                error = None
                try:
                    result = task.result()
                    if result.get('id') == request['id'] and isinstance(result.get('error'), str):
                        error = result['error']
                    topics = result['topics']
                    valid = result['id'] == request['id'] and send_topics._topics_ok(topics)
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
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
                        messages = {
                            'not_five': 'Не удалось собрать пять новых тем без повторов.',
                            'truncated': 'ИИ не успел вернуть полный список или проверку дублей.',
                            'ai_unavailable': 'Бесплатный ИИ недоступен или исчерпал лимит.',
                            'failed': 'Во время подбора произошла ошибка.',
                        }
                        code = error if error in messages else 'failed'
                        log('Topic selection:', code)
                        tg.send(messages[code] + ' Попробуйте запросить темы позже.')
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
    if not _authorized({'message': msg}):
        return
    text = (msg.get('text') or '').strip()
    job = state.get('current')
    if text == '/start' or text == '/menu':
        _progress(state, '/topic /longtopic /scene /shot /day /week /queue /history /buffer /usage /status /recovery /preview — управление выпусками. Выберите формат ролика или используйте «Стоп»/«Рестарт».', menu=True, replace=True)
    elif text.split()[:1] == ['/schedule']:
        _schedule_command(state, job, text.partition(' ')[2].strip())
    elif text == '/recovery':
        if job and job.get('kind') == 'short' and job.get('status') == 'await_art':
            _recovery_notice(state, job, 'Собрать с программной графикой и субтитрами? Озвучка сохранится.')
        else:
            tg.send('Резервный режим можно выбрать при согласовании Shorts или во время ожидания графики.')
    elif text == '/schedule_status':
        _reconcile_schedule(state, job)
    elif text.split()[:1] in (['/topic'], ['/longtopic']):
        query = text.partition(' ')[2].strip()
        if not 3 <= len(query) <= 240 or not query.isprintable():
            tg.send('Введите тему или ссылку из ленты после /topic или /longtopic (3–240 символов).')
            return
        if state.get('control', {}).get('stopped') or state.get('worker'):
            tg.send('Подбор тем сейчас недоступен.')
            return
        _request_topics('long' if text.startswith('/longtopic') else 'short', state, query=query)
    elif text in (BTN_SHORT, BTN_LONG) or text in ('/short', '/long'):
        if state.get('control', {}).get('stopped'):
            tg.send('Система остановлена. Сначала нажмите «Рестарт».')
            return
        kind = 'short' if text == BTN_SHORT or text == '/short' else 'long'
        _request_topics(kind, state)
    elif text == BTN_STOP or text == '/stop':
        _stop(state)
    elif text == BTN_RESTART or text == '/restart':
        _restart(state, cfg)
    elif text == '/shot' and job and job.get('status') == 'failed' and job.get('repair_shots'):
        if not _repair_art(state, job, job['repair_shots']):
            tg.send('Повторная замена недоступна. Проверьте /status.')
    elif text == '/shot' and job and job.get('status') == 'await_mix' and job.get('art_receipt'):
        lines = ['Для замены отправьте /shot N. Время в секундах.']
        start = 0.
        for n, row in enumerate(job.get('assets') or [], 1):
            end = start + float(row.get('duration', 0))
            lines.append(f"{n} · {start:.2f}–{end:.2f} · {row.get('motion', '')}")
            start = end
        tg.send(NL.join(lines))
    elif text.split()[:1] == ['/shot']:
        number = re.fullmatch(r'/shot +([1-9][0-9]{0,2})', text)
        if (not number or not job or job.get('status') != 'await_mix'
                or int(number[1]) > len(job.get('assets') or [])
                or not _repair_art(state, job, [int(number[1])])):
            tg.send('Укажите номер плана из текущего превью Shorts до загрузки. Допустимо до 8 правок.')
    elif text.split()[:1] == ['/scene']:
        _edit_scene(job, text, cfg, state)
    elif text == '/script' and job and job.get('status') == 'await_editor':
        tg.send('Сценарий ожидает проверки ChatGPT. Показать непроверенную версию для согласования пока нельзя.')
    elif text == '/script' and job and job.get('status') == 'await_script_approval':
        try:
            _send_script(job)
        except Exception as e:
            tg.send('Не удалось повторно отправить сценарий: ' + str(e)[:500])
    elif text == '/preview' and job and job.get('status') == 'await_mix':
        result, folder = common.download_worker_artifact(job['mix_run'])
        try:
            if result.get('job_id') == job['id'] and result['meta']['mix_hash'] == job['mix_hash']:
                _mix_panel(job, folder / 'preview.mp4')
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    elif text == '/preview' and job and job.get('status') == 'await_ready' and not job.get('artifact_run_id'):
        tg.send('Превью уже отправлено в Telegram. Временный artifact очищен после успешной передачи; откройте предыдущее сообщение с видео.')
    elif text == '/preview' and job and job.get('status') == 'await_ready' and job.get('artifact_run_id'):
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
    elif text.split()[:1] == ['/adopt_worker']:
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
                    if not common.matches_worker_run(run_id, job.get('dispatch_request_id')):
                        tg.send('Не удалось подтвердить соответствие запуска заданию. Привязка отменена.')
                        return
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
                    if state['control'].get('stop_pending'):
                        if status != 'completed':
                            _stop(state)
                        return
                    tg.send('Запуск worker привязан к заданию. Дальше coordinator будет отслеживать его статус. Run ID: ' + str(run_id))
                except Exception as e:
                    tg.send('Не удалось проверить указанный run_id: ' + str(e)[:700])
    elif text == '/confirm_no_worker':
        uncertain = state.get('control', {}).get('dispatch_uncertain')
        if not uncertain or not state.get('current') or state['current'].get('status') != 'dispatch_uncertain':
            tg.send('Нет задания с неопределённым запуском.')
        else:
            # This is an explicit user assertion after checking Actions; only then may the queue unblock.
            _archive_active_work(state, 'dispatch_confirmed_not_started')
            state.setdefault('control', {}).pop('dispatch_uncertain', None)
            state['control'].pop('stop_pending', None)
            state['control']['stopped'] = True
            state['control']['queue_active'] = False
            save_state(state)
            common.persist('recovery: user confirmed no worker run')
            tg.send('Подтверждение принято. Неопределённое задание архивировано без статуса «Использовано». Система остаётся остановленной; нажмите «Рестарт» для нового чистого цикла.')
    elif text.split()[:1] == ['/buffer']:
        option = text.split()[1:]
        if option in ([], ['7'], ['14']):
            tg.send(format_buffer(state, int(option[0]) if option else 7))
        else:
            tg.send('Используйте /buffer 7 или /buffer 14.')
    elif text in ('/queue', '/history', '/day', '/week'):
        if text == '/history':
            titles = [str(x) for x in state.get('history', [])[-15:]]
            heading = 'Последние темы'
        else:
            jobs = ([job] if job else []) + state.get('queue', [])
            titles = [str(x.get('topic', {}).get('title', '—')) for x in jobs[:15]]
            heading = 'Текущий ролик и очередь' if text == '/queue' else _plan(state, time.time(), text == '/week')
        tg.send(heading + NL + (NL.join('%d. %s' % (i, title[:150]) for i, title in enumerate(titles, 1)) or 'Пока пусто'))
    elif text == '/usage':
        tg.send(_usage_report() + NL + 'Plus за 5 часов и неделю — нет данных.')
    elif text == '/status':
        _refresh_progress(state, cfg, requested=True)
    elif text == '/skip':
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
        job.pop('edit_rejected', None)
        job['status'] = 'await_script_approval'
        save_state(state)
        common.persist('script: edit cancelled')
        _send_script(job)
    elif job and job.get('status') == 'await_script_edit' and text == '/done':
        _accept_edit(NL.join(job.get('edit_parts') or []).strip(), cfg, state, job)
    elif job and job.get('status') == 'await_script_edit' and text:
        parts = [] if job.get('edit_rejected') else job.setdefault('edit_parts', [])
        if len(NL.join(parts + [text])) > 30000:
            tg.send('Превышен лимит 30 000 символов. Отправьте /cancel_edit и начните редакцию заново короче.')
        else:
            parts.append(text)
            job['edit_parts'] = parts
            job.pop('edit_rejected', None)
            job['edit_token'] = uuid.uuid4().hex[:12]
            save_state(state)
            common.persist('script: edit part received')
            tg.send('Часть редакции принята (№%d, всего %d символов). Конец: «%s». Отправьте следующую часть или завершите редакцию:' %
                     (len(parts), len(NL.join(parts)), text[-60:]),
                     [[{'text': 'Завершить редакцию', 'callback_data': 'finish_edit:' + job['id'] + ':' + job['edit_token']} ]])
    elif text == '/reset':
        tg.send('Автоматический сброс отключён, чтобы не потерять очередь и данные восстановления. Используйте /status, /stop или /skip.')


def handle(update, cfg, state):
    try:
        if 'callback_query' in update:
            return on_callback(update['callback_query'], cfg, state)
        elif 'message' in update:
            on_message(update['message'], cfg, state)
    except Exception:
        log(traceback.format_exc())
        try:
            tg.send('Внутренняя ошибка обработки команды. Состояние сохранено; подробности находятся в Actions → poll logs.')
        except Exception:
            pass


def consume_update(update, cfg, state, received=None):
    # Record the cursor before dispatch so a persisted command cannot run twice.
    number = update.get('update_id')
    if type(number) is not int or number < state.get('tg_offset', 0):
        return
    trace = observability.start_update(received)
    try:
        observability.emit('telegram_update')
        state['tg_offset'] = number + 1
        if handle(update, cfg, state) is not True:
            save_state(state)
            common.persist('state: telegram update')
    finally:
        observability.end_update(trace)


def _read_updates(offset, timeout):
    updates = tg.get_updates(offset, timeout)
    return updates, time.monotonic()


def main():
    global _poll_revision
    _poll_revision = os.environ.get('GITHUB_SHA') if common.in_ci() else None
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

    if _progress(state, '/status — состояние. «Стоп» сбрасывает текущий цикл; «Рестарт» возобновляет сохранённое задание после ошибки.', menu=True):
        save_state(state)
        common.persist('telegram: menu registered')
    topic_task = None
    editor_task = None
    art_task = None
    art_cancel_task = None
    art_pool = ThreadPoolExecutor(max_workers=1)
    cancel_pool = ThreadPoolExecutor(max_workers=1)
    telegram_pool = ThreadPoolExecutor(max_workers=1)
    status_pool = ThreadPoolExecutor(max_workers=1)
    read_task = status_task = None
    read_after = status_after = 0
    next_fingerprint = 0
    try:
        while True:
            cfg = load_config()
            _schedule_topics(cfg, state)
            topic_task = _tick_topics(cfg, state, topic_task)
            now = time.monotonic()
            if read_task is None and now >= read_after:
                timeout = (2 if topic_task or _dispatch else LONG_POLL_SECONDS) if loop else 0
                read_task = telegram_pool.submit(_read_updates, state.get('tg_offset', 0), timeout)
            pending = [task[1] for task in (art_task, editor_task, art_cancel_task, _dispatch, status_task)
                       if task and task[1] is not None]
            if read_task is not None:
                pending.append(read_task)
            if pending:
                wait(pending, timeout=1 if loop else None, return_when=FIRST_COMPLETED)
            else:
                time.sleep(min(max(0, read_after - now), 1))
            if read_task is not None and read_task.done():
                try:
                    updates, received = read_task.result()
                    failures = 0
                except Exception as error:
                    failures += 1
                    delay = min(5 * failures, 60)
                    observability.emit('telegram_read_retry', reason=type(error).__name__,
                                       attempt=failures, next_seconds=delay)
                    if not loop or failures >= 20:
                        raise
                    read_after = time.monotonic() + delay
                else:
                    for update in updates:
                        consume_update(update, cfg, state, received)
                finally:
                    read_task = None
            try:
                if _dispatch:
                    _tick_dispatch(state)
                elif not loop:
                    _worker_finished(state)
                else:
                    run_id = (state.get('worker') or {}).get('run_id')
                    if status_task and status_task[1].done():
                        previous, result = status_task
                        status_task = None
                        if previous == run_id:
                            _worker_finished(state, result)
                        run_id = (state.get('worker') or {}).get('run_id')
                    if run_id and status_task is None and time.monotonic() >= status_after:
                        status_task = run_id, status_pool.submit(common.worker_status, run_id)
                        status_after = time.monotonic() + LONG_POLL_SECONDS
                art_cancel_task = _tick_art_cancellations(cfg, state, art_cancel_task, cancel_pool)
                editor_task = _tick_editor(cfg, state, editor_task, art_pool)
                art_task = _tick_art(cfg, state, art_task, art_pool)
                if not state.get('control', {}).get('stopped'):
                    _resume_current(state)
                    _notify_queue_finished(state)
            except Exception:
                log('Worker coordinator error:', traceback.format_exc())
            _refresh_progress(state, cfg)
            tg.retry_notice_cleanup()
            if not _dispatch and _reload_poll.is_set():
                log('Обновлён валидатор. Следующий poll проверит исходный ответ без доработки.')
                break
            if not loop or (time.time() >= deadline and not _dispatch):
                break
            if not _dispatch and time.time() - last_pull > 3600:
                last_pull = time.time()
                common.pull_latest()
            if not _dispatch and time.monotonic() >= next_fingerprint:
                next_fingerprint = time.monotonic() + LONG_POLL_SECONDS
                if common.code_fingerprint() != fingerprint:
                    log('Код обновился: завершаю цикл, следующий запуск возьмёт новую версию.')
                    break
    finally:
        art_pool.shutdown(wait=False, cancel_futures=True)
        cancel_pool.shutdown(wait=False, cancel_futures=True)
        telegram_pool.shutdown(wait=False, cancel_futures=True)
        status_pool.shutdown(wait=False, cancel_futures=True)
        if topic_task is not None:
            topic_task.close()
        if _dispatch:
            # One-shot mode or exceptional exit. Never drop an available ID.
            _dispatch_pool.shutdown(wait=True)
            _tick_dispatch(state)
    save_state(state)
    common.persist('state: poll exit')


if __name__ == '__main__':
    main()

