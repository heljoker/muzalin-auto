# Проверка связи со всеми сервисами. Каждая строка: OK или FAIL с причиной.
import sys

import requests

sys.path.insert(0, 'src')
import llm
import tg
import yt
import news
from common import env, load_config

def step(name, fn):
    try:
        print('OK  ', name, '-', fn())
    except Exception as e:
        print('FAIL', name, '-', repr(e)[:300])

def http_ok(r):
    # Любой ответ кроме 200 считается ошибкой
    if r.status_code != 200:
        raise RuntimeError('HTTP %d %s' % (r.status_code, r.text[:150]))
    return 'HTTP 200'

def provider_ok(p):
    # Проверка ключа по списку моделей: не тратит суточные запросы
    r = requests.get(p['base'] + '/models', headers=llm._headers(p), timeout=30)
    http_ok(r)
    items = r.json().get('data') if isinstance(r.json(), dict) else r.json()
    ids = {m.get('id') for m in items or [] if isinstance(m, dict)}
    missing = [m for m in p.get('models') or [] if ids and m not in ids]
    note = '; нет в каталоге (код подберёт замену сам): ' + ', '.join(missing) if missing else ''
    return 'ключ принят, моделей в каталоге: %d%s' % (len(ids), note)

cfg = load_config()
step('Telegram', lambda: 'сообщение ' + str(tg.send('Проверка связи: бот работает')['message_id']))

providers = llm.active_providers(cfg)
if not providers:
    print('FAIL ИИ - не найден ни один ключ: добавьте в Secrets CEREBRAS_API_KEY, MISTRAL_API_KEY, '
          'CLOUDFLARE_ACCOUNT_ID + CLOUDFLARE_API_TOKEN, GROQ_API_KEY или OPENROUTER_API_KEY')
for p in providers:
    step('ИИ ключ ' + p['name'], lambda p=p: provider_ok(p))
if providers:
    step('ИИ тестовый запрос (тратит 1 запрос первого рабочего провайдера)',
         lambda: llm.ask_json('Return JSON with key ok and value true', cfg, max_tokens=300))

step('Pixabay', lambda: http_ok(requests.get('https://pixabay.com/api/videos/', timeout=30,
                                             params={'key': env('PIXABAY_API_KEY'), 'q': 'ocean', 'per_page': 3})))
step('YouTube API-ключ', lambda: http_ok(requests.get('https://www.googleapis.com/youtube/v3/videos', timeout=30,
                                                     params={'part': 'id', 'chart': 'mostPopular', 'regionCode': 'US',
                                                             'maxResults': 1, 'key': env('YOUTUBE_API_KEY')})))
step('YouTube OAuth (должно вывести muzalinAI)',
     lambda: yt.client().channels().list(part='snippet', mine=True).execute()['items'][0]['snippet']['title'])
step('Новости RSS', lambda: str(len(news.fetch_news(cfg['news_feeds']))) + ' новостей (хорошо, если больше 10)')
