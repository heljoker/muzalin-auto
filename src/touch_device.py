"""Original projected-capacitive phone cutaway. Qualitative, not a field simulation."""
import math

from PIL import Image, ImageDraw

from rich_device import W, H, background, ease, mix, line, dot

CYAN = (56, 189, 248)
CORAL = (255, 138, 101)


def project(u, v, z=0):
    return 209 + 374*u - 108*v, 326 + 92*u + 524*v - z


def touch_amount(t):
    return ease((t-4.2)/1.45) * (1-ease((t-8.4)/.90))


def coupling_indicator(t):
    """Illustrative receive contrast, intentionally uncalibrated."""
    return 1 - .65*touch_amount(t)


def rounded_plane(u, v, x, y, radius=.037, z=0):
    out = []
    for cx, cy, angle in ((x-radius,v+radius,-90),(x-radius,y-radius,0),
                          (u+radius,y-radius,90),(u+radius,v+radius,180)):
        for i in range(5):
            theta = math.radians(angle+90*i/4)
            out.append(project(cx+radius*math.cos(theta),cy+radius*math.sin(theta),z))
    return out


def cubic(p0,p1,p2,p3,n=18):
    return [tuple((1-t)**3*a+3*(1-t)**2*t*b+3*(1-t)*t*t*c+t**3*d
                  for a,b,c,d in zip(p0,p1,p2,p3)) for t in (i/n for i in range(n+1))]


def camera(im,t):
    # Same device throughout. Follow the crossover, then pull back to the assembly.
    keys=((0,1,360,705),(1.8,1,360,705),(4.1,1.56,362,528),
          (8.2,1.56,362,528),(10.7,1.06,352,718),(12,1.06,352,718))
    zoom,x,y=keys[-1][1:]
    for a,b in zip(keys,keys[1:]):
        if a[0]<=t<b[0]:
            f=ease((t-a[0])/(b[0]-a[0]))
            zoom,x,y=(lo+(hi-lo)*f for lo,hi in zip(a[1:],b[1:]))
            break
    w,h=W/zoom,H/zoom
    left,top=max(0,min(W-w,x-w/2)),max(0,min(H-h,y-h/2))
    return im.crop((int(left),int(top),int(left+w),int(top+h))).resize((W,H),Image.Resampling.LANCZOS)


def render_touch(t):
    im=background().copy()
    d=ImageDraw.Draw(im)
    opened=ease((t-.8)/2.2)
    contact=touch_amount(t)
    measure=coupling_indicator(t)
    glass_z=12+57*opened-27*ease((t-3.7)/1.0)
    tx_z,rx_z=4+18*opened,8+27*opened
    screen=(.045,.055,.955,.945)
    bezel=rounded_plane(0,0,1,1)
    depth=[(x,y+29) for x,y in bezel]
    d.polygon(depth,fill=(40,58,76),outline=(103,130,152),width=3)
    for a,b in zip(range(len(bezel)),list(range(1,len(bezel)))+[0]):
        d.polygon((bezel[a],bezel[b],depth[b],depth[a]),fill=(46,66,86))
    d.polygon(bezel,fill=(20,30,44),outline=(120,145,163),width=4)
    d.polygon(rounded_plane(*screen),fill=(32,58,71),outline=(81,114,125),width=2)
    # Battery/display pack and flex tail underneath the digitizer.
    d.polygon(rounded_plane(.12,.15,.87,.76),fill=(22,40,55),outline=(67,96,112),width=3)
    for v in (.32,.60,.72):
        line(d,[project(.13,v),project(.85,v)],(37,62,78),2)
    chip=rounded_plane(.30,.81,.66,.92,.012,4)
    d.polygon(chip,fill=(12,22,33),outline=(135,156,169),width=3)
    for i in range(9):
        u=.32+.04*i
        for v,side in ((.809,-1),(.921,1)):
            line(d,[project(u,v,4),project(u,v+.022*side,4)],(160,134,97),3)
    d.polygon(rounded_plane(.34,.825,.62,.902,.013,8),fill=(43,59,78),outline=(92,116,132),width=2)
    dot(d,*project(.37,.843,9),4,(113,140,157))
    # Orthogonal electrode layers are separated in height, never shorted at crossings.
    scan=.475
    sample=.56
    row=[project(.10,scan,tx_z), project(.86,scan,tx_z)]
    column=[project(sample,.10,rx_z),project(sample,.78,rx_z),project(.56,.81,5)]
    if opened>.06:
        for i in range(9):
            v=.10+i*.09375
            line(d,[project(.10,v,tx_z),project(.89,v,tx_z)],(57,105,118),3)
        for i in range(9):
            u=.10+i*.092
            line(d,[project(u,.10,rx_z),project(u,.78,rx_z)],(94,84,130),3)
        line(d,row,CYAN,5)
        line(d,column,mix((53,66,92),CORAL,measure),5)
        # Sampling markers ride the two conductors. Reduced receive contrast
        # represents lower mutual coupling, not motion of charge through glass.
        phase=(t*1.65)%1
        for points,col,r in ((row,CYAN,6),(column[:2],mix((60,75,96),CORAL,measure),5)):
            a,b=points
            dot(d,a[0]+(b[0]-a[0])*phase,a[1]+(b[1]-a[1])*phase,r,col)
        cx,cy=project(sample,scan,rx_z)
        for i in range(4):
            alpha=measure if i<2 else (1-contact)
            if alpha>.04:
                a=(cx-23-i*12,cy+12)
                b=(cx+16+i*10,cy+2)
                curve=cubic(a,(a[0]+5,cy-31-i*10),(b[0]-4,cy-37-i*10),b)
                line(d,curve,mix((42,59,79),CYAN,alpha*.83),2)
    # Glass is a translucent physical plane, with a rim and a camera aperture.
    overlay=Image.new('RGBA',im.size,(0,0,0,0))
    glass=ImageDraw.Draw(overlay)
    glass.polygon(rounded_plane(*screen,z=glass_z),fill=(39,86,112,int(154-105*opened)),
                  outline=(166,213,233,230),width=3)
    light=[project(.07,.09,glass_z),project(.84,.09,glass_z),project(.17,.31,glass_z)]
    glass.polygon(light,fill=(159,221,242,38))
    x,y=project(.50,.086,glass_z)
    glass.ellipse((x-8,y-8,x+8,y+8),fill=(15,32,50,245),outline=(126,161,178,230))
    im.paste(overlay,(0,0),overlay)
    d=ImageDraw.Draw(im)

    if 3.65<t<9.4:
        x,y=project(sample,scan,glass_z)
        # Hand and tapered finger descend to the cover from the upper right.
        y-=75*(1-contact)
        x+=33*(1-contact)
        tip=(x,y)
        contour=(cubic(tip,(x-22,y-3),(x-27,y-25),(x-6,y-60))+
                 cubic((x-6,y-60),(x+40,y-129),(x+84,y-197),(x+119,y-215))+
                 [(x+174,y-197),(x+161,y-136)]+
                 cubic((x+161,y-136),(x+119,y-118),(x+75,y-68),(x+47,y-30))+
                 cubic((x+47,y-30),(x+23,y-5),(x+14,y+3),tip))
        d.polygon(contour,fill=(196,136,111),outline=(239,184,151),width=3)
        line(d,cubic((x+3,y-18),(x+19,y-45),(x+75,y-129),(x+116,y-160)),(221,161,131),8)
        line(d,cubic((x+9,y-7),(x+30,y-23),(x+35,y-38),(x+41,y-49)),(228,169,148),3)
    if contact>.8 and t>5.9:
        # The controller registers a location and the display provides feedback.
        x,y=project(sample,scan,glass_z)
        d.ellipse((x-31,y-17,x+31,y+17),outline=CYAN,width=3)
        dot(d,*project(.59,.86,9),6,CORAL)
    return camera(im,t)
