"""Constrained portrait diagram overlays rendered with the existing ASS pass."""
import re

from subs import _ts, _units
from visual_terms import terms
from visual_style import ass_colour

# Paths are original silhouettes on a 24-unit grid.
GLYPHS = {
    'air': 'm 1 6 l 15 6 15 2 23 8 15 14 15 10 1 10 m 1 17 l 17 17 17 21 1 21',
    'coil': 'm 2 3 l 22 3 22 10 6 10 6 14 22 14 22 21 2 21 2 18 18 18 18 17 2 17 2 7 18 7 18 6 2 6',
    'room': 'm 1 11 l 12 1 23 11 20 11 20 22 14 22 14 15 10 15 10 22 4 22 4 11',
    'heater': 'm 3 2 l 6 2 6 20 3 20 m 10 2 l 13 2 13 20 10 20 m 17 2 l 20 2 20 20 17 20 m 1 21 l 22 21 22 23 1 23',
    'pump': 'm 2 7 l 13 7 13 3 23 12 13 21 13 17 2 17',
    'fins': 'm 2 2 l 7 2 7 20 2 23 m 10 2 l 15 2 15 20 10 23 m 18 2 l 23 2 23 20 18 23',
    'fluid': 'm 12 1 b 15 6 22 13 22 16 b 22 24 2 24 2 16 b 2 13 9 6 12 1',
}
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 &'./+?–-]{0,24}")


def diagram_spec(scene):
    spec = scene.get('diagram')
    if not isinstance(spec, dict):
        return None
    mode = spec.get('mode')
    labels = spec.get('labels')
    heading = spec.get('heading')
    count = {'flow': 3, 'compare': 2, 'layers': 3}
    if not isinstance(mode, str) or mode not in count or not isinstance(labels, list):
        return None
    if (len(labels) != count[mode] or not all(isinstance(x, str) and LABEL.fullmatch(x) for x in [heading, *labels])
            or len({x.casefold() for x in labels}) != len(labels)):
        return None
    narration = terms(scene.get('narration', ''))
    if not all(terms(label) & narration for label in labels):
        return None
    query = scene.get('visual_query')
    if query and not terms(query) & narration:
        return None
    glyphs = spec.get('icons')
    if (isinstance(glyphs, list) and len(glyphs) == len(labels)
            and all(isinstance(icon, str) and icon in GLYPHS for icon in glyphs)):
        return mode, heading, labels, glyphs
    return mode, heading, labels


def append_diagrams(path, diagrams, durations, width, height, palette):
    events = []
    start = 0.0
    cyan = palette['accent']
    coral = palette['accent_secondary']
    surface = palette['surface']
    for index, duration in enumerate(durations):
        end = start + duration
        spec = diagrams.get(index)
        if spec:
            mode, heading, labels = spec[:3]
            glyphs = spec[3] if len(spec) == 4 else []
            def emit(tags, content, offset=0):
                if _ts(start + offset) < _ts(end):
                    events.append('Dialogue: 0,%s,%s,Main,,0,0,0,,{%s}%s' %
                                  (_ts(start + offset), _ts(end), tags, content))

            def rect(x, y, w, h, color, offset=0):
                emit(r'\an7\pos(%d,%d)\bord0\shad0\1c%s\p1\fad(180,0)' %
                     (width*x, height*y, ass_colour(color)),
                     'm 0 0 l %d 0 %d %d 0 %d' % (width*w, width*w, height*h, height*h), offset)

            def label(x, y, caption, size, color, offset=0):
                emit(r'\an7\pos(%d,%d)\bord0\shad0\1c%s\fs%d\fad(180,0)' %
                     (width*x, height*y, ass_colour(color), width*size), caption, offset)

            def shape(x, y, drawing, scale, color, offset=0):
                drawing = re.sub(r'\d+', lambda m: str(round(int(m[0])*width*scale/24)), drawing)
                emit(r'\an7\pos(%d,%d)\bord0\shad0\1c%s\p1\fad(180,0)' %
                     (width*x, height*y, ass_colour(color)), drawing, offset)

            def centered(x, y, caption, max_width, offset=0):
                words = caption.split()
                lines = [caption]
                if len(words) > 1 and _units(caption.upper()) * .053 > max_width:
                    lines = min(([' '.join(words[:i]), ' '.join(words[i:])] for i in range(1, len(words))),
                                key=lambda candidate: max(_units(line.upper()) for line in candidate))
                size = min(.053, max_width / max(_units(line.upper()) for line in lines))
                emit(r'\an8\pos(%d,%d)\bord0\shad0\1c%s\fs%d\fad(180,0)' %
                     (width*x, height*y, ass_colour(palette['text']), width*size), r'\N'.join(lines), offset)

            rect(0, 0, 1, 1, palette['background'])
            label(.095, .106, heading, min(.069, .80 / _units(heading.upper())), palette['text'])
            if mode == 'compare':
                for j, value in enumerate(labels):
                    x = .12 + .39*j
                    offset = .33*j
                    color = cyan if j == 0 else coral
                    if glyphs:
                        shape(x+.058, .247, GLYPHS[glyphs[j]], .20, color, offset)
                    rect(x, .396, .31, .004, color, offset)
                    centered(x+.155, .42, value, .33, offset)
                rect(.468, .231, .002, .251, surface)
            else:
                arrow = 'm 10 0 l 14 0 14 12 22 12 12 24 2 12 10 12'
                for j, value in enumerate(labels):
                    y = .211 + .129*j
                    x = .245 + (.051*j if mode == 'layers' else 0)
                    offset = j*.35
                    color = coral if j == 1 else cyan
                    if j and mode == 'flow':
                        shape(.124, y-.043, arrow, .047, cyan, offset)
                    if glyphs:
                        shape(x-.151, y, GLYPHS[glyphs[j]], .117, color, offset)
                    else:
                        label(x-.147, y+.01, str(j+1), .060, color, offset)
                    label(x, y+.012, value, min(.058, (.86-x)/_units(value.upper())),
                          palette['text'], offset)
                    if mode == 'layers':
                        rect(x, y+.057, .34, .006, color, offset)
        start = end
    if events:
        with path.open('a', encoding='utf-8') as overlay:
            overlay.write('\n'.join(events) + '\n')
