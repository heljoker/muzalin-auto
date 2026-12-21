# Общие функции: конфиг, секреты, состояние, пути, сохранение состояния в git.
import hashlib
import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / 'state.json'
WORK = ROOT / 'work'      # временная папка для роликов, в GitHub не попадает
NL = chr(10)              # символ новой строки (так проще вставлять в JSON и текст)

# Подписи постоянных кнопок меню бота (текст кнопки приходит боту как обычное сообщение)
BTN_SHORT = '▶ Шортс сейчас'
BTN_LONG = '▶ Длинное видео сейчас'

def log(*args):
    print(*args, flush=True)

def load_config():
    with open(ROOT / 'config.yaml', encoding='utf-8') as f:
        return yaml.safe_load(f)

def env(name):
    # Секреты берутся из переменных окружения (в GitHub Actions их подставляет Secrets)
    value = os.environ.get(name)
    if not value:
        raise RuntimeError('Не задан секрет ' + name + ' (GitHub Secrets или переменная окружения)')
    return value

def load_state():
    state = {'tg_offset': 0, 'current': None, 'history': []}
    if STATE_FILE.exists():
        try:
            state.update(json.loads(STATE_FILE.read_text(encoding='utf-8')))
        except ValueError:
            log('state.json повреждён, начинаю с чистого состояния')
    return state

def save_state(state):
    # Сначала во временный файл, потом замена: обрыв посреди записи не испортит state.json
    tmp = STATE_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(STATE_FILE)

# ---------- git: сохранение состояния и подтягивание правок ----------

def _git(*args):
    return subprocess.run(['git', *args], cwd=str(ROOT), capture_output=True, text=True)

def in_ci():
    return bool(os.environ.get('GITHUB_ACTIONS'))

def persist(message='state'):
    # Коммит state.json и usage.json прямо во время работы, чтобы сбой запуска ничего не потерял
    if not in_ci():
        return False
    _git('config', 'user.name', 'bot')
    _git('config', 'user.email', 'bot@users.noreply.github.com')
    _git('add', 'state.json', 'usage.json')
    if _git('diff', '--cached', '--quiet').returncode == 0:
        return False
    _git('commit', '-m', message)
    branch = os.environ.get('GITHUB_REF_NAME') or 'main'
    for _ in range(3):
        _git('pull', '--rebase', '--autostash', 'origin', branch)
        if _git('push', 'origin', 'HEAD:' + branch).returncode == 0:
            return True
    log('git push не удался: состояние сохранится при следующей попытке')
    return False

def pull_latest():
    # Подтягивает правки config.yaml и кода, сделанные вами на сайте GitHub, пока цикл работает
    if not in_ci():
        return
    branch = os.environ.get('GITHUB_REF_NAME') or 'main'
    p = _git('pull', '--rebase', '--autostash', 'origin', branch)
    if p.returncode != 0:
        log('git pull не удался:', (p.stderr or '')[-200:])

def code_fingerprint():
    # Хэш всех .py в src: если он изменился после pull, цикл перезапускается с новым кодом
    h = hashlib.sha1()
    for f in sorted((ROOT / 'src').glob('*.py')):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()
