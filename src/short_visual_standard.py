"""Shorts v6: static illustrated cuts, 2–3 evidence-bound animated inserts."""
from itertools import groupby
import re

from shot_beats import normalize

VERSION = 6
INSERTS = {'ferrite_filter', 'ferrite_trace', 'infographic'}


def is_v6(beats):
    return any(b.get('director_version') == VERSION for b in beats)


def plan(scenes, data, cfg):
    from semantic_motion import serialize
    from motion_director import _STYLE
    beats = serialize(scenes, data['durs'], data['words'],
                      dict(cfg, _local_motion_only=True), private=True, shorts=True)
    views = ('Wide environmental context.', 'Macro detail.', 'Over-the-shoulder view.',
             'Close view of subject in context.')
    for i, b in enumerate(beats):
        b.pop('rig', None)
        b.pop('background_group', None)
        b.update(director_version=VERSION, kind='hold', cue=0., caption_zones=['top','bottom'],
                 art=_STYLE + views[i % len(views)] +
                 ' Draw one complete static illustration matching the spoken meaning. '
                 'No isolated limbs, duplicate figures, simulated camera or motion layers.')
    return beats


def _span(text, phrase):
    return bool(phrase and re.search(r'\b' + re.escape(phrase) + r'\b', text))


def _spec(spec, lines):
    spoken = normalize(' '.join(lines))
    if not isinstance(spec, dict):
        raise ValueError('Missing technical insert')
    kind = spec.get('type')
    if kind == 'ferrite_filter' and set(spec) == {'type'}:
        evidence = ('impedance varies with frequency', 'high frequency noise', 'useful signal')
    elif kind == 'ferrite_trace' and set(spec) == {'type'}:
        evidence = ('375 megahertz', 'thirteen decibels', 'five centimeter trace',
                    'just two on a twenty centimeter trace')
    elif set(spec) == {'type'}:
        from motion_director import rig_for, RIGS
        if kind in RIGS and any((rig_for(line) or (None,))[0] == kind for line in lines):
            return
        raise ValueError('Technical mechanism lacks an affirmative spoken action')
    elif kind == 'infographic' and set(spec) == {'type','phrases'}:
        phrases = spec['phrases']
        if (not isinstance(phrases, list) or not 2 <= len(phrases) <= 3
                or any(not isinstance(p,str) or not 3 <= len(p) <= 42
                       or not p.isprintable() or not 2 <= len(normalize(p).split()) <= 7
                       or not _span(spoken, normalize(p)) for p in phrases)
                or len(set(map(normalize, phrases))) != len(phrases)):
            raise ValueError('Infographic phrases must be distinct spoken facts')
        positions = [spoken.index(normalize(p)) for p in phrases]
        if positions != sorted(positions):
            raise ValueError('Infographic phrases must retain spoken order')
        return
    else:
        raise ValueError('Unknown technical insert')
    if not all(_span(spoken, p) for p in evidence):
        raise ValueError('Technical insert lacks narrated evidence')


def _group(beats, start, end, spec):
    # Both ends exclusive of opening/ending; groups span real speech cuts.
    if (type(start) is not int or type(end) is not int
            or not 0 < start < end < len(beats)):
        raise ValueError('Invalid technical insert span')
    selected = beats[start:end]
    if any(b['kind'] != 'hold' for b in selected):
        raise ValueError('Overlapping technical insert')
    _spec(spec, [b['line'] for b in selected])
    total = sum(b['frames'] for b in selected)
    offset = 0
    for b in selected:
        b.pop('visual_subject', None)
        b.pop('visual_action', None)
        # Metadata is constructed, never supplied by a model.
        b.update(kind='mechanism', cue=0., caption_zones=['bottom'],
                 rig=dict(spec, offset=offset, total_frames=total),
                 background_group=f'insert-{start}',
                 art='Static empty branded anime background; clean dark petrol area '
                     'with no mechanism, lettering, person or sprite in the central area. '
                     'Remotion draws the complete technical explanation.')
        offset += b['frames']


def apply(beats, edits):
    if (not isinstance(edits,list) or len(edits) > len(beats)
            or not all(b.get('director_version') == VERSION and b['kind']=='hold' for b in beats)):
        raise ValueError('Invalid Shorts v6 direction')
    out = [dict(b) for b in beats]
    seen = set()
    for e in edits:
        if not isinstance(e, dict):
            raise ValueError('Invalid direction row')
        if set(e) == {'start','end','rig'}:
            _group(out, e['start'], e['end'], e['rig'])
            continue
        if set(e) != {'shot','kind','subject','action'} or e['kind'] != 'hold':
            raise ValueError('Shorts v6 does not animate characters or static artwork')
        i = e['shot']
        if type(i) is not int or not 0 <= i < len(out) or i in seen or out[i]['kind'] != 'hold':
            raise ValueError('Invalid static shot direction')
        for field, cap in (('subject',80), ('action',320)):
            v = e[field]
            if not isinstance(v,str) or not 1 <= len(v) <= cap or not v.isprintable() or v != v.strip():
                raise ValueError('Invalid illustration direction')
            out[i]['visual_'+field] = v
        out[i]['art'] += f" Visible subject: {e['subject']}. Still composition: {e['action']}"
        seen.add(i)
    validate(out)
    return out


def validate(beats):
    if (not beats or not all(b.get('director_version') == VERSION and
            b['kind'] in ('hold','mechanism') and b['cue'] == 0 and
            type(b['frames']) is int and b['frames'] > 0 and
            b['frames'] <= 3*b['fps']+1 for b in beats)
            or beats[0]['kind'] != 'hold' or beats[-1]['kind'] != 'hold'):
        raise ValueError('Shorts v6 requires static opening and ending, no gestures')
    total, moving, groups = sum(b['frames'] for b in beats),0,set()
    static_directions = set()
    for name, run in groupby(beats, key=lambda b: b.get('background_group')):
        rows = list(run)
        if name is None:
            for b in rows:
                if b['kind'] != 'hold' or b.get('rig'):
                    raise ValueError('Static illustration cannot have motion')
                subject, action = b.get('visual_subject'), b.get('visual_action')
                if (not isinstance(subject,str) or not subject.strip() or len(subject)>80
                        or not isinstance(action,str) or not action.strip() or len(action)>320
                        or not subject.isprintable() or not action.isprintable()):
                    raise ValueError('Every static shot needs specific reviewed composition')
                key = (normalize(subject),normalize(action))
                if key in static_directions:
                    raise ValueError('Repeated static composition')
                static_directions.add(key)
            continue
        if not isinstance(name,str) or not name.startswith('insert-') or name in groups:
            raise ValueError('Technical insert groups must be contiguous and distinct')
        groups.add(name)
        rig = rows[0].get('rig') or {}
        spec = {k:v for k,v in rig.items() if k not in ('offset','total_frames')}
        _spec(spec,[b['line'] for b in rows])
        length = sum(b['frames'] for b in rows)
        offset = 0
        for b in rows:
            if (b['kind'] != 'mechanism' or b['caption_zones'] != ['bottom']
                    or b.get('rig') != dict(spec,offset=offset,total_frames=length)):
                raise ValueError('Technical insert timing or geometry mismatch')
            offset += b['frames']
        moving += length
    if not 2 <= len(groups) <= 3 or not 20*total <= 100*moving <= 30*total:
        raise ValueError('Need 2–3 technical inserts totaling 20–30% of Shorts')
