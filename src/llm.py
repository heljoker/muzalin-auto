# Вызов бесплатных моделей через OpenRouter: запасные модели, суточный счётчик, разбор JSON.
import datetime
import json
import re
import time

import requests

from common import NL, ROOT, env, log

API = 'https://openrouter.ai/api/v1'
USAGE_FILE = ROOT / 'usage.json'
FENCE = chr(96) * 3

def _usage():
    # Счётчик за текущие сутки по UTC (свой счётчик OpenRouter обнуляется в 00:00 UTC)
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    try:
        u = json.loads(USAGE_FILE.read_text(encoding='utf-8'))
    except Exception:
        u = {}
    if u.get('date') != today:
        u = {'date': today, 'n': 0}
    return u

def _spend(cap):
    u = _usage()
    if u['n'] >= cap:
        raise RuntimeError('Суточный лимит запросов к ИИ (%d) исчерпан. Счётчик сбрасывается в 00:00 UTC, то есть в 07:00 по Бангкоку.' % cap)
    u['n'] += 1
    USAGE_FILE.write_text(json.dumps(u), encoding='utf-8')

def free_models(min_context=32000):
    # Запасной вариант: спросить у OpenRouter, какие модели сейчас бесплатны
    r = requests.get(API + '/models', timeout=30)
    r.raise_for_status()
    found = []
    for m in r.json().get('data', []):
        p = m.get('pricing') or {}
        arch = m.get('architecture') or {}
        if (m.get('id', '').endswith(':free') and str(p.get('prompt')) == '0' and str(p.get('completion')) == '0'
                and (m.get('context_length') or 0) >= min_context
                and arch.get('output_modalities', ['text']) == ['text']):
            found.append(m)
    found.sort(key=lambda m: m.get('context_length') or 0, reverse=True)
    return [m['id'] for m in found]

def extract_json(text):
    # Убираем «рассуждения» в тегах think и обрамление из апострофов, затем разбираем JSON
    text = re.sub(r'<think>.*?</think>', '', text or '', flags=re.S).strip()
    if text.startswith(FENCE):
        text = text[3:]
        if text.lower().startswith('json'):
            text = text[4:]
        text = text.strip()
        if text.endswith(FENCE):
            text = text[:-3].strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    starts = [i for i in (text.find('{'), text.find('[')) if i != -1]
    ends = [i for i in (text.rfind('}'), text.rfind(']')) if i != -1]
    if not starts or not ends:
        raise ValueError('в ответе нет JSON')
    return json.loads(text[min(starts):max(ends) + 1])

def ask_json(prompt, cfg, temperature=0.8, max_tokens=4096):
    key = env('OPENROUTER_API_KEY')
    cap = int(cfg.get('llm_daily_cap', 40))
    max_attempts = int(cfg.get('llm_max_attempts', 4))
    configured = list(cfg.get('llm_models') or [])
    queue = list(configured)
    discovered = False
    last = 'нет доступных моделей'
    attempts = 0
    headers = {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json',
               'HTTP-Referer': 'https://github.com', 'X-Title': cfg.get('channel_name', 'muzalinAI')}
    while attempts < max_attempts:
        if not queue:
            if discovered:
                break
            discovered = True
            try:
                queue = [m for m in free_models() if m not in configured]
            except Exception as e:
                log('Не удалось получить список бесплатных моделей:', repr(e)[:200])
            if not queue:
                break
        model = queue.pop(0)
        attempts += 1
        _spend(cap)    # считаем каждую попытку: неудачные тоже тратят лимит OpenRouter
        body = {'model': model, 'temperature': temperature, 'max_tokens': max_tokens,
                'messages': [{'role': 'user',
                              'content': prompt + NL + NL + 'Return ONLY the JSON, with no comments and no markdown fences.'}]}
        if cfg.get('llm_deny_training'):
            body['provider'] = {'data_collection': 'deny'}
        try:
            r = requests.post(API + '/chat/completions', headers=headers, json=body, timeout=180)
        except requests.RequestException as e:
            last = repr(e)[:200]
            log('Сеть:', model, last)
            continue
        if r.status_code == 429:
            last = 'HTTP 429: ' + r.text[:200]
            log('Лимит:', model, last)
            if 'day' in r.text.lower():
                # Суточный лимит общий для аккаунта: другая модель не поможет
                raise RuntimeError('OpenRouter: исчерпан суточный лимит бесплатных запросов. ' + r.text[:200])
            time.sleep(25)    # похоже на лимит в минуту или занятость провайдера
            continue
        if r.status_code != 200:
            last = 'HTTP %d: %s' % (r.status_code, r.text[:200])
            log('Ошибка:', model, last)
            continue
        try:
            data = r.json()
            if data.get('error'):
                raise ValueError(str(data['error'])[:200])
            content = data['choices'][0]['message'].get('content') or ''
            return extract_json(content)
        except Exception as e:
            last = repr(e)[:200]
            log('Ответ модели', model, 'не подошёл:', last)
    raise RuntimeError('ИИ не ответил после %d попыток: %s' % (attempts, last))

