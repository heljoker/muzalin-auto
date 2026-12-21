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
# Слова в id модели, по которым она точно не подходит для текстового сценария
BAD_TOKENS = {'toolcall', 'guard', 'embed', 'rerank', 'vl', 'vision', 'ocr', 'audio', 'image', 'tts', 'whisper'}

def _usage():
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
        raise RuntimeError('Суточный лимит запросов к ИИ (%d) исчерпан. Сброс в 00:00 UTC, то есть в 07:00 по Бангкоку.' % cap)
    u['n'] += 1
    USAGE_FILE.write_text(json.dumps(u), encoding='utf-8')

def _size_b(model_id):
    # Размер модели в миллиардах параметров по id (31b, 1.7b); None, если в id его нет
    found = re.findall(r'(?<![a-z0-9.])(\d+(?:\.\d+)?)b(?![a-z])', model_id.lower())
    return max(float(x) for x in found) if found else None

def free_models(min_context=32000):
    # Запасной вариант: бесплатные текстовые модели; «думающие» идут в конец очереди
    r = requests.get(API + '/models', timeout=30)
    r.raise_for_status()
    good, reasoning = [], []
    for m in r.json().get('data', []):
        mid = m.get('id', '')
        p = m.get('pricing') or {}
        arch = m.get('architecture') or {}
        if not (mid.endswith(':free') and str(p.get('prompt')) == '0' and str(p.get('completion')) == '0'):
            continue
        if (m.get('context_length') or 0) < min_context:
            continue
        if arch.get('output_modalities', ['text']) != ['text'] or arch.get('input_modalities', ['text']) != ['text']:
            continue
        if set(re.split(r'[^a-z0-9.]+', mid.lower())) & BAD_TOKENS:
            continue
        size = _size_b(mid)
        if size is not None and size < 20:
            continue
        params = m.get('supported_parameters') or []
        (reasoning if ('reasoning' in params or 'include_reasoning' in params) else good).append(m)
    key = lambda m: m.get('context_length') or 0
    good.sort(key=key, reverse=True)
    reasoning.sort(key=key, reverse=True)
    return [m['id'] for m in good + reasoning]

def extract_json(text):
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

def _text_of(msg):
    c = msg.get('content')
    if isinstance(c, list):
        c = ''.join(p.get('text', '') for p in c if isinstance(p, dict))
    return c or ''

def ask_json(prompt, cfg, temperature=0.8, max_tokens=8000):
    key = env('OPENROUTER_API_KEY')
    cap = int(cfg.get('llm_daily_cap', 40))
    max_attempts = int(cfg.get('llm_max_attempts', 6))
    configured = list(cfg.get('llm_models') or [])
    queue = list(configured)
    discovered = False
    retried = set()    # модели, которым уже дали второй шанс после временного 429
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
                log('Запасные модели из каталога:', queue[:8])
            except Exception as e:
                log('Не удалось получить список бесплатных моделей:', repr(e)[:200])
            if not queue:
                break
        model = queue.pop(0)
        attempts += 1
        _spend(cap)
        body = {'model': model, 'temperature': temperature, 'max_tokens': max_tokens,
                'messages': [{'role': 'user',
                              'content': prompt + NL + NL + 'Return ONLY the JSON object, starting with { and ending with }. No comments, no markdown fences, no explanations.'}]}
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
            if 'per-day' in r.text.lower() or 'per day' in r.text.lower():
                raise RuntimeError('OpenRouter: исчерпан суточный лимит бесплатных запросов. ' + r.text[:200])
            if model not in retried:
                # Провайдер временно перегружен: подождать и повторить ту же модель один раз
                retried.add(model)
                queue.insert(0, model)
                time.sleep(20)
            else:
                time.sleep(3)
            continue
        if r.status_code != 200:
            last = 'HTTP %d: %s' % (r.status_code, r.text[:200])
            log('Ошибка:', model, last)
            continue
        try:
            data = r.json()
            if data.get('error'):
                raise ValueError(str(data['error'])[:200])
            choice = data['choices'][0]
            content = _text_of(choice.get('message') or {})
            finish = choice.get('finish_reason')
            log('Модель', model, '| finish =', finish, '| символов =', len(content), '| начало:', repr(content[:150]))
            if not content.strip():
                raise ValueError('пустой ответ (finish=%s): модель, вероятно, «думает» и не укладывается в лимит' % finish)
            return extract_json(content)
        except Exception as e:
            last = repr(e)[:200]
            log('Ответ модели', model, 'не подошёл:', last)
    raise RuntimeError('ИИ не ответил после %d попыток: %s' % (attempts, last))
