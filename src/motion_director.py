"""Shorts only. Author motion on the word clock before requesting any artwork."""
from shot_beats import normalize

VERSION = 2
MIN_FRACTION = .70

# Ordered evidence, index of the word triggering the action, in the approved voice.
_FLOAT = (
    ('rise', 'water rises too high', 1), ('lift', 'lifts the float', 0),
    ('open', 'switch breaks the circuit', 1), ('close', 'valve closes', 1),
    ('stop', 'water stops flowing', 1), ('drain', 'water drains away', 1),
    ('stuck', 'still up', 1), ('jam', 'plastic wedged under', 0),
    ('start', 'press start', 1), ('dry', 'tub stays dry', 2),
)


def float_events(words, fps):
    tokens = [(w, ts) for token, ts, _ in words for w in normalize(token).split()]
    names = [w for w, _ in tokens]
    if not {'dishwasher', 'float', 'switch', 'rack'} <= set(names):
        return None
    events, cursor = {}, 0
    for name, phrase, trigger in _FLOAT:
        parts = phrase.split()
        i = next((i for i in range(cursor, len(names))
                  if names[i:i+len(parts)] == parts), None)
        if i is None or set(names[max(0, i-2):i]) & {'never', 'not', 'doesn', 'cannot'}:
            return None
        events[name] = round(tokens[i+trigger][1]*fps)
        cursor = i + len(parts)
    # This cutaway requires time to show each causal transition.
    times = list(events.values())
    if times[0] < 12*fps or any(b-a < fps*gap for a,b,gap in zip(
            times, times[1:], (1, 1.55, .55, .95, .4, 1.85, .3, .5, .5))):
        return None
    return events


def direct(scenes, data, cfg):
    from build import FPS
    from semantic_motion import serialize
    events = float_events(data['words'], FPS)
    beats = serialize(scenes, data['durs'], data['words'],
                      dict(cfg, _local_motion_only=True) if events else cfg, private=True)
    if events:
        offset = 0
        for beat in beats:
            if offset <= events['dry']:
                # One static clean plate, many independently timed views of the same assembly.
                beat.update(kind='mechanism', cue=0., caption_zones=['bottom'],
                            rig=dict(type='float_switch', offset=offset, events=events),
                            background_group='float_switch',
                            art='Reuse ONE clean studio background, no hardware or text. '
                                'The dishwasher assembly, water and contacts are rendered in SVG.')
            offset += beat['frames']
    return beats


def coverage(beats):
    total = sum(b['frames'] for b in beats)
    moving = sum(max(0, b['frames'] - round(b['cue']*b['fps']))
                 for b in beats if b['kind'] != 'hold')
    return moving / total if total else 0.


def needs_review(beats):
    if not beats or not any(b['kind'] != 'hold' for b in beats):
        return True
    # Short synthetic samples and single-shot repairs are tested separately.
    return sum(b['duration'] for b in beats) >= 20 and coverage(beats) < MIN_FRACTION


def apply_direction(beats, edits):
    """Codex may reveal a named layer. It cannot change timing or invent physical actions."""
    if not isinstance(edits, list) or not 1 <= len(edits) <= len(beats):
        raise ValueError('Некорректное число поправок')
    out = [dict(b) for b in beats]
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {'shot', 'kind'}:
            raise ValueError('Недопустимые поля поправки')
        i = edit['shot']
        if (type(i) is not int or not 0 <= i < len(out) or out[i]['kind'] != 'hold'
                or edit['kind'] not in ('cutaway', 'explode', 'reveal')):
            raise ValueError('Недопустимая поправка движения')
        out[i]['kind'] = edit['kind']
        out[i]['cue'] = 0.
    if needs_review(out):
        raise ValueError('Недостаточное покрытие анимацией')
    return out


def validate_bound(beats, words, fps):
    if needs_review(beats):
        raise ValueError('План требует повторной режиссуры')
    events = float_events(words, fps)
    offset = 0
    for beat in beats:
        expected = (dict(type='float_switch', offset=offset, events=events)
                    if events and offset <= events['dry'] else None)
        if beat.get('rig') != expected or (beat['kind'] == 'mechanism') != bool(expected):
            raise ValueError('Действия механизма не совпадают с озвучкой')
        offset += beat['frames']


def sample_frames(events, fps):
    checks = {'rise': (0,), 'lift': (-.1, 0), 'open': (-.1, 0, .45),
              'close': (-.1, .9), 'stop': (-.1, .32), 'drain': (0, 1.8), 'start': (.3,)}
    return {(events[name]+round(delay*fps))//2*2
            for name, delays in checks.items() for delay in delays}


def verify_float(samples, events, fps):
    """Check the rendered assembly at fixed locations before captions, even across cuts."""
    from PIL import ImageChops

    def at(event, seconds=0):
        index = (events[event]+round(seconds*fps))//2*2
        if index not in samples:
            raise ValueError('Не хватает контрольных кадров механизма')
        return samples[index]

    def region(image, box):
        x1,y1,x2,y2 = box
        return image.crop((round(x1*image.width/720),round(y1*image.height/1280),
                           round(x2*image.width/720),round(y2*image.height/1280)))

    def top(image, water=False):
        x1,x2 = (294,335) if water else (415,478)
        part = region(image,(x1,465,x2,734))
        for y in range(part.height):
            pixels = [part.getpixel((x,y)) for x in range(part.width)]
            if water:
                count = sum(r<115 and g>110 and b>150 for r,g,b in pixels)
            else:
                count = sum(r>190 and g<185 and b<150 for r,g,b in pixels)
            if count >= part.width/2:
                return y*1280/image.height
        return None

    for event, delay, box in [('open', .45, (378,810,530,890)),
                              ('close', .9, (147,334,214,411)),
                              ('stop', .32, (218,457,272,552))]:
        a,b = (region(at(event,s),box) for s in (-.1,delay))
        hist = ImageChops.difference(a,b).convert('L').histogram()
        if sum(hist[22:]) < .025*a.width*a.height:
            raise ValueError('Нет движения механизма: '+event)
    low, high, drained, retry = [top(at(k,s)) for k,s in (
        ('lift',-.1), ('open',0), ('drain',1.8), ('start',.3))]
    before, during, full, empty = [top(at(k,s), True) for k,s in (
        ('rise',0), ('lift',0), ('drain',0), ('drain',1.8))]
    if (None in (low, high, drained, retry, before, during, full)
            or not 85 <= low-high <= 120 or max(abs(high-drained),abs(high-retry)) > 10
            or before-during < 25 or during-full < 60 or empty is not None):
        raise ValueError('Проверка уровня воды или заклинивания поплавка не пройдена')
