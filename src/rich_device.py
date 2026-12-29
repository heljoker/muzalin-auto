"""Original approved heat-pump cutaway from the project reference.

The house and the sealed heating circuit share a single camera coordinate space.
Illustrative geometry and timing do not represent a specific product.
"""
import math
import subprocess
from functools import lru_cache

from PIL import Image, ImageDraw

W, H = 720, 1280
FPS = 30
RICH_FRAMES = 12 * FPS
C={'bg':(16,24,39),'cyan':(56,189,248),'hot':(255,138,101),'white':(243,246,251),'steel':(77,98,123),'dark':(26,41,59)}
def ease(x): x=max(0,min(1,x)); return x*x*(3-2*x)
def mix(a,b,x): return tuple(int(i+(j-i)*x) for i,j in zip(a,b))
def line(d,xy,col,w=4): d.line(xy,fill=col,width=w,joint='curve')
def rr(d,box,r,fill,outline=None,width=1): d.rounded_rectangle(box,radius=r,fill=fill,outline=outline,width=width)
def dot(d,x,y,r,col): d.ellipse((x-r,y-r,x+r,y+r),fill=col)
def pathpos(p,u):
    ds=[math.hypot(b[0]-a[0],b[1]-a[1]) for a,b in zip(p,p[1:])]; tot=sum(ds); l=(u%1)*tot
    for a,b,s in zip(p,p[1:],ds):
        if l<=s: return (a[0]+(b[0]-a[0])*l/s,a[1]+(b[1]-a[1])*l/s)
        l-=s
    return p[-1]
def pipe(d,p,c):
    line(d,p,(5,13,22),13); line(d,p,(63,84,108),9); line(d,p,c,5)
def particles(d,p,t,phase,c,n=8,alpha=1):
    if alpha <= .02: return
    for i in range(n):
        x,y=pathpos(p,t*.36+i/n+phase)
        dot(d,x,y,4,mix((63,84,108),c,alpha)); dot(d,x,y,1.5,(243,246,251))
def fan(d,cx,cy,r,t):
    dot(d,cx,cy,r,(14,24,37)); d.ellipse((cx-r,cy-r,cx+r,cy+r),outline=(111,136,157),width=4)
    for j in range(5):
        a=(t*4+.4)+j*2*math.pi/5
        pts=[(cx+math.cos(a+off)*rad,cy+math.sin(a+off)*rad) for rad,off in [(7,-.15),(r*.72,-.34),(r*.9,.02),(r*.55,.40),(10,.38)]]
        d.polygon(pts,fill=(73,100,124),outline=(100,130,148))
    dot(d,cx,cy,11,(126,153,167)); dot(d,cx,cy,5,(30,49,65))
def flow(d,x,y,t,n,dx,col,fade=1):
    # Distinct air flow traces, never join sealed refrigerant.
    for i in range(n):
        u=(t*.7+i/n)%1; xx=x+dx*u; yy=y+((i%3)-1)*24+math.sin(u*math.pi)*7
        a=math.sin(math.pi*u)*fade; c=mix((33,51,70),col,a)
        line(d,[(xx-9*(1 if dx>0 else -1),yy),(xx+4*(1 if dx>0 else -1),yy)],c,3); dot(d,xx+5*(1 if dx>0 else -1),yy,2,c)
# background as original shaded cross section
@lru_cache(maxsize=1)
def background():
    bg=Image.new('RGB',(W,H)); bd=ImageDraw.Draw(bg)
    for y in range(H):
        blend=1-abs(y-H*.5)/(H*.7); bd.line((0,y,W,y),fill=mix((8,15,28),(25,41,59),max(0,blend)*.8))
    # ground grid and subtle architecture setting
    for y in range(1010,1280,48): bd.line((0,y,W,y),fill=(34,50,67))
    for x in range(-400,1100,70): bd.line((360+(x-360)*.38,1010,x,1280),fill=(30,46,64))
    return bg


def render(t):
    im = background().copy(); d = ImageDraw.Draw(im)
    cold=ease(t/1.1); press=ease((t-3.1)/1.3); warm=ease((t-6.0)/1.1)
    # cold exterior landscape and house architecture, sectional view
    d.ellipse((60,365,670,1110),fill=(20,33,49)); d.polygon([(15,885),(140,720),(280,875),(335,840),(410,1030),(0,1030)],fill=(27,47,63))
    # home volume; wall / section, roof + interior
    d.polygon([(378,478),(552,370),(704,470),(704,1018),(378,1018)],fill=(52,68,82),outline=(111,139,159))
    d.polygon([(363,477),(551,350),(709,461),(693,488),(551,394),(387,503)],fill=(81,99,120),outline=(125,152,170))
    d.polygon([(399,509),(552,416),(682,509),(682,992),(399,992)],fill=mix((35,53,71),(68,53,50),warm*.8),outline=(116,144,157))
    d.polygon([(399,970),(682,970),(682,992),(399,992)],fill=(106,90,78))
    # wall left edge and framing
    d.rectangle((378,497,397,1018),fill=(91,114,135)); d.rectangle((680,497,704,1018),fill=(92,111,125))
    # window, house interior objects for spatial context
    rr(d,(463,527,553,619),7,(20,54,75),(111,143,158),4); line(d,[(509,529),(509,616)],(116,142,152),3); line(d,[(465,575),(552,575)],(116,142,152),3)
    rr(d,(544,855,667,935),14,(86,99,115),(111,132,147),3); rr(d,(553,828,655,898),10,(100,115,130)); rr(d,(545,902,668,943),8,(72,84,103)); rr(d,(517,853,551,936),10,(84,99,118)); rr(d,(653,853,680,936),10,(84,99,118)); line(d,[(530,945),(530,963)],(88,78,73),6); line(d,[(665,945),(665,963)],(88,78,73),6)
    # exterior heat pump chassis cutaway. angled side panel; top and base
    d.polygon([(103,672),(285,672),(330,702),(149,702)],fill=(116,145,164),outline=(156,177,190)); d.polygon([(285,672),(330,702),(330,942),(285,963)],fill=(66,88,111),outline=(120,145,162)); rr(d,(103,672,285,963),10,(35,57,76),(136,161,177),4)
    # detailed outdoor evaporator coil behind blower
    rr(d,(116,695,267,835),4,(27,49,67),(80,114,135),3)
    for xx in range(123,265,8): line(d,[(xx,700),(xx,829)],(62,95,116),2)
    coil=[]
    for yi in range(710,820,18):
        coil.extend([(129 if ((yi-710)//18)%2==0 else 258,yi),(258 if ((yi-710)//18)%2==0 else 129,yi)])
    pipe(d,coil,mix((68,109,128),C['cyan'],cold*.75))
    fan(d,197,765,58,t)
    # cutaway bottom compartment, compressor shell and visible rotor
    rr(d,(115,844,270,946),6,(22,37,51),(72,108,129),2)
    rr(d,(169,857,234,925),15,(91,113,132),(156,174,183),2); d.ellipse((169,849,234,874),fill=(130,150,164),outline=(178,191,200),width=2)
    rr(d,(181,872,222,916),8,(22,42,55),(58,89,109),2)
    # visible compression moving disks inside cylinder (conceptual)
    for j in range(3):
        yy=879+j*10+2*math.sin(t*7+j); xx=190+5*math.sin(t*7+j); dot(d,xx,yy,3,mix(C['cyan'],C['hot'],press))
    # equipment legs
    d.rectangle((116,963,140,981),fill=(65,84,100)); d.rectangle((252,963,276,981),fill=(65,84,100)); d.polygon([(93,981),(285,981),(341,1004),(92,1004)],fill=(48,64,76))
    # indoor wall coil enlarged cutaway air handler
    rr(d,(475,649,659,753),13,(186,199,207),(245,246,247),2); rr(d,(488,666,648,724),7,(32,51,66),(79,105,123),2)
    for x in range(499,645,12): line(d,[(x,670),(x,720)],(102,136,153),2)
    indoorcoil=[(498,675),(633,675),(633,690),(498,690),(498,705),(633,705),(633,719),(498,719)]
    pipe(d,indoorcoil,mix((91,111,127),C['hot'],warm*.85)); line(d,[(495,736),(637,736)],(15,35,48),6)
    # sealed circuit: coil to compressor, hot discharge to indoor coil; liquid return via expansion valve
    suction=[(258,818),(258,839),(145,839),(145,898),(169,898)]; hotpath=[(234,873),(301,873),(301,641),(430,641),(430,675),(498,675)]
    ret=[(498,719),(453,719),(453,951),(330,951),(330,919),(270,919)]
    coldpath=[(250,919),(122,919),(122,690),(129,690),(129,710)]
    pipe(d,suction,C['cyan']); pipe(d,hotpath,mix((80,107,125),C['hot'],press)); pipe(d,ret,mix((101,121,133),(235,165,113),warm)); pipe(d,coldpath,C['cyan'])
    # expansion valve is the small opposing-triangle restriction inline
    d.polygon([(270,910),(260,919),(270,928)],fill=(161,185,194)); d.polygon([(250,910),(260,919),(250,928)],fill=(128,156,174)); d.ellipse((256,915,264,923),fill=(234,235,239))
    # exterior air passes through physical fan/coil, not into house
    flow(d,22,765,t,14,106,C['cyan'],cold); flow(d,230,765,t+.4,10,78,(110,180,205),cold*.65)
    particles(d,suction,t,0,C['cyan'],5,cold); particles(d,hotpath,t,.36,C['hot'],11,press); particles(d,indoorcoil,t,.24,C['hot'],8,warm); particles(d,ret,t,.7,(243,185,140),9,warm); particles(d,coldpath,t,.4,C['cyan'],4,warm)
    # warmth emission from indoor blower, gently spreading into room (air is separate from circuit)
    if warm>0:
        for i in range(9):
            u=(t*.43+i/9)%1; x=500+(i%3)*49+math.sin(u*math.pi)*14; y=752+u*110; col=mix((62,65,68),C['hot'],math.sin(math.pi*u)*warm)
            line(d,[(x,y-8),(x+3,y+7)],col,3); dot(d,x+3,y+8,2,col)
        # mild warm light reflected on floor, no textual cards
        for k in range(4):
            q=(t*.37+k/4)%1; d.arc((460-q*16,768+q*65,667+q*11,849+q*80),12,168,fill=mix((68,65,69),C['hot'],math.sin(q*math.pi)*warm*.65),width=3)
    # eye-guiding ring follows actual piece during sequence (not a label)
    for x,y,r,fade,col in [(198,765,69,cold*(1-ease((t-3)/1.0)),C['cyan']),(202,889,44,press*(1-ease((t-6)/1)),C['hot']),(567,703,103,warm*(1-ease((t-10)/1.2)),C['hot'])]:
        if fade>.05:
            cc=mix((56,78,93),col,fade); d.arc((x-r,y-r,x+r,y+r),-75,80,fill=cc,width=3); d.arc((x-r,y-r,x+r,y+r),105,245,fill=cc,width=3)
    # deliberate single continuous scene with smooth camera reframing.
    keys=[(0,1.08,355,735),(1.2,1.35,244,756),(3.1,1.35,244,756),(4.5,1.48,277,855),(6.0,1.24,405,750),(7.5,1.43,535,735),(9.5,1.43,535,735),(11.8,1.00,360,760)]
    zoom,cx,cy=keys[-1][1:]
    for ka,kb in zip(keys,keys[1:]):
        if ka[0]<=t<kb[0]:
            f=ease((t-ka[0])/(kb[0]-ka[0])); zoom,cx,cy=[a+(b-a)*f for a,b in zip(ka[1:],kb[1:])];break
    cw=W/zoom; ch=H/zoom; left=max(0,min(W-cw,cx-cw/2)); top=max(0,min(H-ch,cy-ch/2)); im=im.crop((int(left),int(top),int(left+cw),int(top+ch))).resize((W,H),Image.Resampling.LANCZOS)
    return im

def render_segment(destination, width, height, first_frame, count, mode="heat_pump_cycle"):
    """Encode a continuous excerpt from the approved 12-second camera path."""
    renderer, limit = render, RICH_FRAMES
    crop = ''
    if mode == 'capacitive_touch':
        from touch_device import render_touch
        renderer = render_touch
    elif mode == 'zigbee_mesh':
        from zigbee_device import ZIGBEE_FRAMES, render as render_mesh
        renderer, limit = render_mesh, ZIGBEE_FRAMES
        if width > height:
            crop = 'crop=720:830:0:235,'
    elif mode != 'heat_pump_cycle':
        raise ValueError("Unsupported rich cutaway")
    if first_frame < 0 or count < 1 or first_frame + count > limit:
        raise ValueError("Rich cutaway outside authored camera path")
    filters = (f'{crop}scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,'
               f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x101827,setsar=1')
    args = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo',
            '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
            '-vf', filters,
            '-an', '-c:v', 'libx264', '-preset', 'ultrafast',
            '-crf', '20', '-pix_fmt', 'yuv420p', str(destination)]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as proc:
        try:
            for frame in range(first_frame, first_frame + count):
                proc.stdin.write(renderer(frame / FPS).tobytes())
            proc.stdin.close()
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            raise
        if proc.wait() != 0:
            raise RuntimeError("Could not encode rich device cutaway")
