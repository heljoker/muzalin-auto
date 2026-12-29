"""Select engineering cutaways only when narration supports the depicted mechanism."""
import re

from mechanism_layouts import heat_pump, optical_fiber
from subs import _ts
from visual_style import ass_colour

REQUIRED = {
    'piston_compression': (r'pistons?', r'cylinders?', r'compress(?:es|ed|ing|ion)?'),
    'belt_drive': (r'belts?', r'pulleys?', r'turn(?:s|ed|ing)?|rotat(?:es|ed|ing|ion)'),
    'heat_pump_cycle': (r'heat pumps?', r'refrigerant', r'heat|compress(?:or|es|ion)|valves?|coils?'),
    'capacitive_touch': (r'touchscreens?|touch screens?|phones?|smartphones?', r'mutual.capacitance', r'electrodes?|transmit(?:ter|s)?|receiv(?:er|es)|controller'),
    'zigbee_mesh': (r'zigbee(?: wireless)? mesh', r'(?:wall |wireless |light )switch(?:es)?',
                    r'routers?', r'(?:backup|alternate|alternative|second|another)',
                    r'offline|unavailable|fails?|failed', r'receiv(?:er|es|ed)|deliv(?:ery|ers|ered)',
                    r'lamps?|lights?', r'turns? on|lights? up|glows?|switches? on'),
    'optical_fiber': (r'(?:optical |optic )?fib(?:er|re)s?', r'light|pulse(?:s)?', r'core|cladding|reflect(?:s|ion)|receiv(?:er|es)'),
}
RICH_MODES = ('heat_pump_cycle', 'capacitive_touch', 'zigbee_mesh')
SIMPLE_INSERT_SECONDS = 2.75

FOCI = {
    'heat_pump_cycle': {'evaporator': r'outdoor|evaporator', 'compressor': r'compressor',
                        'condenser': r'indoor|condenser', 'valve': r'expansion valve'},
    'optical_fiber': {'boundary': r'cladding|boundary', 'receiver': r'receiver'},
}


def mechanism_for(scene):
    mode = scene.get('mechanism')
    if (scene.get('visual_type') not in ('infographic','animated') or
            not isinstance(mode,str) or mode not in REQUIRED):
        return None
    spoken = str(scene.get('_mechanism_narration', scene.get('narration', ''))).casefold()
    if mode == 'zigbee_mesh' and re.search(r'\b(?:not zigbee|instead of zigbee|wi-fi mesh|thread mesh)\b', spoken):
        return None
    if mode == 'heat_pump_cycle' and re.search(r'\b(?:cooling mode|reversing valve|cools)\b', spoken):
        return None
    if not all(re.search(r'\b(?:' + pattern + r')\b', spoken) for pattern in REQUIRED[mode]):
        return None
    return mode


def focus_for(scene, mode):
    focus = scene.get('mechanism_focus')
    pattern = FOCI.get(mode, {}).get(focus) if isinstance(focus, str) else None
    return focus if pattern and re.search(r'\b(?:' + pattern + r')\b', scene.get('narration',''), re.I) else None


def append_mechanisms(path, scenes, durations, width, height, palette):
    events = []
    start = 0.0
    for scene, duration in zip(scenes, durations):
        scene_end = start + duration
        duration = min(duration, SIMPLE_INSERT_SECONDS)
        end = start + duration
        mode = mechanism_for(scene)
        if not mode or mode in ('capacitive_touch', 'zigbee_mesh'):
            start = scene_end
            continue

        def draw(points, colour, origin=(0, 0), motion=None, offset=0, until=None):
            x, y = (round(origin[0]*width), round(origin[1]*height))
            first = start + offset
            last = min(end, start + until) if until is not None else end
            if _ts(first) >= _ts(last):
                return
            position = r'\pos(%d,%d)' % (x,y)
            if motion:
                dx, dy = motion
                position = r'\move(%d,%d,%d,%d)' % (x,y,round(dx*width),round(dy*height))
            coords = ['%d %d' % (px*width, py*height) for px,py in points]
            path_data = 'm ' + coords[0] + ' l ' + ' '.join(coords[1:])
            tags = r'\an7%s\bord0\shad0\1c%s\p1' % (position, ass_colour(palette[colour]))
            events.append('Dialogue: 0,%s,%s,Main,,0,0,0,,{%s}%s' %
                          (_ts(first), _ts(last), tags, path_data))

        def box(w,h):
            return [(0,0),(w,0),(w,h),(0,h)]

        draw(box(1,1), 'background')
        if mode in ('heat_pump_cycle', 'optical_fiber'):
            layout = heat_pump if mode == 'heat_pump_cycle' else optical_fiber
            layout(draw, box, duration, focus_for(scene, mode))
        elif mode == 'piston_compression':
            draw([(.19,.23),(.25,.19),(.79,.19),(.73,.23)], 'muted')
            draw(box(.54,.31), 'surface', (.19,.23))
            draw(box(.43,.25), 'background', (.245,.255))
            phases = min(180, max(2, round(duration*20)))
            for k in range(phases):
                begin, stop = k*duration/phases, (k+1)*duration/phases
                v = k/(phases-1)
                for i in range(18):
                    col,row = i%6,i//6
                    y=.270 + row*(.076-.060*v)
                    draw(box(.018,.009), 'accent_secondary' if v>.6 else 'accent',
                         (.278+.058*col,y), offset=begin, until=stop)
                # The rigid piston closes the gas chamber from below.
                draw(box(.41,.025), 'text', (.255,.448-.135*v), offset=begin, until=stop)
                draw(box(.10,.125+.135*v), 'muted', (.407,.472-.135*v), offset=begin, until=stop)
        else:
            import math
            # Identical pulleys shown in cross-section with a taut belt.
            for y in (.27,.42):
                draw(box(.44,.012),'surface',(.25,y))
            for cx in (.28,.68):
                rim = [(cx+.145*math.cos(i*math.tau/32), .354+.081*math.sin(i*math.tau/32))
                       for i in range(32)]
                draw(rim, 'surface')
                face = [(cx+.125*math.cos(i*math.tau/32), .354+.070*math.sin(i*math.tau/32))
                        for i in range(32)]
                draw(face, 'muted')
                draw(box(.042,.024),'surface',(cx-.021,.342))
            phases = min(96, max(8, round(duration*18)))
            for k in range(phases):
                offset, stop = k*duration/phases, (k+1)*duration/phases
                angle = k/phases * math.tau*2
                for cx in (.28,.68):
                    draw(box(.043,.022),'accent_secondary', (cx+.099*math.cos(angle),.351+.056*math.sin(angle)),
                         offset=offset,until=stop)
                for y, sign in ((.271,1),(.421,-1)):
                    for i in range(5):
                        x=.28+((i/5+sign*k/phases*2)%1)*.39
                        draw(box(.026,.007),'accent',(x,y),offset=offset,until=stop)
        start = scene_end
    if events:
        with path.open('a', encoding='utf-8') as out:
            out.write('\n'.join(events)+'\n')
