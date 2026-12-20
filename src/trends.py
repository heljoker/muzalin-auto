
# Тренды YouTube: список «В тренде» по регионам (1 единица квоты за запрос).
import datetime

import requests

from common import NL, env, log

def fetch_trending(regions, category=None, max_results=50):
    items = []
    now = datetime.datetime.now(datetime.timezone.utc)
    for region in regions:
        params = {'part': 'snippet,statistics', 'chart': 'mostPopular', 'regionCode': region,
                  'maxResults': max_results, 'key': env('YOUTUBE_API_KEY')}
        if category:
            params['videoCategoryId'] = category
        r = requests.get('https://www.googleapis.com/youtube/v3/videos', params=params, timeout=30)
        if r.status_code != 200:
            # Некоторые категории недоступны в некоторых странах: пропускаем
            log('Пропуск', region, category, r.status_code)
            continue
        for v in r.json().get('items', []):
            sn, st = v['snippet'], v.get('statistics', {})
            pub = datetime.datetime.fromisoformat(sn['publishedAt'].replace('Z', '+00:00'))
            hours = max((now - pub).total_seconds() / 3600, 1)
            views = int(st.get('viewCount', 0))
            items.append({'region': region, 'title': sn['title'], 'channel': sn['channelTitle'],
                          'views': views, 'views_per_hour': round(views / hours)})
    return items

def format_for_prompt(items, n=60):
    # Берём n самых быстрорастущих: заголовок | регион | просмотров в час
    items = sorted(items, key=lambda x: x['views_per_hour'], reverse=True)[:n]
    return NL.join('%s | %s | %d' % (x['title'], x['region'], x['views_per_hour']) for x in items)
