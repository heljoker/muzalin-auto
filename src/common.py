# Общие функции: конфиг, секреты, состояние, пути.
import json
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / 'state.json'
WORK = ROOT / 'work'      # временная папка для роликов, в GitHub не попадает
NL = chr(10)              # символ новой строки (так проще вставлять в JSON и текст)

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
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding='utf-8'))
    return {'tg_offset': 0, 'current': None, 'history': []}

def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')

# Подписи постоянных кнопок меню бота (текст кнопки приходит боту как обычное сообщение)
BTN_SHORT = '▶ Шортс сейчас'
BTN_LONG = '▶ Длинное видео сейчас'
