# Нейросеть: сначала Gemini API напрямую (бесплатный ключ AI Studio), затем OpenRouter как запасной путь.
import datetime
import json
import os
import re
import time

import requests

from common import NL, ROOT, env, log

OR_API = 'https://openrouter.ai/api/v1'
GM_API = 'https://generativelanguage.googleapis.com/v1beta/models/'
USAGE_FILE = ROOT / 'usage.json'
FENCE = chr(96) * 3
BAD_TOKENS = {'toolcall', 'guard', 'embed', 'rerank', 'vl', 'vision', 'ocr', 'audio', 'image', 'tts', 'whisper'}
SUFFIX = 'Return ONLY the JSON object, starting with { and ending with }. No comments, no markdown fences, no explanations.'

# ---------- общее ----------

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

# ---------- Gemini напрямую ----------

def _gemini_once(model, prompt, temperature, key, thinking_off=True):
    gen = {'temperature': temperature, 'maxOutputTokens': 8192, 'responseMimeType': 'application/json'}
    if thinking_off:
        gen['thinkingConfig'] = {'thinkingBudget': 0}    # без скрытых рассуждений: всё место под ответ
    body = {'contents': [{'parts': [{'text': prompt + NL + NL + SUFFIX}]}], 'generationConfig': gen}
    return requests.post(GM_API + model + ':generateContent', json=body, timeout=180,
                         headers={'x-goog-api-key': key, 'Content-Type': 'application/json'})

def _ask_gemini(prompt, cfg, temperature):
    key = os.environ.get('GEMINI_API_KEY')
    if not key:
        log('GEMINI_API_KEY не задан: пропускаю Gemini')
        return None
    last = 'нет моделей'
    for model in (cfg.get('gemini_models') or ['gemini-2.5-flash']):
        for attempt in range(2):
            try:
                r = _gemini_once(model, prompt, temperature, key)
                if r.status_code == 400 and 'thinking' in r.text.lower():
                    r = _gemini_once(model, prompt, temperature, key, thinking_off=False)
                if r.status_code == 429 or r.status_code >= 500:
                    last = 'HTTP %d: %s' % (r.status_code, r.text[:200])
                    log('Gemini', model, last)
                    time.sleep(20 if attempt == 0 else 1)
                    continue
                if r.status_code != 200:
                    last = 'HTTP %d: %s' % (r.status_code, r.text[:200])
                    log('Gemini', model, last)
                    break    # 400/403/404: повтор не поможет, следующая модель
                cand = (r.json().get('candidates') or [{}])[0]
                parts = (cand.get('content') or {}).get('parts') or []
                text = ''.join(p.get('text', '') for p in parts)
                log('Gemini', model, '| finish =', cand.get('finishReason'), '| символов =', len(text), '| начало:', repr(text[:150]))
                return extract_json(text)
            except Exception as e:
                last = repr(e)[:200]
                log('Gemini', model, 'ответ не подошёл:', last)
    log('Gemini не помог:', last)
    return None

# ---------- OpenRouter (запасной путь) ----------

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
        raise RuntimeError('Суточный лимит запросов к OpenRouter (%d) исчерпан. Сброс в 00:00 UTC, то есть в 07:00 по Бангкоку.' % cap)
    u['n'] += 1
    USAGE_FILE.write_text(json.dumps(u), encoding='utf-8')

def _size_b(model_id):
    found = re.findall(r'(?<![a-z0-9.])(\d+(?:\.\d+)?)b(?![a-z])', model_id.lower())
    return max(float(x) for x in found) if found else None

def free_models(min_context=32000):
    r = requests.get(OR_API + '/models', timeout=30)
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

def _ask_openrouter(prompt, cfg, temperature, max_tokens=12000):
    key = env('OPENROUTER_API_KEY')
    cap = int(cfg.get('llm_daily_cap', 40))
    max_attempts = int(cfg.get('llm_max_attempts', 4))
    configured = [m for m in (cfg.get('llm_models') or []) if 'toolcall' not in m]
    queue = list(configured)
    discovered = False
    retried = set()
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
                'messages': [{'role': 'user', 'content': prompt + NL + NL + SUFFIX}]}
        if cfg.get('llm_deny_training'):
            body['provider'] = {'data_collection': 'deny'}
        try:
            r = requests.post(OR_API + '/chat/completions', headers=headers, json=body, timeout=180)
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
            c = (choice.get('message') or {}).get('content')
            if isinstance(c, list):
                c = ''.join(p.get('text', '') for p in c if isinstance(p, dict))
            content = c or ''
            log('Модель', model, '| finish =', choice.get('finish_reason'), '| символов =', len(content), '| начало:', repr(content[:150]))
            if not content.strip():
                raise ValueError('пустой ответ (finish=%s)' % choice.get('finish_reason'))
            return extract_json(content)
        except Exception as e:
            last = repr(e)[:200]
            log('Ответ модели', model, 'не подошёл:', last)
    raise RuntimeError('ИИ не ответил (Gemini и OpenRouter). Последняя ошибка OpenRouter после %d попыток: %s' % (attempts, last))

# ---------- единая точка входа ----------

def ask_json(prompt, cfg, temperature=0.8, max_tokens=None):
    result = _ask_gemini(prompt, cfg, temperature)
    if result is not None:
        return result
    return _ask_openrouter(prompt, cfg, temperature)
