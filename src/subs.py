"""Kinetic ASS captions, burnt in by FFmpeg/libass, using TTS word timings."""
import math
import unicodedata
from bisect import bisect_right
from itertools import accumulate
from pathlib import Path

from visual_style import PALETTE, ass_colour

_STOPWORDS = {'the', 'a', 'an', 'of', 'and', 'or', 'to', 'in', 'on', 'for', 'with', 'is', 'at', 'by'}


def _ts(t):
    # Round first, so 59.999s becomes 1:00.00 rather than an invalid 0:60.00.
    h, rest = divmod(max(0, round(t * 100)), 360000)
    m, rest = divmod(rest, 6000)
    s, cs = divmod(rest, 100)
    return '%d:%02d:%02d.%02d' % (h, m, s, cs)


def _clean(text):
    return ''.join(c for c in str(text).casefold() if c.isalnum())


def _safe(text):
    # Uppercase only the visible text, never the case-sensitive ASS commands.
    # Fullwidth equivalents keep literal braces/backslashes from becoming commands.
    return ' '.join(str(text).split()).upper().translate(str.maketrans({
        '{': '｛', '}': '｝', '\\': '＼',
    }))


def _units(text):
    """Conservative approximate DejaVu Sans Bold glyph widths (in em)."""
    return sum(0.35 if c in " .,:;!I'|" else 1.08 if c in 'MW@%&' or
               unicodedata.east_asian_width(c) in ('F', 'W') else 0.82 for c in text)


def _layout(tokens, budget):
    lines, units = [[]], 0.0
    for token in tokens:
        size = _units(token)
        if lines[-1] and units + .35 + size > budget:
            lines.append([])
            units = 0.0
        units += size + (.35 if lines[-1] else 0)
        lines[-1].append(token)
    return lines


def _groups(words, group, budget_for_scene, scene_durations, coral_ranges):
    cuts = list(accumulate(scene_durations or []))
    current = []
    for word, start, end in words:
        start, end = float(start), float(end)
        token = _safe(word)
        if not token or not math.isfinite(start) or not math.isfinite(end):
            continue
        start = max(0.0, start)
        end = max(start + .01, end)
        coral = any(a <= start < b for a, b in coral_ranges)
        scene = bisect_right(cuts, start)
        item = (token, start, end, coral, scene)
        if current:
            previous = current[-1]
            would_wrap = len(_layout([x[0] for x in current] + [token], budget_for_scene(scene))) > 2
            if (len(current) >= group or start - previous[2] > .32
                    or previous[0].endswith(('.', '?', '!', ';'))
                    or previous[3:] != item[3:] or would_wrap):
                yield current
                current = []
        current.append(item)
    if current:
        yield current


def _colour(value):
    return r'\1c' + ass_colour(value) + '&'


def _word_tags(item, start, duration, terms, palette):
    token, onset, offset, coral, _ = item
    key = _clean(token)
    emphasis = bool(key and (key in terms or any(c.isdigit() for c in key)))
    neutral = palette['text']
    accent = palette['accent']
    secondary = palette.get('accent_secondary', accent)
    base = secondary if coral else accent if emphasis else neutral
    # Key words remain visibly cyan/coral even while they are spoken.
    active = ('#' + ''.join('%02X' % round(.72 * int(base[i:i+2], 16) +
                                         .28 * int(neutral[i:i+2], 16))
                            for i in (1, 3, 5))) if coral or emphasis else accent
    on = min(duration, max(0, round((onset - start) * 1000)))
    off = min(duration, max(on, round((offset - start) * 1000)))
    # Colour changes with the spoken word; all other words retain a stable layout.
    # A brief transition is smoother than flickering between entire caption events.
    tags = _colour(active if on == 0 and off > on else base)
    if off > on:
        if on > 0:
            tags += r'\t(%d,%d,%s)' % (on, min(off, on + 45), _colour(active))
        if off < duration:
            tags += r'\t(%d,%d,%s)' % (off, min(duration, off + 80), _colour(base))
    return '{' + tags + '}' + token


def build_ass(words, path, width, height, font_size, margin_v, group=3, keywords=None,
              palette=None, coral_ranges=None, scene_durations=None, centered_scenes=None):
    palette = palette or PALETTE
    coral_ranges = [(float(a), float(b)) for a, b in (coral_ranges or [])]
    terms = {_clean(word) for phrase in (keywords or []) for word in str(phrase).split()}
    terms -= _STOPWORDS | {''}
    # Shorts leave more room at the right edge for platform UI.
    horizontal_margin = round(width * (.085 if height > width else .055))
    max_width = width - 2 * horizontal_margin
    centered_scenes = set(centered_scenes or ())
    centered_size = round(font_size * 1.18)

    def budget_for_scene(scene):
        return max_width / (centered_size if scene in centered_scenes else font_size)
    header = [
        '[Script Info]', 'ScriptType: v4.00+', 'WrapStyle: 2',
        'PlayResX: %d' % width, 'PlayResY: %d' % height, '',
        '[V4+ Styles]',
        'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        'Style: Main,DejaVu Sans,%d,%s,&H00FFFFFF,&H00101818,&H90000000,-1,0,0,0,100,100,0,0,1,%.1f,3,2,%d,%d,%d,1' %
        (font_size, ass_colour(palette['text']), max(3, font_size * .065), horizontal_margin, horizontal_margin, margin_v),
        '', '[Events]',
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text',
    ]
    groups = list(_groups(words, max(1, int(group)), budget_for_scene, scene_durations, coral_ranges))
    events = []
    for i, g in enumerate(groups):
        start = g[0][1]
        end = max(x[2] for x in g) + .06
        if scene_durations and g[0][4] < len(scene_durations):
            end = min(end, sum(scene_durations[:g[0][4] + 1]))
        if i + 1 < len(groups):
            end = min(end, groups[i + 1][0][1])
        # ASS has centisecond precision; pathological duplicate/overlapping timestamps
        # should not create an invalid duration or overlapping display.
        start, end = round(start * 100) / 100, round(end * 100) / 100
        if end <= start:
            continue
        duration = round((end - start) * 1000)
        entrance = min(160, max(1, duration // 3))
        fade_in, fade_out = min(85, duration // 4), min(60, duration // 5)
        centered = g[0][4] in centered_scenes
        default_size = centered_size if centered else font_size
        size = min(default_size, max(1, int(max_width / max(_units(x[0]) for x in g))))
        lines = _layout([x[0] for x in g], max_width / size)
        alignment = 5 if centered else 2
        x, y = width // 2, round(height * .49) if centered else height - margin_v
        motion = (r'{\an%d\move(%d,%d,%d,%d,0,%d)\fad(%d,%d)\fs%d'
                  r'\fscx94\fscy94\t(0,%d,\fscx100\fscy100)}' %
                  (alignment, x, y + round(size * .24), x, y, entrance, fade_in, fade_out, size, entrance))
        tagged = iter(_word_tags(item, start, duration, terms, palette) for item in g)
        body = r'\N'.join(' '.join(next(tagged) for _ in line) for line in lines)
        events.append('Dialogue: 0,%s,%s,Main,,0,0,0,,%s%s' % (_ts(start), _ts(end), motion, body))
    Path(path).write_text('\n'.join(header + events) + '\n', encoding='utf-8')
