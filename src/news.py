# Свежие новости техники из RSS: единственный источник конкретных фактов о новинках.
import datetime
import email.utils
import html
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

import requests

from common import NL, log

UA = {'User-Agent': 'Mozilla/5.0 (compatible; muzalinAI-bot/1.0)'}
SKIP_TAGS = ('script', 'style', 'noscript', 'nav', 'footer', 'aside', 'header', 'form')

def _plain(s):
    # Убираем HTML-теги, затем превращаем &amp; и подобное в обычные символы
    s = re.sub(r'<[^>]+>', ' ', s or '')
    return re.sub(r'\s+', ' ', html.unescape(s)).strip()

def _parse_date(s):
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)          # формат RSS
    except Exception:
        try:
            d = datetime.datetime.fromisoformat(s.replace('Z', '+00:00'))   # формат Atom
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d

def _parse(content):
    # Читает и RSS (item), и Atom (entry)
    root = ET.fromstring(content)
    entries = []
    for node in root.iter():
        if node.tag.split('}')[-1] not in ('item', 'entry'):
            continue
        e = {}
        for ch in node:
            t = ch.tag.split('}')[-1]
            if t == 'title':
                e['title'] = _plain(''.join(ch.itertext()))
            elif t == 'link':
                href = ch.get('href')
                if href:
                    if ch.get('rel') in (None, 'alternate'):
                        e.setdefault('link', href)
                elif (ch.text or '').strip():
                    e.setdefault('link', ch.text.strip())
            elif t in ('description', 'summary'):
                e['summary'] = _plain(''.join(ch.itertext()))
            elif t in ('pubDate', 'published', 'updated'):
                e.setdefault('date', (ch.text or '').strip())
        entries.append(e)
    return entries

def fetch_news(feeds, max_age_hours=96, per_feed=10):
    now = datetime.datetime.now(datetime.timezone.utc)
    out, seen = [], set()
    for url in feeds:
        try:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            entries = _parse(r.content)
        except Exception as e:
            log('Лента недоступна:', url, repr(e)[:150])
            continue
        n = 0
        for e in entries:
            if not e.get('title') or not str(e.get('link', '')).startswith(('https://', 'http://')) or e['link'] in seen:
                continue
            d = _parse_date(e.get('date'))
            # Недатированные и датированные из будущего материалы не считаются свежими.
            if d is None or d > now + datetime.timedelta(minutes=10):
                continue
            if (now - d).total_seconds() > max_age_hours * 3600:
                continue
            seen.add(e['link'])
            out.append({'title': e['title'], 'link': e['link'],
                        'summary': (e.get('summary') or '')[:500], 'date': d.isoformat() if d else ''})
            n += 1
            if n >= per_feed:
                break
    return out

def format_for_prompt(items, n=40):
    # Нумерованный список: номер | заголовок | краткое содержание
    return NL.join('[%d] %s | published %s | %s' % (i + 1, x['title'], x.get('date', ''), x['summary'][:220]) for i, x in enumerate(items[:n]))

class _Paragraphs(HTMLParser):
    # Достаёт текст абзацев <p> из страницы статьи
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.in_p = False
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
        elif tag == 'p':
            self.in_p = True

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
        elif tag == 'p':
            self.in_p = False
            self.chunks.append(NL)

    def handle_data(self, data):
        if self.in_p and not self.skip:
            self.chunks.append(data)

def article_text(url, fallback='', limit=6000):
    # Если страницу прочитать не удалось (защита от ботов, платный доступ), берём краткое содержание из ленты
    try:
        r = requests.get(url, headers=UA, timeout=30)
        r.raise_for_status()
        p = _Paragraphs()
        p.feed(r.text)
        lines = [re.sub(r'\s+', ' ', x).strip() for x in ''.join(p.chunks).split(NL)]
        text = NL.join(x for x in lines if len(x) > 60)
        if len(text) > 400:
            return text[:limit]
    except Exception as e:
        log('Статью не удалось прочитать:', repr(e)[:150])
    return fallback
