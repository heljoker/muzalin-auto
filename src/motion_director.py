"""Author motion on the word clock before requesting any artwork."""
from shot_beats import normalize

VERSION = 5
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


_STYLE = (
    'Vertical hand-painted anime film cel, crisp ink and two-tone shadows, '
    'petrol teal, warm amber rim light and coral accents. Same adult technician '
    'with navy bob, coral clip and coral jacket across human shots. '
    'Preserve device shape and screen direction. No lettering. '
    'Keep face and main subject visible on the plate for editorial reveals. '
)


def _windows(beats, events, fps):
    """Cover transitions and QA samples on the global clock, including split words."""
    checks = sample_frames(events, fps) if events else set()
    offset = 0
    windows = []
    for beat in beats:
        end = offset + beat['frames']
        active = any(offset <= f < end for f in checks)
        if events:
            active |= any(offset < right and end > left for left, right in (
                (events['rise'], events['stop'] + .32*fps),
                (events['drain'], events['drain'] + 1.8*fps)))
        windows.append((offset, active))
        offset = end
    # Extend backwards to show power reaching the valve only if the duration budget permits.
    remaining = offset - 2*sum(b['frames'] for b, (_, active) in zip(beats, windows) if active)
    if events:
        for i in reversed(range(1, len(beats))):
            start, active = windows[i]
            length = beats[i]['frames']
            if not active and start < events['rise'] and start + length > events['rise'] - 4*fps:
                if 2*length >= remaining:
                    break
                windows[i] = (start, True)
                remaining -= 2*length
    return windows


def _check_mix(beats):
    total = sum(b['frames'] for b in beats)
    diagram = sum(b['frames'] for b in beats if b['kind'] == 'mechanism')
    if not total or beats[0]['kind'] == 'mechanism' or diagram*2 >= total:
        raise ValueError('Нужны аниме-вступление и более половины хронометража без схем')


_EDITORIAL = {
    'reveal': 'Reveal a contrasting ink outline or highlight around the visible detail.',
    'cutaway': 'Wipe in a magnified anime inset of the same visible detail, left to right.',
    'explode': 'Slide a framed detail inset to the right within its box. Keep the actual part fixed.',
}


# The narrator need not describe the technician's gestures. They must never
# imply a new state of the device or overwrite an action timed to a verb.
GESTURES = {
    'character_nod': 'Nod toward the subject. Isolate the head, neck joint at (50%,85%).',
    'character_lean': 'Lean in to inspect. Isolate the waist-up technician, hips at (50%,90%).',
    'character_blink': 'Keep the open eyes on the plate. Register closed eyelids and skin over both eyes.',
    'hand_point': 'Point to the subject. Isolate the pointing forearm, elbow at (20%,70%).',
    'hand_reach': 'Reach right toward the subject without pressing. Isolate the hand and sleeve.',
    'object_lift': 'Raise a handheld sample for inspection. Isolate hand and sample together.',
    'object_turn': 'Tilt a handheld sample for inspection. Isolate hand and sample, wrist at (50%,75%).',
}
CHARACTER = {k for k in GESTURES if not k.startswith('object_')}
EDITORIAL = set(_EDITORIAL)

# Only literal, affirmative demonstrations. Match the complete subject and
# predicate in one timed shot so an unrelated verb cannot trigger an insert.
RIGS = {
    'heat_spread': ('heat', {'spreads', 'travels', 'flows', 'moves'}),
    'water_jet': ('water', {'sprays', 'jets', 'squirts'}),
    'rotor': ('rotor', {'turns', 'spins', 'rotates'}),
    'current': ('current', {'flows', 'passes', 'travels'}),
}


def rig_for(line):
    words = normalize(line).split()
    if set(words) & {'not','no','never','cannot','doesn','isn','unless','if','without',
                     'whether','stops','might','could','would','may','can','fails'}:
        return None
    for kind, (subject, actions) in RIGS.items():
        for i, word in enumerate(words[:-1]):
            if word == subject and words[i+1] in actions:
                return kind, i
    return None


def verify_rig(beat):
    match = rig_for(beat['line'])
    if not match:
        raise ValueError('Нет действия для технической вставки')
    kind, i = match
    tokens = normalize(beat['line']).split()
    if (beat['rig'] != {'type': kind} or beat['subject'] != tokens[i]
            or beat['action'] != tokens[i+1] or beat['caption_zones'] != ['bottom']
            or beat['frames'] - round(beat['cue'] * beat['fps']) < 8):
        raise ValueError('Техническая вставка не соответствует словам')


def _gesture(beat, kind):
    beat.update(kind=kind, cue=0.)
    blink = kind == 'character_blink'
    if blink:
        # Only count the short lid movement, not the surrounding open-eye hold.
        beat['cue'] = (beat['frames'] - blink_frames(beat['frames'], beat['fps'])) // 2 / beat['fps']
    beat['art'] = ('Anime cel, same navy bob technician, coral jacket. ' + GESTURES[kind] +
                   ' Separate transparent RGBA PNG in caption-safe travel box. '
                   'No duplicate on plate. Preserve device state. No text.')


def blink_frames(frames, fps):
    return min(frames, max(8, round(.30*fps)))


def _editorial(beat, kind):
    beat.update(kind=kind, cue=0.)
    beat['art'] = (beat.get('art') or _STYLE) + ' ' + _EDITORIAL[kind] + (
        ' Supply only the overlay as a separate transparent RGBA PNG layer, off the caption band. '
        'Keep the subject on the plate. No invented internals or physical motion.')


def direct(scenes, data, cfg, *, checkpoint_dir=None):
    from build import FPS
    from semantic_motion import serialize
    events = float_events(data['words'], FPS)
    beats = serialize(scenes, data['durs'], data['words'],
                      dict(cfg, _local_motion_only=True, _float_sequence=True) if events else cfg, private=True,
                      shorts=True, checkpoint_dir=checkpoint_dir)
    for i, (beat, (offset, active)) in enumerate(zip(beats, _windows(beats, events, FPS))):
        if active:
            beat.update(kind='mechanism', cue=0., caption_zones=['bottom'],
                        rig=dict(type='float_switch', offset=offset, events=events),
                        background_group='float_switch',
                        art=_STYLE + 'Reuse one empty steel dishwasher interior. '
                        'Leave the center clear for the animated assembly.')
            continue
        view = ('Open on her surprised reaction beside the device, with the subject visible.'
                if not i else ('Macro detail.', 'Over her shoulder.', 'Detail in context.',
                               'Reaction in context.')[i % 4])
        if events:
            sec = offset / FPS
            if not i:
                view = 'Open on her surprised reaction beside the open dishwasher. Show the empty steel tub.'
            elif sec < 7:
                view = 'At the open dishwasher, inspect the bottom rack and plates.'
            elif 7 <= sec < 15:
                view = 'Under the rack, examine a coral float dome and its stem.'
            elif offset < events['drain'] and offset >= events['stop']:
                view = 'Close-up on the silent water inlet above the full tub.'
            elif events['drain'] < offset < events['start']:
                view = 'Flashlight reveals a yellow plastic chip wedged under the raised coral dome.'
            elif events['start'] <= offset < events['dry']:
                view = 'Start button lit, inlet dry. Same kitchen and dishwasher.'
            elif offset >= events['dry']:
                view = ('Dry tub and mesh filter detail.' if sec < events['dry']/FPS + 7
                        else 'She smiles holding the tiny yellow chip beside the dishwasher.')
        if beat['kind'] != 'mechanism':
            beat['art'] = _STYLE + view + ' Match the narrated subject. Vary framing from the last shot.'
    if events or needs_review(beats):
        # The renderer also rotates through four reveal masks by shot index.
        for i, beat in enumerate(beats):
            if beat['kind'] == 'hold' and beat['frames'] >= 8:
                _editorial(beat, 'reveal' if events or i % 3 != 1 else 'cutaway')
    _check_mix(beats)
    return beats


def physical_kinds():
    from semantic_motion import KINDS
    return (set(KINDS) - {'hold', 'pulse', 'transfer'}) | GESTURES.keys() | {'mechanism'}


def _motion_stats(beats, *, physical=False):
    animated = physical_kinds()
    if not physical:
        animated |= EDITORIAL | {'pulse', 'transfer'}
    total = moving = gap = longest = 0
    for beat in beats:
        frames, fps = beat['frames'], beat['fps']
        total += frames
        # Camera motion and unknown effects do not interrupt a static interval.
        active = frames - round(beat['cue'] * fps) if beat['kind'] in animated else 0
        if not 8 <= active <= frames and beat['kind'] != 'mechanism':
            active = 0
        gap += (frames - active) / fps
        longest = max(longest, gap)
        if active:
            window = blink_frames(active, fps) if beat['kind'] == 'character_blink' else active
            moving += window
            gap = (active - window) / fps
            longest = max(longest, gap)
    return moving / total if total else 0., longest


def coverage(beats, *, physical=False):
    return _motion_stats(beats, physical=physical)[0]


def needs_review(beats, *, physical=False):
    from short_visual_standard import is_v6, validate
    if is_v6(beats):
        try:
            validate(beats)
        except (ValueError, KeyError, TypeError):
            return True
        return False
    fraction, longest = _motion_stats(beats, physical=physical)
    # A single-shot repair may start late to match the spoken verb.
    return not fraction or longest > 2 or (len(beats) > 1 and fraction < MIN_FRACTION)


def apply_direction(beats, edits, *, physical=False):
    """Bind reviewed staging without allowing changes to speech or mechanical claims."""
    from short_visual_standard import is_v6, apply
    if is_v6(beats):
        return apply(beats, edits)
    if not isinstance(edits, list) or len(edits) > len(beats) or not (edits or physical):
        raise ValueError('Некорректное число поправок')
    out = [dict(b) for b in beats]
    seen = set()
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) not in ({'shot', 'kind'}, {'shot', 'kind', 'subject', 'action'}):
            raise ValueError('Недопустимые поля поправки')
        i, kind = edit['shot'], edit['kind']
        if (type(i) is not int or not 0 <= i < len(out) or i in seen
                or not isinstance(kind, str) or out[i]['frames'] < 8):
            raise ValueError('Недопустимая поправка движения')
        seen.add(i)
        source = out[i]['kind']
        # Spoken spans are verified again at render time. Keep visual direction
        # separate so a cross-shot description cannot rewrite narration or rigs.
        if 'subject' in edit:
            if (not physical or out[i].get('director_version') != 5
                    or out[i].get('rig') or kind not in GESTURES):
                raise ValueError('Visual direction requires a Smart v5 gesture')
            for field, limit in (('subject', 80), ('action', 320)):
                value = edit[field]
                if (not isinstance(value, str) or not 1 <= len(value) <= limit
                        or not value.isprintable() or value != value.strip()):
                    raise ValueError('Invalid visual ' + field)
                out[i]['visual_' + field] = value
        if source in EDITORIAL | {'hold', 'pulse', 'transfer'} and kind in GESTURES:
            _gesture(out[i], kind)
            if 'subject' in edit:
                out[i]['art'] += f" Visual subject: {edit['subject']}. Staging: {edit['action']}"
        elif source == 'hold' and kind in EDITORIAL:
            _editorial(out[i], kind)
        else:
            raise ValueError('Недопустимая поправка движения')
    if physical:
        _check_mix(out)
        if len(out) >= 10 and any(b.get('director_version') == 5 for b in out):
            kinds = [b['kind'] for b in out]
            for kind in GESTURES:
                if kinds.count(kind)*5 > len(out) or any(
                        kinds[i:i+3] == [kind]*3 for i in range(len(out)-2)):
                    raise ValueError('Повторяется жест: ' + kind)
    if needs_review(out, physical=physical):
        raise ValueError('Недостаточное покрытие анимацией')
    return out


def validate_bound(beats, words, fps):
    from short_visual_standard import is_v6, validate
    if is_v6(beats):
        validate(beats)
        return
    if needs_review(beats):
        raise ValueError('План требует повторной режиссуры')
    events = float_events(words, fps)
    # Previously approved v2 orders start with the full-length assembly.
    legacy = events and beats[0].get('_legacy_motion') and beats[0].get('rig')
    if not legacy:
        _check_mix(beats)
    for beat, (offset, active) in zip(beats, _windows(beats, events, fps)):
        if legacy:
            active = offset <= events['dry']
        expected = dict(type='float_switch', offset=offset, events=events) if active else None
        if not events and (beat.get('rig') or {}).get('type') in RIGS and beat['kind'] == 'mechanism':
            verify_rig(beat)
            continue
        if beat.get('rig') != expected or (beat['kind'] == 'mechanism') != bool(expected):
            raise ValueError('Действия механизма не совпадают с озвучкой')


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
