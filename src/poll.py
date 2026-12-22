# Telegram coordinator. Только этот процесс владеет state.json; worker возвращает результаты через artifacts.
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
import tg
import requests
import yt
from common import (BTN_LONG, BTN_SHORT, BTN_STOP, BTN_RESTART, NL, env,
                    load_config, load_state, log, save_state)

LONG_POLL_SECONDS = 25
ACTIVE_WORKER_STATES = ('worker_draft', 'worker_render')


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
    job['worker_mode'] = mode
    job['status'] = 'worker_draft' if mode == 'draft' else 'worker_render'
    job['updated'] = time.time()
    save_state(state)
    common.persist('job: worker queued')
    run_id = common.dispatch_worker(mode, job)
    state['worker'] = {'run_id': int(run_id), 'job_id': job['id'], 'mode': mode, 'started': time.time()}
    save_state(state)
    common.persist('job: worker dispatched')
    tg.send(('Готовлю сценарий' if mode == 'draft' else 'Сценарий утверждён. Начинаю сборку видео') +
            '. Задание №' + job['id'] + '.')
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
    elif status == 'queued_render':
        mode = 'render'
    else:
        return
    try:
        _start_worker(state, job, mode)
    except Exception:
        job['status'] = 'failed'
        job['error'] = traceback.format_exc()[-5000:]
        save_state(state)
        common.persist('worker: resume dispatch failed')
        tg.send('Не удалось восстановить этап %s: %s' % (mode, job['error'][-1000:]))

def _start_next(state):
    if state.get('control', {}).get('stopped') or state.get('worker') or state.get('current'):
        return
    if not state.get('queue'):
        return
    job = state['queue'].pop(0)
    state['current'] = job
    save_state(state)
    common.persist('queue: next job')
    try:
        _start_worker(state, job, 'draft')
    except Exception:
        job['status'] = 'failed'
        job['error'] = traceback.format_exc()[-5000:]
        save_state(state)
        common.persist('queue: dispatch failed')
        tg.send('Не удалось запустить генерацию сценария. Задание сохранено как ошибка:' + NL + job['error'][-1500:])


def _worker_finished(state):
    worker = state.get('worker')
    if not worker:
        return
    try:
        status, conclusion = common.worker_status(worker['run_id'])
    except Exception as e:
        log('Проверка worker:', repr(e))
        if '404' in str(e) or 'Not Found' in str(e):
            job = state.get('current')
            if job:
                job['status'] = 'failed'
                job['error'] = 'GitHub Actions run не найден: ' + str(worker.get('run_id'))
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
    if conclusion != 'success':
        try:
            _, failed_folder = common.download_worker_artifact(worker['run_id'])
            common.merge_worker_usage(failed_folder)
            shutil.rmtree(failed_folder, ignore_errors=True)
        except Exception as usage_error:
            log('Не удалось забрать usage из failed worker:', repr(usage_error))
        can_resume = state.get('control', {}).get('stopped') or state.get('control', {}).get('resume_pending')
        job['status'] = (('queued_draft' if mode == 'draft' else 'queued_render') if can_resume else 'failed')
        state.setdefault('control', {}).pop('resume_pending', None)
        job['last_worker_conclusion'] = conclusion
        job['error'] = 'Worker завершился: ' + str(conclusion)
        state['worker'] = None
        save_state(state)
        common.persist('worker: failed')
        if not state.get('control', {}).get('stopped'):
            tg.send('Сборка завершилась с ошибкой (' + str(conclusion) + '). Задание сохранено. После устранения причины нажмите «Рестарт».')
        return
    state.setdefault('control', {}).pop('resume_pending', None)
    try:
        result, folder = common.download_worker_artifact(worker['run_id'])
        common.merge_worker_usage(folder)
        if not result.get('ok'):
            raise RuntimeError(result.get('traceback') or result.get('error') or 'Worker вернул ошибку')
        if mode == 'draft':
            job.update(result['job'])
            job['status'] = 'await_script_approval'
            job['script_revision'] = int(job.get('script_revision', 0)) + 1
            job.pop('error', None)
            state['worker'] = None
            save_state(state)
            common.persist('script: generated')
            _send_script(job)
            shutil.rmtree(folder, ignore_errors=True)
        else:
            meta = result['meta']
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
            buttons = [[{'text': 'Проверено, готово к публикации → следующий ролик',
                         'callback_data': 'ready:' + job['id']}]]
            tg.send_video(preview, caption, buttons)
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
            for temporary_key in ('artifact_run_id', 'worker_mode', 'updated', 'edit_started',
                                  'edit_parts', 'error', 'last_worker_conclusion'):
                job.pop(temporary_key, None)
            save_state(state)
            common.persist('video: delivery complete')
    except Exception:
        details = traceback.format_exc()[-8000:]
        state['worker'] = None
        # После успешной загрузки видео не запускаем повторный рендер: он создал бы дубликат на YouTube.
        if job.get('status') not in ('await_script_approval', 'await_ready'):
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
    tg.answer_callback(cb['id'])
    parts = (cb.get('data') or '').split(':')
    if len(parts) < 2:
        return
    act, ref = parts[0], parts[1]
    proposal = state.get('proposal')
    if act in ('toggle', 'queue', 'skip'):
        if act == 'queue' and state.get('control', {}).get('stopped'):
            tg.send('Система остановлена. Нельзя добавлять задания до нажатия «Рестарт».')
            return
        if not proposal or proposal.get('id') != ref:
            tg.send('Эта кнопка выбора тем устарела.')
            return
        if act == 'toggle':
            try:
                idx = int(parts[2])
                if idx < 0 or idx >= len(proposal['topics']):
                    raise ValueError()
            except (IndexError, ValueError):
                tg.send('Не удалось определить тему.')
                return
            selected = proposal.setdefault('selected', [])
            if idx in selected:
                selected.remove(idx)
            else:
                selected.append(idx)
            buttons = [[{'text': ('☑ ' if i in selected else '☐ ') + str(i + 1) + '. ' + t['title'][:38],
                         'callback_data': 'toggle:%s:%d' % (ref, i)}]
                       for i, t in enumerate(proposal['topics'])]
            buttons += [[{'text': 'Создать выбранные ролики (' + str(len(selected)) + ')', 'callback_data': 'queue:' + ref}],
                        [{'text': 'Отменить выбор', 'callback_data': 'skip:' + ref}]]
            # Обновляем клавиатуру того же сообщения, без создания новых сообщений.
            try:
                tg.call('editMessageReplyMarkup', chat_id=cb['message']['chat']['id'],
                        message_id=cb['message']['message_id'], reply_markup=json.dumps({'inline_keyboard': buttons}))
            except Exception as e:
                log('Не удалось обновить клавиатуру тем:', repr(e))
            return
        if act == 'skip':
            _clear_inline_buttons(cb)
            state['proposal'] = None
            save_state(state)
            common.persist('topics: skipped')
            tg.send('Выбор тем отменён.')
            return
        selected = sorted(set(proposal.get('selected', [])))
        if not selected:
            tg.send('Сначала отметьте хотя бы одну тему.')
            return
        if state.get('current') or state.get('queue'):
            tg.send('Очередь уже занята. Новые задания не добавлены.')
            return
        _clear_inline_buttons(cb)
        kind = proposal['kind']
        for idx in selected:
            topic = proposal['topics'][idx]
            state['queue'].append({'id': uuid.uuid4().hex[:12], 'kind': kind, 'topic': topic,
                                   'status': 'queued_draft', 'created': time.time(), 'script_revision': 0})
        count = len(selected)
        state['proposal'] = None
        save_state(state)
        common.persist('queue: created')
        tg.send('В очередь добавлено роликов: %d. Генерация строго последовательная.' % count)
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
            _start_worker(state, job, 'render')
        except Exception:
            job['status'] = 'failed'
            job['error'] = traceback.format_exc()[-5000:]
            save_state(state)
            common.persist('worker: render dispatch failed')
            tg.send('Не удалось запустить сборку:' + NL + job['error'][-1200:])
    elif act == 'edit_script' and job.get('status') == 'await_script_approval':
        _clear_inline_buttons(cb)
        _begin_edit(job)
        save_state(state)
        common.persist('script: edit requested')
    elif act == 'ready' and job.get('status') == 'await_ready':
        _clear_inline_buttons(cb)
        job['status'] = 'ready_to_publish'
        job['ready_at'] = time.time()
        for temporary_key in ('worker_mode', 'updated', 'edit_started', 'edit_parts',
                              'artifact_run_id', 'error', 'last_worker_conclusion'):
            job.pop(temporary_key, None)
        state.setdefault('completed', []).append(job.copy())
        state['history'].append(job['topic']['title'])
        state['history'] = state['history'][-100:]
        state['current'] = None
        save_state(state)
        common.persist('job: ready to publish')
        tg.send('Ролик подтверждён как готовый к публикации. Он остаётся приватным — публикация выполняется отдельно в YouTube Studio. Перехожу к следующему заданию.')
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
            raise RuntimeError('HTTP %d' % response.status_code)
        body = response.json()
        if 'error' in body:
            raise RuntimeError(str(body['error']))
        checks.append(('Pixabay', True, 'API доступен'))
    except Exception as e:
        checks.append(('Pixabay', False, str(e)[:180]))
    return checks

def _stop(state):
    state.setdefault('control', {})['stopped'] = True
    state['control']['stopped_at'] = time.time()
    save_state(state)
    persisted = True
    try:
        common.persist('control: stopped')
    except Exception as e:
        persisted = False
        log('Не удалось подтвердить сохранение флага Stop:', repr(e))
    worker = state.get('worker')
    cancelled = common.cancel_worker(worker.get('run_id')) if worker else True
    message = 'Остановка принята. Новые задания заблокированы. '
    message += 'Активный worker отменяется.' if worker and cancelled else ('Не удалось подтвердить отмену worker; проверьте Actions.' if worker else 'Активного worker нет.')
    message += ' Флаг остановки сохранён.' if persisted else ' ВНИМАНИЕ: не удалось записать флаг остановки в Git; проверьте Actions → poll logs.'
    message += ' Для продолжения нажмите «Рестарт».'
    tg.send(message)


def _restart(state, cfg):
    state.setdefault('control', {})['stopped'] = False
    state['control']['restarted_at'] = time.time()
    if state.get('worker'):
        state['control']['resume_pending'] = True
    save_state(state)
    common.persist('control: restarted')
    checks = _health_check(cfg)
    report = NL.join(('OK' if ok else 'FAIL') + ' ' + name + ': ' + detail for name, ok, detail in checks)
    tg.send('Система разблокирована. Проверка доступности сервисов:' + NL + report + NL +
            'Очередь и незавершённая стадия сохранены; восстановление продолжается независимо от отдельных проверок.')
    if not state.get('worker'):
        job = state.get('current')
        if job and (job.get('status') in ('worker_draft', 'queued_draft') or
                    (job.get('status') == 'failed' and job.get('worker_mode', 'draft') == 'draft')):
            job['status'] = 'queued_draft'
            try:
                _start_worker(state, job, 'draft')
            except Exception as e:
                tg.send('Не удалось восстановить генерацию сценария: ' + str(e)[:1000])
        elif job and (job.get('status') in ('worker_render', 'queued_render') or
                      (job.get('status') == 'failed' and job.get('worker_mode') == 'render')):
            job['status'] = 'queued_render'
            try:
                _start_worker(state, job, 'render')
            except Exception as e:
                tg.send('Не удалось восстановить сборку видео: ' + str(e)[:1000])
        else:
            _start_next(state)


def on_message(msg, cfg, state):
    if str(msg.get('chat', {}).get('id')) != str(env('TELEGRAM_CHAT_ID')):
        return
    text = (msg.get('text') or '').strip()
    job = state.get('current')
    if text.startswith('/start') or text.startswith('/menu'):
        tg.send_menu('Панель управления включена. Выберите формат ролика или используйте «Стоп»/«Рестарт».')
    elif text == BTN_SHORT or text.startswith('/short'):
        if state.get('control', {}).get('stopped'):
            tg.send('Система остановлена. Сначала нажмите «Рестарт».')
        else:
            try:
                send_topics.offer_topics('short', cfg, state)
                save_state(state)
                common.persist('topics: short offered')
            except Exception:
                tg.send('Не удалось получить темы:' + NL + traceback.format_exc()[-1200:])
    elif text == BTN_LONG or text.startswith('/long'):
        if state.get('control', {}).get('stopped'):
            tg.send('Система остановлена. Сначала нажмите «Рестарт».')
        else:
            try:
                send_topics.offer_topics('long', cfg, state)
                save_state(state)
                common.persist('topics: long offered')
            except Exception:
                tg.send('Не удалось получить темы:' + NL + traceback.format_exc()[-1200:])
    elif text == BTN_STOP or text.startswith('/stop'):
        _stop(state)
    elif text == BTN_RESTART or text.startswith('/restart'):
        _restart(state, cfg)
    elif text.startswith('/script') and job and job.get('status') == 'await_script_approval':
        try:
            _send_script(job)
        except Exception as e:
            tg.send('Не удалось повторно отправить сценарий: ' + str(e)[:500])
    elif text.startswith('/preview') and job and job.get('status') == 'await_ready' and job.get('artifact_run_id'):
        try:
            result, folder = common.download_worker_artifact(job['artifact_run_id'])
            preview = folder / 'preview.mp4'
            if not preview.exists():
                raise RuntimeError('В сохранённом artifact нет preview.mp4')
            tg.send_video(preview, 'Повторная отправка превью: ' + str(job.get('title', 'ролик')) +
                          NL + yt.studio_url(job['video_id']),
                          [[{'text': 'Проверено, готово к публикации → следующий ролик',
                             'callback_data': 'ready:' + job['id']} ]])
            shutil.rmtree(folder, ignore_errors=True)
            for temporary_key in ('artifact_run_id', 'worker_mode', 'updated', 'edit_started',
                                  'edit_parts', 'error', 'last_worker_conclusion'):
                job.pop(temporary_key, None)
            save_state(state)
            common.persist('video: preview resent')
        except Exception as e:
            tg.send('Не удалось повторно отправить превью: ' + str(e)[:1000])
    elif text.startswith('/status'):
        worker = state.get('worker')
        tg.send('Система: ' + ('ОСТАНОВЛЕНА' if state.get('control', {}).get('stopped') else 'работает') + NL +
                'Текущий ролик: ' + (job.get('status') if job else 'нет') + NL +
                'Очередь: ' + str(len(state.get('queue', []))) + NL +
                'Worker: ' + (str(worker.get('run_id')) if worker else 'нет'))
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
    fingerprint = common.code_fingerprint()
    last_pull = time.time()
    failures = 0

    # Миграция старого одиночного current: не удаляем данные и не публикуем автоматически.
    old = state.get('current')
    if old and not state.get('worker') and old.get('status') in ('worker_draft', 'worker_render'):
        old['status'] = 'queued_draft' if old.get('status') == 'worker_draft' else 'queued_render'
        save_state(state)
        common.persist('recovery: orphaned worker state')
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
        buttons = [[{'text': '☐ %d. %s' % (i + 1, t['title'][:38]),
                      'callback_data': 'toggle:%s:%d' % (proposal['id'], i)}]
                   for i, t in enumerate(proposal['topics'])]
        buttons += [[{'text': 'Создать выбранные ролики', 'callback_data': 'queue:' + proposal['id']}],
                    [{'text': 'Отменить выбор', 'callback_data': 'skip:' + proposal['id']}]]
        tg.send('Восстановлен прежний список тем. Выберите темы для очереди:', buttons)
    elif old and old.get('status') == 'await_approval':
        old['status'] = 'await_ready'
        log('Миграция: старое await_approval переведено в await_ready; публикация не выполняется автоматически.')
        save_state(state)
        common.persist('migration: await_ready')
        if old.get('video_id'):
            tg.send('Найден ранее загруженный приватный ролик. Проверьте его в YouTube Studio: ' + yt.studio_url(old['video_id']),
                    [[{'text': 'Проверено, готово к публикации → следующий ролик', 'callback_data': 'ready:' + old['id']} ]])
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

    tg.send_menu('Бот запущен. /status — состояние, /stop — остановить, /restart — продолжить.')
    while True:
        cfg = load_config()
        if not state.get('control', {}).get('stopped'):
            kind = send_topics.scheduled_kind(cfg, state)
            if kind and not state.get('proposal'):
                try:
                    send_topics.run_scheduled(cfg, state, kind)
                    save_state(state)
                    common.persist('state: scheduled topics')
                except Exception:
                    log(traceback.format_exc())
        try:
            updates = tg.get_updates(state.get('tg_offset', 0), LONG_POLL_SECONDS if loop else 0)
            failures = 0
        except Exception as e:
            failures += 1
            log('Telegram getUpdates:', repr(e)[:300])
            if not loop or failures >= 20:
                raise
            time.sleep(min(5 * failures, 60))
            continue
        for update in updates:
            state['tg_offset'] = update['update_id'] + 1
            handle(update, cfg, state)
            save_state(state)
            common.persist('state: telegram update')
        try:
            _worker_finished(state)
            if not state.get('control', {}).get('stopped'):
                _resume_current(state)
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
    save_state(state)
    common.persist('state: poll exit')


if __name__ == '__main__':
    main()
