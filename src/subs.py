"""Кинетические субтитры ASS по таймингам озвучки для FFmpeg/libass."""
import math
import unicodedata
from bisect import bisect_right
from functools import lru_cache
from itertools import accumulate
from pathlib import Path

from visual_style import PALETTE, ass_colour

_STOPWORDS = {'the', 'a', 'an', 'of', 'and', 'or', 'to', 'in', 'on', 'for', 'with', 'is', 'at', 'by'}
_MIN_HOLD = .46
_WEAK_WORDS = _STOPWORDS | set('it you your those will are what that this from they can with does their which when these then'.split())
_ESCAPES = str.maketrans({'{': '｛', '}': '｝', '\\': '＼'})


def _ts(t):
    # Округляем до разбиения: 59,999 с должны перейти на следующую минуту.
    h, rest = divmod(max(0, round(t * 100)), 360000)
    m, rest = divmod(rest, 6000)
    s, cs = divmod(rest, 100)
    return '%d:%02d:%02d.%02d' % (h, m, s, cs)


def _clean(text):
    return ''.join(c for c in str(text).casefold() if c.isalnum())


def _safe(text):
    # Экранируем текст до вставки команд ASS, чтобы они сохранили регистр.
    return ' '.join(str(text).split()).upper().translate(_ESCAPES)


@lru_cache(maxsize=512)
def _units(text):
    """Приближённая ширина слова в em для DejaVu Sans Bold."""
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


def _phrase_break(items, pairs, candidates=None):
    """Prefer a new clause. Keep modifiers, quantities and named terms together."""
    def score(i):
        left, right = (_clean(x[0]) for x in items[i-1:i+1])
        if (left, right) in pairs or (left and left[-1].isdigit() and right.isalpha()):
            return -2
        determiners = {'the', 'a', 'an', 'this', 'that', 'these', 'those', 'your', 'our', 'its'}
        if left in determiners or left == 'not':
            return -1
        if items[i-1][0].endswith(('.', '?', '!', ';', ':', ',')):
            return 4
        if right in {'but', 'and', 'or', 'so', 'because', 'while', 'when', 'if', 'which', 'then'}:
            return 3
        if right in determiners:
            return 2
        if left in _STOPWORDS:
            return -1
        return 1 if right in _STOPWORDS else 0
    return max(candidates or range(1, len(items)), key=lambda i: (score(i), i))


def _kinetic_groups(items, group, budget, pairs):
    start = 0
    while start < len(items):
        window = items[start:start + group + 1]
        limit = min(group, len(window))
        while limit > 1 and len(_layout([item[0] for item in window[:limit]], budget)) > 2:
            limit -= 1
        # Keep a quick comma or final orphan with neighbouring words when they fit.
        readable = [i for i in range(1, min(len(window), limit + 1))
                    if window[i][1] - window[0][1] >= _MIN_HOLD
                    and (len(items) - start - i > 1 or items[-1][2] - window[i][1] >= _MIN_HOLD)]
        punctuation = [i for i in readable if window[i-1][0].endswith(('.', '?', '!', ';', ':', ','))]
        if punctuation:
            limit = _phrase_break(window, pairs, punctuation)
        elif limit < len(window) and readable:
            limit = _phrase_break(window, pairs, readable)
        elif limit > 2 and len(items) - start - limit == 1:
            limit -= 1
        yield window[:limit]
        start += limit


def _groups(words, group, budget_for_scene, cuts, coral_ranges, pairs=(), kinetic=False):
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
            punctuation = previous[0].endswith(('.', '?', '!', ';', ':', ','))
            if start - previous[2] > .32 or previous[3:] != item[3:] or (punctuation and not kinetic):
                if kinetic:
                    yield from _kinetic_groups(current, group, budget_for_scene(previous[4]), pairs)
                else:
                    yield current
                current = []
        current.append(item)
        while not kinetic and (len(current) > group or len(_layout([x[0] for x in current], budget_for_scene(scene))) > 2):
            split = _phrase_break(current, pairs)
            yield current[:split]
            current = current[split:]
    if current:
        if kinetic:
            yield from _kinetic_groups(current, group, budget_for_scene(current[0][4]), pairs)
        else:
            yield current


@lru_cache(maxsize=32)
def _colour(value):
    return r'\1c' + ass_colour(value) + '&'


def _word_tags(item, start, duration, terms, palette, pulse=False, stable_width=False, secondary_accent=False, varied_weight=False):
    token, onset, offset, coral, _ = item
    neutral, accent = palette['text'], palette['accent']
    secondary = palette.get('accent_secondary', accent)
    on = min(duration, max(0, round((onset - start) * 1000)))
    if stable_width:
        tint = secondary if coral or secondary_accent else accent
        tags = _colour(tint if pulse else neutral) + r'\fscy100'
        if varied_weight:
            tags += r'\b700' if pulse else r'\b0'
        tags += r'\1a&H40&' if on else r'\1a&H00&'
        if 0 < on < duration:
            tags += r'\t(%d,%d,\1a&H00&)' % (on, min(duration, on + 60))
        span = min(210, duration - on)
        if pulse and span >= 120:
            peak = on + min(75, span // 2)
            tags += r'\t(%d,%d,0.7,\fscy115)\t(%d,%d,1.4,\fscy100)' % (on, peak, peak, on + span)
        return '{' + tags + '}' + token
    key = _clean(token)
    emphasis = bool(key and (key in terms or any(c.isdigit() for c in key)))
    base = secondary if coral else accent if emphasis else neutral
    # При подсветке сохраняем исходный оттенок ключевых слов.
    active = ('#' + ''.join('%02X' % round(.72 * int(base[i:i+2], 16) +
                                         .28 * int(neutral[i:i+2], 16))
                            for i in (1, 3, 5))) if coral or emphasis else accent
    off = min(duration, max(on, round((offset - start) * 1000)))
    # Меняем цвет внутри одной строки ASS, чтобы при смене слова текст не прыгал.
    tags = _colour(active if on == 0 and off > on else base)
    if off > on:
        if on > 0:
            tags += r'\t(%d,%d,%s)' % (on, min(off, on + 45), _colour(active))
        if off < duration:
            tags += r'\t(%d,%d,%s)' % (off, min(duration, off + 80), _colour(base))
    return '{' + tags + '}' + token


def build_ass(words, path, width, height, font_size, margin_v, group=3, keywords=None,
              palette=None, coral_ranges=None, scene_durations=None, centered_scenes=None, keyword_pulse=False, motion_captions=(), varied_weight=False):
    palette = palette or PALETTE
    coral_ranges = [(float(a), float(b)) for a, b in (coral_ranges or [])]
    terms = {_clean(word) for phrase in (keywords or []) for word in str(phrase).split()}
    terms -= _STOPWORDS | {''}
    # В вертикальном видео оставляем больше места под кнопки платформы.
    portrait = height > width
    safe_portrait = portrait and keyword_pulse
    left_margin = round(width * (.07 if safe_portrait else .085 if portrait else .055))
    right_margin = round(width * .19) if safe_portrait else left_margin
    max_width = width - left_margin - right_margin
    if safe_portrait:
        max_width -= round(.025 * width)  # Outline and shadow also occupy the safe area.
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
        (font_size, ass_colour(palette['text']), max(3, font_size * .065), left_margin, right_margin, margin_v),
        '', '[Events]',
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text',
    ]
    # Одни и те же границы нужны при группировке слов и обрезке субтитров на стыках.
    cuts = list(accumulate([row[0] for row in motion_captions] if motion_captions else scene_durations or []))
    pairs = set()
    for phrase in [*(keywords or []), *(row[2] for row in motion_captions)]:
        tokens = [_clean(word) for word in str(phrase).split()]
        pairs.update(zip(tokens, tokens[1:]))
    groups = list(_groups(words, max(1, int(group)), budget_for_scene, cuts, coral_ranges, pairs, keyword_pulse))
    starts = []
    for i, g in enumerate(groups):
        start, scene = g[0][1], g[0][4]
        if keyword_pulse:
            scene_start = cuts[scene - 1] if scene else 0.
            previous_end = groups[i - 1][-1][2] if i else 0.
            start = max(start - .05, scene_start, min(start, previous_end))
        starts.append(start)
    events = []
    for i, g in enumerate(groups):
        start, scene = starts[i], g[0][4]
        last_word_end = max(x[2] for x in g)
        end = last_word_end + .06
        if keyword_pulse:
            end = min(last_word_end + .24, max(last_word_end + .17, start + _MIN_HOLD))
        if scene < len(cuts):
            end = min(end, cuts[scene])
        if i + 1 < len(groups):
            end = min(end, starts[i + 1])
        # После округления до сотых долей секунды соседние метки могут совпасть.
        start, end = round(start * 100) / 100, round(end * 100) / 100
        if end <= start:
            continue
        duration = round((end - start) * 1000)
        entrance = min(160, max(1, duration // 3))
        fade_in, fade_out = min(85, duration // 4), min(60, duration // 5)
        centered = scene in centered_scenes
        default_size = centered_size if centered else font_size
        size = min(default_size, max(1, int(max_width / max(_units(x[0]) for x in g))))
        lines = _layout([x[0] for x in g], max_width / size)
        layer_terms = terms
        pick_top = False
        if motion_captions and scene < len(motion_captions):
            _, zone, subject = motion_captions[scene]
            layer_terms = terms | ({_clean(part) for part in subject.split()} - _WEAK_WORDS - {''})
            pick_top = zone == 'top'
        alignment = 8 if pick_top else 5 if centered else 2
        x, y = width // 2, round(height * .49) if centered else height - margin_v
        if safe_portrait:
            x = (left_margin + width - right_margin) // 2
            if pick_top:
                y = round(height * .14)
            elif motion_captions:
                alignment, y = 2, round(height * .78)
            elif not centered:
                y = min(y, round(height * .78))
        elif motion_captions:
            y = round(height * (.10 if pick_top else .86))
        motion = (r'{\an%d\move(%d,%d,%d,%d,0,%d)\fad(%d,%d)\fs%d'
                  r'\fscx94\fscy94\t(0,%d,\fscx100\fscy100)}' %
                  (alignment, x, y + round(size * .24), x, y, entrance, fade_in, fade_out, size, entrance))
        if keyword_pulse:
            motion = (r'{\an%d\move(%d,%d,%d,%d,0,%d)\fad(%d,%d)\fs%d}' %
                      (alignment, x, y + round(size*.16), x, y, entrance, fade_in, fade_out, size))
        focus = None
        if keyword_pulse:
            keys = [_clean(item[0]) for item in g]
            index = max(range(len(g)), key=lambda j: (keys[j] in layer_terms,
                        any(c.isdigit() for c in keys[j]), len(keys[j]) if keys[j] not in _WEAK_WORDS else 0))
            if keys[index] and keys[index] not in _WEAK_WORDS:
                focus = g[index]
        # Kinetic emphasis preserves an upright baseline: colour and size, never italics.
        tagged = iter(_word_tags(item, start, duration, layer_terms, palette, item is focus, keyword_pulse, i % 2 == 0, varied_weight)
                      for item in g)
        body = r'\N'.join(' '.join(next(tagged) for _ in line) for line in lines)
        events.append('Dialogue: %d,%s,%s,Main,,0,0,0,,%s%s' %
                      (int(keyword_pulse), _ts(start), _ts(end), motion, body))
    Path(path).write_text('\n'.join(header + events) + '\n', encoding='utf-8')
