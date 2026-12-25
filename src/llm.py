# Нейросеть: бесплатный OpenRouter Free Models Router с JSON-валидацией и повтором невалидного ответа.
# Router динамически выбирает доступную бесплатную модель; платные модели не используются.
import datetime
import json
import os
import re
import string
import time

import requests

from common import NL, ROOT, log

USAGE_FILE = ROOT / 'usage.json'
FENCE = chr(96) * 3
SUFFIX = ('Return ONLY the JSON object, starting with { and ending with }. '
          'No comments, no markdown fences, no explanations.')
FREE_MODEL_ALLOWLIST = {
    # Explicit model IDs only: never query a provider's catalog or risk paid routing.
    'sambanova': frozenset({'gpt-oss-120b'}),
    'openrouter': frozenset({'openrouter/free'}),
}

_session = requests.Session()
_blocked = {}      # провайдер -> время (unix), до которого его не трогаем
_dead = set()      # провайдеры с неверным ключом: до конца запуска не трогаем

class _Skip(Exception):
    pass

class _Stop(Exception):
    pass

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

# ---------- суточные счётчики (usage.json) ----------

def _today():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()

def _load_usage():
    try:
        u = json.loads(USAGE_FILE.read_text(encoding='utf-8'))
    except Exception:
        u = {}
    if u.get('date') != _today() or not isinstance(u.get('n'), dict):
        u = {'date': _today(), 'n': {}}
    return u

def _spent(name):
    return _load_usage()['n'].get(name, 0)

def _spend(name):
    u = _load_usage()
    u['n'][name] = u['n'].get(name, 0) + 1
    USAGE_FILE.write_text(json.dumps(u), encoding='utf-8')

# ---------- провайдеры ----------

def _expand(s):
    # Подстановка переменных окружения в URL провайдера
    return string.Template(s or '').safe_substitute(os.environ)

def active_providers(cfg):
    out = []
    for p in cfg.get('llm_providers') or []:
        if p.get('free_tier_only') is not True or p.get('name') not in FREE_MODEL_ALLOWLIST:
            continue
        key = os.environ.get(p.get('key_env', ''))
        if not key:
            continue
        base = _expand(p.get('base_url', '')).rstrip('/')
        if '${' in base or not base:
            continue    # не хватает секрета для адреса (например, id аккаунта Cloudflare)
        models = [m for m in (p.get('models') or []) if isinstance(m, str) and m in FREE_MODEL_ALLOWLIST[p['name']]]
        if not models:
            continue
        out.append(dict(p, models=models, key=key, base=base))
    return out

def _headers(p):
    h = {'Authorization': 'Bearer ' + p['key'], 'Content-Type': 'application/json'}
    if p['name'] == 'openrouter':
        h.update({'HTTP-Referer': 'https://github.com', 'X-Title': 'muzalinAI'})
    return h


def _try_model(p, model, prompt, temperature, max_tokens, check):
    # Возвращает JSON при успехе; бросает _Skip (следующая модель) или _Stop (провайдера пропустить)
    token_key = 'max_tokens'
    reasoning_effort = True
    for _ in range(3):
        cap = p.get('daily_cap')
        if cap and _spent(p['name']) >= cap:
            raise _Stop('суточный предохранитель %d исчерпан' % cap)
        _spend(p['name'])
        body = {'model': model, 'temperature': temperature, token_key: max_tokens,
                'messages': [{'role': 'user', 'content': prompt + NL + NL + SUFFIX}]}
        # Free router may select a reasoning model; keep routine script generation on low effort
        # so the entire output budget is not consumed by hidden reasoning.
        if p['name'] == 'openrouter' and reasoning_effort:
            body['reasoning'] = {'effort': 'low'}
        if p['name'] == 'openrouter' and model == 'openrouter/free':
            # Router filters for models that support structured JSON output.
            body['response_format'] = {'type': 'json_object'}
        try:
            r = _session.post(p['base'] + '/chat/completions', headers=_headers(p), json=body, timeout=180)
        except requests.RequestException as e:
            raise _Skip('сеть: ' + repr(e)[:120])
        code = r.status_code
        if code == 429:
            text = r.text.lower()
            try:
                wait = int(float(r.headers.get('retry-after', '15')))
            except ValueError:
                wait = 15
            if 'day' in text or 'daily' in text or wait > 45:
                _blocked[p['name']] = time.time() + 3600 * 3
                raise _Stop('лимит исчерпан: ' + r.text[:120])
            time.sleep(min(max(wait, 3), 45))
            continue
        if code in (401, 403):
            _dead.add(p['name'])
            raise _Stop('HTTP %d: проверьте ключ. %s' % (code, r.text[:120]))
        if code == 400 and token_key == 'max_tokens' and 'max_completion_tokens' in r.text:
            token_key = 'max_completion_tokens'
            continue
        if code == 400 and reasoning_effort and 'reasoning' in r.text.lower():
            # Some upstream free models do not implement the optional reasoning control.
            reasoning_effort = False
            continue
        if code != 200:
            raise _Skip('HTTP %d: %s' % (code, r.text[:150]))
        try:
            response_data = r.json()
            choice = (response_data.get('choices') or [{}])[0]
            message = choice.get('message') or {}
            api_error = response_data.get('error') or choice.get('error')
            if api_error:
                raise ValueError('ошибка API: ' + str(api_error)[:180])
            content = _content(response_data)
            if not content.strip():
                finish = choice.get('finish_reason') or 'unknown'
                usage = response_data.get('usage') or {}
                completion = usage.get('completion_tokens_details') or {}
                details = 'model=%s provider=%s finish_reason=%s reasoning_tokens=%s generation_id=%s' % (
                    response_data.get('model', 'unknown'), response_data.get('provider', 'unknown'),
                    finish, completion.get('reasoning_tokens', 'unknown'),
                    response_data.get('id', 'unknown'))
                if finish == 'length':
                    raise _Skip('модель исчерпала лимит токенов до текстового ответа; ' + details)
                raise ValueError('пустой ответ; ' + details)
            if check and not check(data):
                raise ValueError('ответ не прошёл проверку структуры')
            log('ИИ: %s / %s | символов %d' % (p['name'], model, len(content)))
            return data
        except _Skip:
            raise
        except Exception as e:
            raise _Skip('ответ не подошёл: ' + repr(e)[:150])
    raise _Skip('повторные лимиты 429')

def _ask_provider(p, prompt, temperature, max_tokens, check):
    # Только явно заданные модели бесплатного тарифа. Каталог моделей не опрашиваем:
    # автоматический поиск мог бы выбрать платную модель и нарушить бюджет $0.
    last = 'нет разрешённых бесплатных моделей'
    for model in p.get('models') or []:
        # Re-roll malformed router completions; rate limits are handled inside _try_model.
        # One retry is enough for a transient warm-up/empty response; repeated identical
        # retries waste the daily free quota and can take several minutes each.
        attempts = 2 if p['name'] == 'openrouter' and model == 'openrouter/free' else 1
        for attempt in range(attempts):
            try:
                return _try_model(p, model, prompt, temperature, max_tokens, check)
            except _Skip as e:
                last = str(e)
                log('ИИ: %s / %s попытка %d/%d: %s' %
                    (p['name'], model, attempt + 1, attempts, last))
                if 'ответ не подошёл' not in last or attempt + 1 >= attempts:
                    break
            except _Stop as e:
                raise RuntimeError(str(e))
    raise RuntimeError(last)

def ask_json(prompt, cfg, temperature=0.8, max_tokens=None, check=None):
    # check(data) -> True/False: если структура не та, пробуем другую модель
    max_tokens = max_tokens or int(cfg.get('llm_max_tokens', 6000))
    providers = active_providers(cfg)
    if not providers:
        raise RuntimeError('Не найден ни один ключ ИИ. Добавьте в Secrets хотя бы один из: '
                           + ', '.join(p.get('key_env', '?') for p in cfg.get('llm_providers') or []))
    errors = []
    for p in providers:
        if p['name'] in _dead or _blocked.get(p['name'], 0) > time.time():
            continue
        try:
            return _ask_provider(p, prompt, temperature, max_tokens, check)
        except Exception as e:
            errors.append(p['name'] + ': ' + str(e)[:200])
            log('ИИ: провайдер', p['name'], 'не помог:', errors[-1])
    raise RuntimeError('ИИ не ответил. ' + ' | '.join(errors))
