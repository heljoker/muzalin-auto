"""One Telegram status per chat. Never derive cleanup IDs from incoming messages."""
import time

STAGES = {
    'queued_draft': 'Сценарий в очереди',
    'worker_draft': 'Подготовка сценария',
    'await_editor': 'Проверка фактов и редактура',
    'await_script_approval': 'Согласуйте сценарий или отправьте правки',
    'await_script_edit': 'Жду правки сценария',
    'queued_voice': 'Озвучка в очереди',
    'worker_voice': 'Озвучка и проверка хронометража',
    'await_art': 'Озвучка сохранена · подготовка графики',
    'queued_render': 'Сборка в очереди',
    'worker_render': 'Проверка материалов и сборка видео',
    'await_mix': 'Превью готово · проверьте звук и права',
    'await_ready': 'Приватная версия готова · жду решения',
    'failed': 'Ошибка · задание сохранено',
    'art_stopped': 'Графика приостановлена',
    'dispatch_uncertain': 'Запуск не подтверждён · повтор заблокирован',
}


class MissingMessage(RuntimeError):
    """Telegram confirmed a permanently missing or uneditable status."""


def describe(state, studio='', schedule='', dispatch=False):
    job = state.get('current') or {}
    control = state.get('control') or {}
    status = job.get('status')
    title = (job.get('topic') or {}).get('title') or job.get('title')
    lines = ['🎬 ' + (str(title)[:180] if title else 'muzalinAI')]
    if control.get('stop_pending'):
        lines.append('Ожидаю подтверждения остановки')
    elif control.get('stopped'):
        lines.append('Система остановлена')
    elif job:
        stage = STAGES.get(status, status or 'Ожидание')
        if status == 'worker_render' and job.get('mix_run'):
            stage = 'Приватная загрузка' if job.get('approve_mix') else 'Обновление звука'
        if status == 'await_script_approval' and job.get('manual_script'):
            stage = 'Черновик требует редакции'
        if job.get('art_retry_paused') and status == 'await_art':
            stage = ('Пауза · /recovery для резервной сборки Shorts или Рестарт для перепроверки'
                     if job.get('kind') == 'short' else 'Пауза · Рестарт для перепроверки')
        lines.append(stage)
        if job.get('visual_recovery'):
            lines.append('Резервная графика')
        if studio:
            lines.append(studio.strip())
        if job.get('failed_stage'):
            lines.append('Стадия ошибки — ' + str(job['failed_stage'])[:100])
        if job.get('repair_shots'):
            lines.append('Кадры на замену — ' + ', '.join(map(str, job['repair_shots']))[:140])
    elif state.get('proposal'):
        lines.append('Выберите темы в списке')
    elif not state.get('topic_request'):
        lines.append('Нет активной генерации')
    if state.get('topic_request'):
        lines.append('Подбор тем: идёт')
    if control.get('dispatch_uncertain'):
        lines.append('Проверьте запуск в GitHub Actions перед повтором.')
    worker = state.get('worker') or {}
    if worker.get('run_id') or dispatch:
        lines.append('Worker: ' + str(worker.get('run_id') or 'ожидаю ID'))
    lines.append('В очереди — ' + str(len(state.get('queue', []))))
    if isinstance(schedule, str) and schedule:
        lines.append(schedule)
    return '\n'.join(lines)[:4000]


def show(state, text, client, chat, *, replace=False, menu=False):
    """Edit on transitions. A requested refresh moves the status to the bottom."""
    key = 'bot_menu' if menu else 'bot_status'
    old = state.get(key) or {}
    mid = old.get('id') if old.get('chat') == chat else None
    if type(mid) is not int or mid <= 0:
        mid = None
    if not replace and mid:
        if menu or old.get('text') == text:
            return False
        if text:
            try:
                client.call('editMessageText', chat_id=chat, message_id=mid, text=text)
                old['text'] = text
                return False
            except MissingMessage:
                pass  # Only a definitive rejection justifies sending a new panel.
    if text:
        result = client.send_menu(text) if menu else client.send(text)
        if (not isinstance(result, dict)
                or (result.get('from') and result['from'].get('is_bot') is not True)):
            return False
        new_id = result.get('message_id')
        if type(new_id) is not int or new_id <= 0 or str((result.get('chat') or {}).get('id', chat)) != chat:
            return False
        state[key] = dict(chat=chat, id=new_id, text=text,
                          own=not result.get('reply_markup') and (result.get('from') or {}).get('is_bot') is True
                          and str((result.get('chat') or {}).get('id')) == chat)
    elif not state.pop(key, None):
        return False
    if mid and old.get('own') is True and mid != (state.get(key) or {}).get('id'):
        client.delete_notice(mid)
    return True


def update(state, text, client, chat, log, **options):
    # A Telegram outage must never trigger a second production job.
    if not options.get('replace') and time.time() < state.get('notice_retry_at', 0):
        return False
    try:
        changed = show(state, text, client, chat, **options)
        state.pop('notice_retry_at', None)
        return changed
    except Exception as error:
        state['notice_retry_at'] = time.time() + max(60, getattr(error, 'seconds', 0))
        log('Ошибка уведомления о прогрессе', type(error).__name__)
        return False


def remember_prompt(state, response, chat, job):
    """Only our own temporary recovery keyboard. Never register arbitrary incoming IDs."""
    if (not isinstance(response, dict) or type(response.get('message_id')) is not int
            or response['message_id'] <= 0 or str((response.get('chat') or {}).get('id')) != chat
            or (response.get('from') or {}).get('is_bot') is not True):
        return
    state['recovery_prompt'] = {'chat': chat, 'id': response['message_id'], 'job': job['id'],
                                'key': job['art_request']['key']}


def clear_prompt(state, client, chat, *, replaced=False):
    prompt = state.get('recovery_prompt')
    job = state.get('current') or {}
    if not prompt or (not replaced and job.get('status') == 'await_art'
                      and job.get('id') == prompt.get('job')
                      and (job.get('art_request') or {}).get('key') == prompt.get('key')):
        return False
    state.pop('recovery_prompt')
    if prompt.get('chat') == chat and type(prompt.get('id')) is int and prompt['id'] > 0:
        client.delete_notice(prompt['id'])
    return True
