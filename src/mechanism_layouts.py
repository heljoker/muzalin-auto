"""Original qualitative cutaway geometry. Positions are normalized to the frame."""
import math


def ribbon(draw, a, b, width, color):
    dx, dy = b[0]-a[0], b[1]-a[1]
    # Normalize in a 9:16 canvas so diagonal pipes have even visual weight.
    length = math.hypot(dx, dy*16/9)
    ox, oy = -dy*16/9/length*width, dx/length*width*9/16
    draw([(a[0]+ox,a[1]+oy),(b[0]+ox,b[1]+oy),(b[0]-ox,b[1]-oy),(a[0]-ox,a[1]-oy)],color)


def pulses(draw, box, path, seconds, color, count=3):
    lengths = [math.hypot(b[0]-a[0], (b[1]-a[1])*16/9) for a,b in zip(path,path[1:])]
    length = sum(lengths)
    period = 3.2
    for cycle in range(-1, math.ceil(seconds/period)+1):
        for i in range(count):
            t = cycle*period+i*period/count
            for a,b,segment in zip(path,path[1:],lengths):
                stop = t + segment/length*period
                lo, hi = max(t,0), min(stop,seconds)
                if hi-lo >= .012:
                    def point(time):
                        f = (time-t)/(stop-t)
                        return (a[0]+(b[0]-a[0])*f-.008, a[1]+(b[1]-a[1])*f-.004)
                    draw(box(.016,.008),color,point(lo),motion=point(hi),offset=lo,until=hi)
                t = stop


def heat_pump(draw, box, seconds, focus=None):
    # Separate physical spaces. The copper circuit crosses the insulated wall.
    draw(box(.19,.18),'surface',(.104,.256))
    draw([(.535,.259),(.665,.185),(.813,.259),(.813,.44),(.535,.44)],'surface')
    draw(box(.014,.255),'muted',(.47,.192))
    # Evaporator -> compressor -> condenser -> expansion valve -> evaporator.
    points=[(.27,.39),(.27,.244),(.346,.244),(.66,.244),(.66,.391),(.492,.391),(.27,.391),(.27,.39)]
    for i,(a,b) in enumerate(zip(points,points[1:])):
        ribbon(draw,a,b,.011,'accent_secondary' if 2<=i<=4 else 'accent')
    # Compressor canister and crank.
    draw(box(.133,.064),'background',(.287,.211))
    draw(box(.113,.053),'muted' if focus!='compressor' else 'text',(.297,.217))
    draw(box(.038,.026),'surface',(.333,.232))
    # Heat exchanger fins. The hot and cold assemblies have identical purposes
    # in their own air spaces, without implying that the indoor and outdoor air mix.
    for x,color,name in ((.235,'accent','evaporator'),(.625,'accent_secondary','condenser')):
        draw(box(.071,.111),'background',(x,.265))
        for i in range(6):
            draw(box(.057,.006),'text' if focus==name else color,(x+.007,.272+.015*i))
    # Opposing triangles mark the restriction on the liquid return line.
    for points2 in [[(.412,.373),(.449,.391),(.412,.409)],[(.486,.373),(.449,.391),(.486,.409)]]:
        draw(points2,'text' if focus=='valve' else 'muted')
    # Indoor heat disperses upward into the room, away from the coil.
    for x in (.716,.752,.788):
        draw([(x-.011,.309),(x,.292),(x+.011,.309),(x+.004,.309),(x+.004,.34),(x-.004,.34),(x-.004,.309)],
             'accent_secondary')
    # Moving markers trace the same closed path without adding new factual labels.
    pulses(draw,box,points,seconds,'text')


def optical_fiber(draw, box, seconds, focus=None):
    # Qualitative ray illustration. The light stays inside the core.
    draw(box(.73,.146),'surface',(.128,.263))
    draw(box(.73,.081),'background',(.128,.295))
    draw(box(.73,.003),'muted' if focus!='boundary' else 'text',(.128,.294))
    draw(box(.73,.003),'muted' if focus!='boundary' else 'text',(.128,.376))
    draw(box(.086,.088),'muted',(.088,.293))
    draw(box(.074,.088),'muted',(.788,.293))
    draw(box(.045,.035),'accent',(.106,.317))
    draw(box(.038,.035),'accent_secondary' if focus=='receiver' else 'surface',(.806,.317))
    points=[(.16,.334),(.239,.298),(.339,.373),(.439,.298),(.539,.373),(.639,.298),(.739,.373),(.803,.334)]
    for a,b in zip(points,points[1:]):
        ribbon(draw,a,b,.0025,'accent')
    pulses(draw,box,points,seconds,'text',count=2)
