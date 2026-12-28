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


# These words describe presentation or a generic action, not the opening subject.
OPENING_GENERIC = set(
    'alert animation animated away background cartoon character close device discover '
    'find generic graphic happen hook know look lost motion move new notification object '
    'phone realistic see show signal stock tech technology thing time walk watch work'.split()
)


def opening_subject(title, narration, query):
    """Use title terms corroborated by speech, or specific spoken query terms."""
    spoken = terms(narration) - OPENING_GENERIC
    return (terms(title) & spoken) or (terms(query) & spoken)


# Conservative visual cues. Unknown wording leaves a gap rather than inventing
# a subject. Original query vocabulary can also supply concrete spoken terms.
VISUAL_CUES = re.compile(
    r"\b(?:phone alert|charging case|walk away|earbuds?|smartphones?|"
    r"sensors?|coils?|compressors?|valves?|cables?|screens?|electrodes?|"
    r"keyboards?|lenses?|circuits?|batter(?:y|ies)|connectors?)\b", re.I
)


def spoken_query(phrase, narration, anchor, original_query):
    if not anchor:
        return ''
    anchor_word = next((word for word in re.findall(r'[A-Za-z]+', narration)
                        if terms(word) & anchor), '')
    contextual = terms(original_query) - OPENING_GENERIC - anchor
    cues = [match.group().lower() for match in VISUAL_CUES.finditer(phrase)
            if not terms(match.group()) <= anchor]
    cues.extend(word.lower() for word in re.findall(r'[A-Za-z]+', phrase)
                if terms(word) & contextual)
    if not anchor_word or not cues:
        return ''
    return f'{anchor_word} {cues[0]}'
