# Субтитры в формате ASS (вшиваются в видео FFmpeg).
from pathlib import Path

def _ts(t):
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return '%d:%02d:%05.2f' % (h, m, s)

def build_ass(words, path, width, height, font_size, margin_v, group=3):
    header = [
        '[Script Info]', 'ScriptType: v4.00+', 'PlayResX: %d' % width, 'PlayResY: %d' % height, '',
        '[V4+ Styles]',
        'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        # Белый жирный текст с чёрной обводкой, выравнивание по низу, отступ margin_v
        'Style: Main,DejaVu Sans,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,60,60,%d,1' % (font_size, margin_v),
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
        text = ' '.join(x[0] for x in g).upper()
        events.append('Dialogue: 0,%s,%s,Main,,0,0,0,,%s' % (_ts(g[0][1]), _ts(g[-1][2]), text))
    Path(path).write_text(chr(10).join(header + events), encoding='utf-8')

