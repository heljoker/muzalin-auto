"""Conservative lexical checks for visual hints and stock metadata."""
import re
import unicodedata

IGNORED = set('a an the and or of to for is are it in on at as with from into video clip closeup footage'.split())


def terms(text):
    text = unicodedata.normalize('NFKD', str(text).casefold())
    result = set()
    for word in re.findall('[a-z]+', text):
        if word in IGNORED or len(word) < 3:
            continue
        if len(word) > 4 and word.endswith('s') and not word.endswith(('ss', 'us')):
            word = word[:-1]
        result.add(word)
    return result
