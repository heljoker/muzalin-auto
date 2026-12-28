"""Brief phrase-led typography, using the same word clock as the ASS captions."""
from pathlib import Path
import re

from subs import _safe, _ts, _units
from visual_style import ass_colour

VARIANTS = {'sequence', 'emphasis'}


def select_type(variant, words, start, end):
    if not isinstance(variant, str) or variant not in VARIANTS or not 1 <= end-start <= 2.75:
        return ()
    selected = tuple((token, t0) for token, t0, t1 in words
                     if start-1e-6 <= t0 < end-1e-6 and t1 <= end+1e-6)
    if not 2 <= len(selected) <= 4 or end-selected[-1][1] < .25:
        return ()
    if any(not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.,%+’'?-]{0,13}", word) for word, _ in selected):
        return ()
    return selected


def append_type(path, visuals, width, height, palette):
    path = Path(path)
    rows = []
    for variant, words, end in visuals:
        focus = next((i for i, (token, _) in enumerate(words) if any(c.isdigit() for c in token)),
                     len(words)-1)
        for i, (word, start) in enumerate(words):
            x = round(width*.47)
            y = round(height*(.265+i*.09))
            text = _safe(word)
            scale = 120 if variant == 'emphasis' and i == focus else 100
            size = min(round(width*.095), int(width*.66 / (max(1, _units(text))*scale/100)))
            if width > height:
                size = min(size, round(height * .063))
            colour = ass_colour(palette['accent_secondary' if i == focus else 'accent'])
            tags = (r'\an5\pos(%d,%d)\fs%d\1c%s\alpha&H00&\fad(60,55)' % (x, y, size, colour))
            if scale != 100:
                tags += r'\fscx92\fscy92\t(0,75,\fscx120\fscy120)\t(75,205,\fscx100\fscy100)'
            rows.append(f'Dialogue: 2,{_ts(start)},{_ts(end)},Main,,0,0,0,,{{{tags}}}{text}')
            if i and variant == 'sequence':
                top = round(height*(.265+(i-.58)*.09))
                bottom = round(height*(.265+(i-.42)*.09))
                draw = (r'{\an7\pos(%d,%d)\p1\bord0\shad0\1c%s}' %
                        (x, top, ass_colour(palette['accent_secondary'])))
                stem = bottom-top
                rows.append(f'Dialogue: 0,{_ts(start)},{_ts(end)},Main,,0,0,0,,'
                            f'{draw}m -2 0 l 2 0 2 {stem} 7 {stem} 0 {stem+7} -7 {stem} -2 {stem}')
    if rows:
        with path.open('a', encoding='utf-8') as target:
            target.write('\n'.join(rows)+'\n')
