# Субтитры в формате ASS (вшиваются в видео FFmpeg).
from pathlib import Path

from visual_style import PALETTE, ass_colour

def _ts(t):
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return '%d:%02d:%05.2f' % (h, m, s)

def build_ass(words, path, width, height, font_size, margin_v, group=3, keywords=None, palette=None, coral_ranges=None):
    palette = palette or PALETTE
    header = [
        '[Script Info]', 'ScriptType: v4.00+', 'PlayResX: %d' % width, 'PlayResY: %d' % height, '',
        '[V4+ Styles]',
        'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        # Белый жирный текст с чёрной обводкой, выравнивание по низу, отступ margin_v
        'Style: Main,DejaVu Sans,%d,%s,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,60,60,%d,1' % (font_size, ass_colour(palette['text']), margin_v),
        '', '[Events]',
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text',
    ]
    groups, cur = [], []
    for item in words:
        cur.append(item)
        if len(cur) >= group or item[0].endswith(('.', '?', '!', ',')):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    events = []
    for g in groups:
        terms = {word for phrase in (keywords or []) for word in str(phrase).casefold().split() if word}
        words_out = []
        for item in g:
            token = item[0]
            clean = ''.join(c for c in token.casefold() if c.isalnum())
            in_coral_segment = any(float(start) <= float(item[1]) < float(end) for start, end in (coral_ranges or []))
            if in_coral_segment:
                token = '{\\c%s&}%s{\\r}' % (ass_colour(palette.get('accent_secondary', palette['accent'])), token)
            elif clean and clean in {''.join(c for c in term if c.isalnum()) for term in terms}:
                token = '{\\c%s&}%s{\\r}' % (ass_colour(palette['accent']), token)
            words_out.append(token)
        text = ' '.join(words_out).upper()
        events.append('Dialogue: 0,%s,%s,Main,,0,0,0,,%s' % (_ts(g[0][1]), _ts(g[-1][2]), text))
    Path(path).write_text(chr(10).join(header + events), encoding='utf-8')

