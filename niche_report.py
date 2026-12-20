# Разовый отчёт: какие категории YouTube сейчас в тренде и как быстро растут.
# Запуск: python niche_report.py   (нужна переменная YOUTUBE_API_KEY)
import statistics
import sys

sys.path.insert(0, 'src')
from trends import fetch_trending

CATS = {
    '1': 'Film & Animation', '2': 'Autos', '10': 'Music', '15': 'Pets & Animals',
    '17': 'Sports', '19': 'Travel', '20': 'Gaming', '22': 'People & Blogs',
    '23': 'Comedy', '24': 'Entertainment', '25': 'News', '26': 'Howto & Style',
    '27': 'Education', '28': 'Science & Tech',
}
REGIONS = ['US', 'GB', 'DE']

rows = []
for cid, name in CATS.items():
    items = fetch_trending(REGIONS, category=cid)
    if not items:
        continue
    vph = [x['views_per_hour'] for x in items]
    views = [x['views'] for x in items]
    top = sorted(items, key=lambda x: x['views_per_hour'], reverse=True)[:3]
    examples = ' / '.join(t['title'][:40].replace('|', '/') for t in top)
    rows.append((name, len(items), int(statistics.median(vph)), int(statistics.median(views)), examples))

rows.sort(key=lambda r: r[2], reverse=True)
lines = ['| Категория | Видео в топе | Медиана просмотров в час | Медиана просмотров | Примеры |',
         '| --- | --- | --- | --- | --- |']
for r in rows:
    lines.append('| %s | %d | %d | %d | %s |' % r)

text = chr(10).join(lines)
open('niche_report.md', 'w', encoding='utf-8').write(text)
print(text)

