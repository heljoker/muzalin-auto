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
    # Раньше код печатал OK даже при 401: теперь любой ответ кроме 200 считается ошибкой
    if r.status_code != 200:
        raise RuntimeError('HTTP %d %s' % (r.status_code, r.text[:150]))
    return 'HTTP 200'

step('Telegram', lambda: 'сообщение ' + str(tg.send('Проверка связи: бот работает')['message_id']))
step('ИИ OpenRouter (тратит 1 запрос из суточных 50)',
     lambda: llm.ask_json('Return JSON with key ok and value true', load_config()))
step('Pixabay', lambda: http_ok(requests.get('https://pixabay.com/api/videos/', timeout=30,
                                             params={'key': env('PIXABAY_API_KEY'), 'q': 'ocean', 'per_page': 3})))
step('YouTube API-ключ', lambda: http_ok(requests.get('https://www.googleapis.com/youtube/v3/videos', timeout=30,
                                                     params={'part': 'id', 'chart': 'mostPopular', 'regionCode': 'US',
                                                             'maxResults': 1, 'key': env('YOUTUBE_API_KEY')})))
step('YouTube OAuth (должно вывести muzalinAI)',
     lambda: yt.client().channels().list(part='snippet', mine=True).execute()['items'][0]['snippet']['title'])
step('Новости RSS', lambda: str(len(news.fetch_news(load_config()['news_feeds']))) + ' новостей (хорошо, если больше 10)')
