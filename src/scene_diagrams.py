"""Constrained portrait diagram overlays rendered with the existing ASS pass."""
import re

from subs import _ts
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

            def glyph(x, y, index, offset=0):
                if glyphs:
                    size = width * .056 / 24
                    drawing = re.sub(r'\d+', lambda m: str(round(int(m[0])*size)), GLYPHS[glyphs[index]])
                    emit(r'\an7\pos(%d,%d)\bord0\shad0\1c%s\p1\fad(180,0)' %
                         (width*x, height*y, ass_colour(coral if index == 1 else cyan)), drawing, offset)

            label(.095, .101, {'flow':'FLOW PATH', 'compare':'SIDE BY SIDE', 'layers':'INSIDE THE DEVICE'}[mode],
                  .033, cyan)
            label(.095, .138, heading, .052, palette['text'])
            if mode == 'compare':
                for j, value in enumerate(labels):
                    y = .234 + .138*j
                    rect(.095, y, .78, .104, surface, .16*j)
                    rect(.095, y, .008, .104, cyan if j == 0 else coral, .16*j)
                    glyph(.13, y+.034, j, .16*j)
                    label(.215 if glyphs else .127, y+.031, value, .041, palette['text'], .16*j)
                label(.127, .345, 'VERSUS', .024, palette['muted'], .16)
            else:
                if mode == 'flow':
                    rect(.117, .245, .005, .195, cyan)
                for j, value in enumerate(labels):
                    y = .224 + j*.094
                    x = .155 + (.031*j if mode == 'layers' else 0)
                    rect(x, y, .69, .069, surface, j*.24)
                    rect(x, y, .009, .069, coral if j == 1 else cyan, j*.24)
                    glyph(x+.032, y+.018, j, j*.24)
                    label(x+(.115 if glyphs else .035), y+.018, value, .038, palette['text'], j*.24)
                    if mode == 'flow':
                        label(.094, y+.019, str(j+1), .035, palette['text'], j*.24)
                if mode == 'flow':
                    emit(r'\an7\move(%d,%d,%d,%d,140,%d)\bord0\shad0\1c%s\p1\fad(140,140)' %
                         (width*.113, height*.247, width*.113, height*.443,
                          min(round(duration*900), 2700), ass_colour(coral)),
                         'm 0 0 l 5 0 5 11 0 11')
        start = end
    if events:
        with path.open('a', encoding='utf-8') as overlay:
            overlay.write('\n'.join(events) + '\n')
