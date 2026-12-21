# Нейросеть: GitHub Models (бесплатно, токен самого репозитория) -> OpenRouter как запасной путь.
import datetime
import json
import os
import re
import time

import requests

from common import NL, ROOT, env, log

GH_API = 'https://models.github.ai/inference/chat/completions'
GH_CATALOG = 'https://models.github.ai/catalog/models'
OR_API = 'https://openrouter.ai/api/v1'
USAGE_FILE = ROOT / 'usage.json'
FENCE = chr(96) * 3
SUFFIX = 'Return ONLY the JSON object, starting with { and ending with }. No comments, no markdown fences, no explanations.'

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

def _content(data):
    c = (data['choices'][0].get('message') or {}).get('content')
    if isinstance(c, list):
        c = ''.join(p.get('text', '') for p in c if isinstance(p, dict))
    return c or ''

# ---------- GitHub Models ----------

def _gh_catalog_low(exclude):
    # Запасной вариант: взять из каталога текстовые модели «низкого» тарифа (лимит 150 запросов в сутки)
    r = requests.get(GH_CATALOG, timeout=30, headers={'Accept': 'application/vnd.github+json'})
    r.raise_for_status()
    out = []
    for m in r.json():
        if m.get('rate_limit_tier') != 'low' or m.get('id') in exclude:
            continue
        if 'text' not in (m.get('supported_input_modalities') or ['text']):
            continue
        if (m.get('supported_output_modalities') or ['text']) != ['text']:
            continue
        low = (m.get('id', '') + ' ' + ' '.join(m.get('tags') or [])).lower()
        if any(w in low for w in ('embed', 'vision', 'whisper', 'tts')):
            continue
        out.append(m['id'])
    return out[:6]

def _ask_github(prompt, cfg, temperature):
    token = os.environ.get('GITHUB_TOKEN')
    if not token:
        raise RuntimeError('GITHUB_TOKEN не передан в workflow (нужен env: GITHUB_TOKEN и permissions: models: read)')
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
               'X-GitHub-Api-Version': '2022-11-28', 'Content-Type': 'application/json'}
    configured = list(cfg.get('github_models') or [])
    queue = list(configured)
    discovered = False
    last = 'нет моделей'
    while True:
        if not queue:
            if discovered:
                break
            discovered = True
            try:
                queue = _gh_catalog_low(set(configured))
                log('GitHub Models: запасные модели из каталога:', queue)
            except Exception as e:
                log('GitHub Models: каталог недоступен:', repr(e)[:150])
            if not queue:
                break
        model = queue.pop(0)
        token_key = 'max_tokens'
        for attempt in range(3):
            body = {'model': model, 'temperature': temperature,
                    token_key: int(cfg.get('github_max_tokens', 3500)),
                    'messages': [{'role': 'user', 'content': prompt + NL + NL + SUFFIX}]}
            try:
                r = requests.post(GH_API, headers=headers, json=body, timeout=180)
            except requests.RequestException as e:
                last = repr(e)[:200]
                log('GitHub Models: сеть', model, last)
                break
            if r.status_code == 429:
                last = 'HTTP 429: ' + r.text[:200]
                log('GitHub Models: лимит', model, last)
                if 'byday' in r.text.lower() or 'per day' in r.text.lower():
                    break    # на сегодня эта модель исчерпана, берём следующую
                try:
                    wait = min(int(r.headers.get('retry-after', '20')), 60)
                except ValueError:
                    wait = 20
                time.sleep(wait)
                continue
            if r.status_code == 400 and token_key == 'max_tokens' and 'max_completion_tokens' in r.text:
                token_key = 'max_completion_tokens'    # некоторые модели принимают только это имя
                continue
            if r.status_code in (401, 403):
                raise RuntimeError('GitHub Models: HTTP %d. Проверьте permissions: models: read в workflow. %s' % (r.status_code, r.text[:200]))
            if r.status_code != 200:
                last = 'HTTP %d: %s' % (r.status_code, r.text[:200])
                log('GitHub Models: ошибка', model, last)
                break
            try:
                content = _content(r.json())
                log('GitHub Models', model, '| символов =', len(content), '| начало:', repr(content[:150]))
                if not content.strip():
                    raise ValueError('пустой ответ')
                return extract_json(content)
            except Exception as e:
                last = repr(e)[:200]
                log('GitHub Models: ответ', model, 'не подошёл:', last)
                break
    raise RuntimeError('GitHub Models не ответил: ' + last)

# ---------- OpenRouter (запасной путь) ----------

def _spend(cap):
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    try:
        u = json.loads(USAGE_FILE.read_text(encoding='utf-8'))
    except Exception:
        u = {}
    if u.get('date') != today:
        u = {'date': today, 'n': 0}
    if u['n'] >= cap:
        raise RuntimeError('Суточный лимит запросов к OpenRouter (%d) исчерпан.' % cap)
    u['n'] += 1
    USAGE_FILE.write_text(json.dumps(u), encoding='utf-8')

def _ask_openrouter(prompt, cfg, temperature):
    key = env('OPENROUTER_API_KEY')
    models = [m for m in (cfg.get('llm_models') or []) if 'toolcall' not in m]
    cap = int(cfg.get('llm_daily_cap', 40))
    headers = {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json',
               'HTTP-Referer': 'https://github.com', 'X-Title': cfg.get('channel_name', 'muzalinAI')}
    last = 'нет моделей'
    for model in models:
        for attempt in range(2):
            _spend(cap)
            body = {'model': model, 'temperature': temperature, 'max_tokens': 12000,
                    'messages': [{'role': 'user', 'content': prompt + NL + NL + SUFFIX}]}
            try:
                r = requests.post(OR_API + '/chat/completions', headers=headers, json=body, timeout=180)
            except requests.RequestException as e:
                last = repr(e)[:200]
                break
            if r.status_code == 429:
                last = 'HTTP 429: ' + r.text[:150]
                log('OpenRouter: лимит', model, last)
                time.sleep(20)
                continue
            if r.status_code != 200:
                last = 'HTTP %d: %s' % (r.status_code, r.text[:150])
                log('OpenRouter: ошибка', model, last)
                break
            try:
                content = _content(r.json())
                log('OpenRouter', model, '| символов =', len(content))
                if not content.strip():
                    raise ValueError('пустой ответ')
                return extract_json(content)
            except Exception as e:
                last = repr(e)[:200]
                log('OpenRouter: ответ', model, 'не подошёл:', last)
                break
    raise RuntimeError('OpenRouter не ответил: ' + last)

# ---------- единая точка входа ----------

def ask_json(prompt, cfg, temperature=0.8, max_tokens=None):
    errors = []
    try:
        return _ask_github(prompt, cfg, temperature)
    except Exception as e:
        errors.append(str(e)[:300])
        log('GitHub Models не помог:', errors[-1])
    if os.environ.get('OPENROUTER_API_KEY') and cfg.get('llm_models'):
        try:
            return _ask_openrouter(prompt, cfg, temperature)
        except Exception as e:
            errors.append(str(e)[:300])
    raise RuntimeError('ИИ не ответил. ' + ' | '.join(errors))
