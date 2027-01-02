# Общие функции: конфигурация, состояние, Git persistence и GitHub Actions.
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import yaml
import observability

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / 'state.json'  # локальная расшифрованная копия, никогда не коммитится
STATE_ENC_FILE = ROOT / 'state.enc'  # единственный публикуемый снимок состояния
WORK = ROOT / 'work'
NL = '\n'
BTN_SHORT = '▶ Шортс сейчас'
BTN_LONG = '▶ Длинное видео сейчас'
BTN_STOP = '⏹ Стоп'
BTN_RESTART = '🔄 Рестарт'
STATE_VERSION = 4

ART_FAILURE_CODES = frozenset({
    'CATALOG_ASSET_MISSING', 'CATALOG_ASSET_SIZE_MISMATCH', 'CATALOG_ASSET_HASH_MISMATCH',
    'CATALOG_HASH_MISMATCH', 'CATALOG_SCHEMA_INVALID', 'CATALOG_DUPLICATE_BASE',
    'CATALOG_MEDIA_INVALID', 'CATALOG_REVISION_STALE', 'BRIDGE_HTTP', 'BRIDGE_UNAVAILABLE', 'MOTION_DEFECT',
})


def log(*args):
    print(*args, flush=True)


_CURRENT_STAGE = 'worker_start'
_STAGE_STARTED = time.monotonic()


def set_stage(name):
    global _CURRENT_STAGE, _STAGE_STARTED
    observability.emit(_CURRENT_STAGE, since=_STAGE_STARTED)
    _CURRENT_STAGE = str(name or 'unknown')
    _STAGE_STARTED = time.monotonic()
    log('WORKER_STAGE:', _CURRENT_STAGE)


def current_stage():
    return _CURRENT_STAGE


def increment_usage(name, amount=1):
    """Record non-token daily video-pipeline resource counters."""
    import datetime
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    path = ROOT / 'usage.json'
    try:
        usage = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, OSError):
        usage = {}
    if usage.get('date') != today:
        usage = {'date': today, 'n': {}}
    counters = usage.setdefault('video_usage', {})
    try:
        counters[name] = max(0, int(counters.get(name, 0))) + max(0, int(amount))
    except (TypeError, ValueError):
        return False
    path.write_text(json.dumps(usage, ensure_ascii=False), encoding='utf-8')
    return True


def load_config():
    with open(ROOT / 'config.yaml', encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError('Не задан секрет ' + name + ' (GitHub Secrets или переменная окружения)')
    return value


def _state_cipher():
    """Fernet cipher backed by a GitHub Actions secret; never store the key in the repository."""
    try:
        from cryptography.fernet import Fernet
        return Fernet(env('STATE_ENCRYPTION_KEY').encode('utf-8'))
    except Exception as exc:
        raise RuntimeError('Не удалось открыть STATE_ENCRYPTION_KEY. Добавьте корректный Fernet key в GitHub Secrets.') from exc


def _atomic_write_bytes(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + '-', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _default_state():
    return {
        'version': STATE_VERSION, 'tg_offset': 0, 'current': None, 'proposal': None, 'queue': [], 'completed': [],
        'history': [], 'offered': [], 'topic_registry': [], 'control': {'stopped': False},
        'worker': None, 'sched_done': None, 'edit_buffer': None, 'legacy_jobs': [], 'processed_callbacks': [],
    }


def load_state():
    state = _default_state()
    if STATE_ENC_FILE.exists():
        try:
            plaintext = _state_cipher().decrypt(STATE_ENC_FILE.read_bytes())
        except Exception as exc:
            raise RuntimeError('Не удалось расшифровать state.enc. Проверьте STATE_ENCRYPTION_KEY; исходный файл сохранён без изменений.') from exc
        _atomic_write_bytes(STATE_FILE, plaintext)
    elif not STATE_FILE.exists():
        return state
    try:
        raw = json.loads(STATE_FILE.read_text(encoding='utf-8'))
        if not isinstance(raw, dict):
            raise ValueError('корневое значение state.json должно быть объектом')
        version = int(raw.get('version', 1))
        if version > STATE_VERSION:
            raise ValueError('версия state.json %d новее поддерживаемой %d' % (version, STATE_VERSION))
        state.update(raw)
        list_fields = ('queue', 'completed', 'history', 'offered', 'topic_registry', 'legacy_jobs', 'processed_callbacks')
        for key in list_fields:
            if not isinstance(state.get(key), list):
                raise ValueError('поле %s должно быть списком' % key)
        for key in ('current', 'proposal', 'worker', 'edit_buffer'):
            if state.get(key) is not None and not isinstance(state.get(key), dict):
                raise ValueError('поле %s должно быть объектом или null' % key)
        if not isinstance(state.get('control'), dict):
            raise ValueError('поле control должно быть объектом')
        if not isinstance(state.get('tg_offset'), int) or state['tg_offset'] < 0:
            raise ValueError('поле tg_offset должно быть неотрицательным целым числом')
        state['control'].setdefault('stopped', False)
        state['version'] = STATE_VERSION
        return state
    except (ValueError, OSError, TypeError) as exc:
        # Не сбрасываем очередь. Копию создаём с правами 0600, в лог пишем только тип ошибки.
        backup = STATE_FILE.with_name('state.corrupt.%d.json' % int(time.time()))
        try:
            _atomic_write_bytes(backup, STATE_FILE.read_bytes())
        except OSError:
            backup = STATE_FILE
        log('state.json не прошёл проверку; работа остановлена, файл сохранён:', str(backup), type(exc).__name__)
        raise RuntimeError('state.json повреждён или несовместим. Автоматическое продолжение остановлено, чтобы не потерять очередь и историю. Восстановите корректную версию из Git и перезапустите coordinator.') from None


def save_state(state):
    payload = json.dumps(state, ensure_ascii=False, indent=2).encode('utf-8')
    _atomic_write_bytes(STATE_FILE, payload)


def _git(*args):
    command = ['git', *args]
    try:
        return subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(command, 124, stdout=exc.stdout or '', stderr='git command timed out after 60 seconds')


def in_ci():
    return bool(os.environ.get('GITHUB_ACTIONS'))


def persist(message='state'):
    """Единственная точка записи состояния в Git: state.enc шифруется, state.json остаётся локальным."""
    started = time.monotonic()
    try:
        return _persist(message)
    finally:
        observability.emit('state_persist', since=started)


class StatePushBlocked(SystemExit):
    """A permanent repository rule rejection must stop the coordinator, not dispatch work."""


def _stop_state_push(reason, stderr=''):
    # Never print the rejected credential, raw stderr, or its bypass URL.
    candidates = ('state.enc', 'state.json', 'usage.json')
    reported = [name for name in candidates if any(
        'path: ' + name + ':' in line or line.strip().endswith('path: ' + name)
        for line in stderr.splitlines())]
    log('STATE_PUSH_BLOCKED:', reason, 'paths=' + (','.join(reported) or 'not-reported'))
    _atomic_write_bytes(ROOT / 'work' / 'state-push-blocked', reason.encode('utf-8'))
    raise StatePushBlocked('GitHub отклонил сохранение состояния; работа остановлена. Проверьте STATE_PUSH_BLOCKED.')


def _persist(message):
    if not in_ci():
        return False
    if (ROOT / 'work' / 'state-push-blocked').exists():
        raise StatePushBlocked('Сохранение уже заблокировано GitHub; повтор запрещён.')
    for key, value in (('user.name', 'muzalinAI bot'), ('user.email', 'bot@users.noreply.github.com')):
        p = _git('config', key, value)
        if p.returncode:
            raise RuntimeError('git config error: ' + p.stderr[-500:])
    # Persist only encrypted state. The plaintext state.json remains local and is ignored.
    plaintext = STATE_FILE.read_bytes()
    cipher = _state_cipher()
    needs_write = True
    if STATE_ENC_FILE.exists():
        try:
            needs_write = cipher.decrypt(STATE_ENC_FILE.read_bytes()) != plaintext
        except Exception as exc:
            raise RuntimeError('Существующий state.enc не расшифровывается текущим ключом; перезапись запрещена.') from exc
    if needs_write:
        _atomic_write_bytes(STATE_ENC_FILE, cipher.encrypt(plaintext))
    add = _git('add', 'state.enc')
    if add.returncode:
        raise RuntimeError('git add encrypted state failed: ' + add.stderr[-700:])
    remove_plain = _git('rm', '--cached', '--ignore-unmatch', 'state.json')
    if remove_plain.returncode:
        raise RuntimeError('Не удалось убрать plaintext state.json из Git index: ' + remove_plain.stderr[-700:])
    if (ROOT / 'usage.json').exists():
        add_usage = _git('add', 'usage.json')
        if add_usage.returncode:
            raise RuntimeError('git add usage failed: ' + add_usage.stderr[-700:])
    staged = _git('diff', '--cached', '--name-only', '-z')
    if staged.returncode:
        raise RuntimeError('Не удалось проверить Git index.')
    if set(staged.stdout.strip('\0').split('\0')) - {'', 'state.enc', 'state.json', 'usage.json'}:
        _stop_state_push('UNEXPECTED_STAGED_FILE')
    # state.json can only be removed from the index by the migration above.
    branch = os.environ.get('GITHUB_REF_NAME') or 'main'
    diff = _git('diff', '--cached', '--quiet')
    if diff.returncode == 0:
        # A prior push may have failed after we committed the same snapshot.
        ahead = _git('rev-list', '--count', 'refs/remotes/origin/' + branch + '..HEAD')
        if ahead.returncode:
            raise RuntimeError('Не удалось проверить несохранённые коммиты координатора.')
        if int(ahead.stdout.strip()) == 0:
            return False
    elif diff.returncode == 1:
        commit = _git('commit', '-m', message)
        if commit.returncode:
            raise RuntimeError('git commit error: ' + commit.stderr[-700:])
    else:
        raise RuntimeError('git diff --cached failed: ' + diff.stderr[-500:])
    for attempt in range(4):
        pull = _git('pull', '--rebase', 'origin', branch)
        if pull.returncode:
            log('git pull --rebase error:', pull.stderr[-700:])
            _git('rebase', '--abort')
            time.sleep(1 + attempt)
            continue
        push = _git('push', 'origin', 'HEAD:' + branch)
        if push.returncode == 0:
            return True
        failure = (push.stderr or '') + '\n' + (push.stdout or '')
        if any(marker in failure.lower() for marker in ('gh013', 'repository rule violations', 'push protection', 'remove secret from commit')):
            _stop_state_push('REPOSITORY_RULE_REJECTION', failure)
        log('git push retry %d:' % (attempt + 1), push.stderr[-500:])
        time.sleep(1 + attempt)
    raise RuntimeError('Не удалось сохранить состояние в origin после 4 попыток. Проверьте права contents:write и логи Git.')


def pull_latest():
    if not in_ci():
        return
    branch = os.environ.get('GITHUB_REF_NAME') or 'main'
    p = _git('pull', '--rebase', 'origin', branch)
    if p.returncode:
        log('git pull не удался:', (p.stderr or '')[-500:])


def code_fingerprint():
    h = hashlib.sha256()
    for f in sorted((ROOT / 'src').glob('*.py')):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def gh(*args, check=True, timeout=60):
    # GitHub CLI не использует автоматически токен actions/checkout.
    # Передаём токен явно каждому дочернему процессу gh.
    gh_env = os.environ.copy()
    token = gh_env.get('GH_TOKEN') or gh_env.get('GITHUB_TOKEN')
    if token:
        gh_env['GH_TOKEN'] = token
    elif in_ci():
        raise RuntimeError(
            'Не задан GH_TOKEN для GitHub CLI. В .github/workflows/poll.yml '
            'задайте GH_TOKEN: ${{ github.token }} в env шага Telegram coordinator. '
            'Также проверьте permissions: actions: write.'
        )
    try:
        p = subprocess.run(['gh', *args], cwd=str(ROOT), env=gh_env,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('gh команда превысила таймаут %d секунд' % timeout) from exc
    if check and p.returncode:
        raise RuntimeError('gh ' + ' '.join(args[:3]) + ' завершился с ошибкой: ' + (p.stderr or p.stdout)[-1200:])
    if p.returncode == 0 and args[:2] == ('run', 'download') and 'worker-output' in args and '-D' in args:
        from private_worker import restore
        restore(args[args.index('-D')+1], args[2])
    return p


def dispatch_worker(mode, job):
    from private_worker import snapshot
    branch = os.environ.get('GITHUB_REF_NAME') or 'main'
    request_id = str(job.get('dispatch_request_id') or '')
    if not request_id:
        raise ValueError('Для worker не задан уникальный dispatch_request_id')
    snapshot(load_config(), mode, request_id, job)
    gh('workflow', 'run', 'worker.yml', '--ref', branch, '-f', 'mode=' + mode,
       '-f', 'request_id=' + request_id,
       *(['-f', 'recovery=true'] if mode == 'render' and job.get('visual_recovery') is True else []))
    deadline = time.time() + 90
    expected_name = 'worker-' + request_id
    while time.time() < deadline:
        p = gh('api', 'repos/{owner}/{repo}/actions/workflows/worker.yml/runs?event=workflow_dispatch&per_page=100', check=False)
        if p.returncode == 0:
            try:
                runs = json.loads(p.stdout).get('workflow_runs', [])
                matches = [r for r in runs if r.get('head_branch') == branch and r.get('display_title', r.get('name')) == expected_name]
                if len(matches) == 1:
                    return matches[0]['id']
                if len(matches) > 1:
                    raise RuntimeError('Найдено несколько worker runs с одним request_id; автоматическая привязка запрещена.')
            except (ValueError, TypeError, KeyError):
                pass
        time.sleep(2)
    raise RuntimeError('Worker был отправлен, но запуск с точным request_id не найден за 90 секунд. Повторная отправка запрещена; проверьте Actions → worker.')


def _iso_epoch(value):
    import datetime
    if not value:
        return 0
    try:
        return datetime.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0


class WorkerNotFound(RuntimeError):
    """GitHub вернул HTTP 404 при проверке запуска."""


def matches_worker_run(run_id, request_id):
    if not request_id:
        return False
    result = gh('api', 'repos/{owner}/{repo}/actions/runs/' + str(run_id))
    data = json.loads(result.stdout)
    return (data.get('path') == '.github/workflows/worker.yml'
            and data.get('event') == 'workflow_dispatch'
            and data.get('head_branch') == (os.environ.get('GITHUB_REF_NAME') or 'main')
            and data.get('display_title') == 'worker-' + request_id)


def worker_status(run_id):
    p = gh('api', 'repos/{owner}/{repo}/actions/runs/' + str(run_id), check=False)
    if p.returncode:
        # Номер запуска тоже может содержать 404. Учитываем только HTTP-статус gh.
        if '(HTTP 404)' in p.stderr:
            raise WorkerNotFound('GitHub Actions run не найден: %s' % run_id)
        raise RuntimeError('Не удалось прочитать статус worker run %s: %s' % (run_id, p.stderr[-500:]))
    data = json.loads(p.stdout)
    return data.get('status'), data.get('conclusion')


def cancel_worker(run_id):
    if not run_id:
        return False
    p = gh('api', '-X', 'POST', 'repos/{owner}/{repo}/actions/runs/' + str(run_id) + '/cancel', check=False)
    if p.returncode:
        log('Не удалось отменить worker:', p.stderr[-500:])
        return False
    return True



def delete_worker_artifact(run_id, artifact_name='worker-output'):
    """Удаляет временный GitHub Actions artifact, не затрагивая видео на YouTube."""
    if not run_id:
        return False
    listing = gh('api', 'repos/{owner}/{repo}/actions/runs/' + str(run_id) + '/artifacts?per_page=100', check=False)
    if listing.returncode:
        log('Не удалось получить список artifacts для удаления:', listing.stderr[-400:])
        return False
    try:
        artifacts = json.loads(listing.stdout).get('artifacts', [])
    except (ValueError, TypeError):
        return False
    item = next((x for x in artifacts if x.get('name') == artifact_name), None)
    if not item:
        return False
    deleted = gh('api', '-X', 'DELETE', 'repos/{owner}/{repo}/actions/artifacts/' + str(item['id']), check=False)
    if deleted.returncode:
        log('Не удалось удалить artifact %s из run %s: %s' % (artifact_name, run_id, deleted.stderr[-400:]))
        return False
    log('Удалён временный artifact', artifact_name, 'run', run_id)
    return True

def usage_snapshot():
    """Returns today's coordinator counters for an isolated worker baseline."""
    import datetime
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    try:
        data = json.loads((ROOT / 'usage.json').read_text(encoding='utf-8'))
    except (ValueError, OSError):
        data = {}
    counts = data.get('n', {}) if data.get('date') == today and isinstance(data.get('n'), dict) else {}
    return {'date': today, 'n': {str(k): int(v) for k, v in counts.items() if str(v).lstrip('-').isdigit()}}


def apply_usage_baseline(baseline):
    """Starts a worker's usage file from the coordinator snapshot, not a stale checkout."""
    if not isinstance(baseline, dict) or not isinstance(baseline.get('n'), dict):
        return False
    import datetime
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if baseline.get('date') != today:
        return False
    clean = {'date': today, 'n': {}}
    for name, count in baseline['n'].items():
        try:
            clean['n'][str(name)] = max(0, int(count))
        except (TypeError, ValueError):
            continue
    (ROOT / 'usage.json').write_text(json.dumps(clean, ensure_ascii=False), encoding='utf-8')
    return True


def merge_worker_usage(artifact_dir, baseline=None, run_id=None):
    """Adds only this worker's delta; a run ID makes artifact processing idempotent."""
    incoming_path = Path(artifact_dir) / 'usage.json'
    if not incoming_path.exists():
        return False
    try:
        incoming = json.loads(incoming_path.read_text(encoding='utf-8'))
        if not isinstance(incoming, dict) or not isinstance(incoming.get('n'), dict):
            return False
        import datetime
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        if incoming.get('date') != today:
            return False
        usage_path = ROOT / 'usage.json'
        try:
            current = json.loads(usage_path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            current = {}
        current_counts = current.get('n', {}) if current.get('date') == today and isinstance(current.get('n'), dict) else {}
        merged_runs = current.get('merged_runs', []) if current.get('date') == today else []
        if not isinstance(merged_runs, list):
            merged_runs = []
        run_key = str(run_id) if run_id is not None else None
        if run_key and run_key in merged_runs:
            return False
        base_counts = baseline.get('n', {}) if isinstance(baseline, dict) and baseline.get('date') == today else None
        current_tokens = current.get('token_usage', {}) if current.get('date') == today else {}
        incoming_tokens = incoming.get('token_usage', {})
        merged_tokens = {}
        if isinstance(current_tokens, dict):
            for key, values in current_tokens.items():
                if isinstance(values, dict):
                    merged_tokens[key] = {field: max(0, int(value)) for field, value in values.items()
                                          if isinstance(value, (int, float))}
        if isinstance(incoming_tokens, dict):
            for key, values in incoming_tokens.items():
                if not isinstance(values, dict):
                    continue
                target = merged_tokens.setdefault(key, {})
                for field, value in values.items():
                    if isinstance(value, (int, float)):
                        target[field] = target.get(field, 0) + max(0, int(value))
        def merge_numeric_map(field):
            merged_map = {}
            def add_nested(target, source):
                for key, value in source.items():
                    if isinstance(value, dict):
                        child = target.setdefault(key, {})
                        if isinstance(child, dict):
                            add_nested(child, value)
                    elif isinstance(value, (int, float)):
                        target[key] = target.get(key, 0) + max(0, int(value))
            for source in (current.get(field, {}) if current.get('date') == today else {}, incoming.get(field, {})):
                if isinstance(source, dict):
                    add_nested(merged_map, source)
            return merged_map
        merged = {'date': today, 'n': {}, 'token_usage': merged_tokens,
                  'token_usage_by_stage': merge_numeric_map('token_usage_by_stage'),
                  'video_usage': merge_numeric_map('video_usage'),
                  'merged_runs': list(merged_runs)}
        names = set(current_counts) | set(incoming['n']) | set(base_counts or {})
        for name in names:
            try:
                current_value = max(0, int(current_counts.get(name, 0)))
                incoming_value = max(0, int(incoming['n'].get(name, 0)))
                if base_counts is None:
                    # Legacy artifacts lack a baseline; retain old non-additive behavior
                    # rather than double-counting an unknown shared starting balance.
                    value = max(current_value, incoming_value)
                else:
                    base_value = max(0, int(base_counts.get(name, 0)))
                    value = current_value + max(0, incoming_value - base_value)
                merged['n'][name] = value
            except (TypeError, ValueError):
                continue
        if run_key:
            merged['merged_runs'].append(run_key)
        usage_path.write_text(json.dumps(merged, ensure_ascii=False), encoding='utf-8')
        return True
    except (ValueError, OSError) as exc:
        log('Не удалось объединить worker usage.json:', repr(exc))
        return False
def download_worker_artifact(run_id):
    WORK.mkdir(exist_ok=True)
    target = WORK / 'worker-output'
    if target.exists():
        import shutil
        shutil.rmtree(target)
    target.mkdir(parents=True)
    gh('run', 'download', str(run_id), '-n', 'worker-output', '-D', str(target), timeout=300)
    result = target / 'result.json'
    if not result.exists():
        raise RuntimeError('Worker завершился без result.json в artifact worker-output')
    data = json.loads(result.read_text(encoding='utf-8'))
    return data, target
