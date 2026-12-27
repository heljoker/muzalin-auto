"""Two bounded, text-free engineering cutaways for portrait scenes."""
from subs import _ts
from visual_style import ass_colour
from visual_terms import terms

REQUIRED = {
    'piston_compression': {'piston', 'cylinder', 'compress'},
    'belt_drive': {'belt', 'pulley', 'turn'},
}


def mechanism_for(scene):
    mode = scene.get('mechanism')
    if not isinstance(mode, str) or mode not in REQUIRED:
        return None
    spoken = terms(scene.get('narration', ''))
    return mode if REQUIRED[mode] <= spoken else None


def append_mechanisms(path, scenes, durations, width, height, palette):
    events = []
    start = 0.0
    for scene, duration in zip(scenes, durations):
        end = start + duration
        mode = mechanism_for(scene)
        if not mode:
            start = end
            continue

        def draw(points, colour, origin=(0, 0), motion=None, offset=0, until=None):
            x, y = (round(origin[0]*width), round(origin[1]*height))
            first = start + offset
            last = min(end, until if until is not None else end)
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
        if mode == 'piston_compression':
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
                         (.278+.058*col,y), offset=begin, until=start+stop)
                # The rigid piston closes the gas chamber from below.
                draw(box(.41,.025), 'text', (.255,.448-.135*v), offset=begin, until=start+stop)
                draw(box(.10,.125+.135*v), 'muted', (.407,.472-.135*v), offset=begin, until=start+stop)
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
                offset, stop = k*duration/phases, start+(k+1)*duration/phases
                angle = k/phases * math.tau*2
                for cx in (.28,.68):
                    draw(box(.043,.022),'accent_secondary', (cx+.099*math.cos(angle),.351+.056*math.sin(angle)),
                         offset=offset,until=stop)
                for y, sign in ((.271,1),(.421,-1)):
                    for i in range(5):
                        x=.28+((i/5+sign*k/phases*2)%1)*.39
                        draw(box(.026,.007),'accent',(x,y),offset=offset,until=stop)
        start = end
    if events:
        with path.open('a', encoding='utf-8') as out:
            out.write('\n'.join(events)+'\n')
