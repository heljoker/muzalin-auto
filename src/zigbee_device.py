"""Illustrative Zigbee cutaway. Dotted links are radio paths. Animation is not a latency measurement."""
import math
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFilter
from rich_device import FPS, background, ease, mix, rr, dot, line
from visual_style import PALETTE
def rgb(hex_value):
    return tuple(bytes.fromhex(hex_value[1:]))

C = rgb(PALETTE['accent'])
HOT = rgb(PALETTE['accent_secondary'])
WHITE = rgb(PALETTE['text'])
DARK = rgb(PALETTE['surface'])
ZIGBEE_FRAMES = 8 * FPS
# Path endpoints are the switch, relay modules and receiver at the lamp base.
S, A, B, R = (137, 561), (354, 560), (357, 862), (596, 652)
PRIMARY = [S, (244, 548), A, (467, 578), R]
BACKUP = [S, (205, 676), (247, 772), B, (476, 785), R]
def path_at(path,p):
    lengths=[math.dist(a,b) for a,b in zip(path,path[1:])]
    s=max(0,min(1,p))*sum(lengths)
    for a,b,l in zip(path,path[1:],lengths):
        if s<=l: return (a[0]+(b[0]-a[0])*s/l,a[1]+(b[1]-a[1])*s/l)
        s-=l
    return path[-1]
def dotted(d,path,col,spacing=15,w=2):
    total=sum(math.dist(a,b) for a,b in zip(path,path[1:]))
    for i in range(0,int(total),spacing):
        a=path_at(path,i/total); b=path_at(path,min(1,(i+8)/total))
        line(d,[a,b],col,w)
def packet(d,path,p,col=C):
    for k in range(5,0,-1):
        a=path_at(path,max(0,p-k*.017)); dot(d,*a,2+(.8*(5-k)),mix(DARK,col,(6-k)/7))
    x,y=path_at(path,p); dot(d,x,y,9,mix(DARK,col,.38)); dot(d,x,y,5,col); dot(d,x,y,2,WHITE)
def wave(d,x,y,t,col=C,size=1):
    for k in range(3):
        q=(t*.85+k/3)%1; r=(13+33*q)*size
        d.arc((x-r,y-r,x+r,y+r),-48,48,fill=mix(DARK,col,1-q),width=max(2,int(3*size)))
def window(d,x,y,w,h):
    rr(d,(x,y,x+w,y+h),6,(18,52,73),(106,137,156),3)
    line(d,[(x+6,y+6),(x+w-6,y+6)],(87,136,157),2)
    line(d,[(x+w/2,y+2),(x+w/2,y+h-2)],(106,137,156),3)
    line(d,[(x+2,y+h/2),(x+w-2,y+h/2)],(106,137,156),3)
    d.polygon([(x+5,y+5),(x+w*.48,y+5),(x+5,y+h*.68)],fill=(36,79,99))
def router(d,x,y,active,scale=1):
    w=33*scale; h=25*scale; x0=x-w; y0=y-h
    col=C if active else HOT
    d.polygon([(x0,y0),(x0+13*scale,y0-10*scale),(x+w+12*scale,y0-10*scale),(x+w,y0)],fill=(128,153,167),outline=(165,184,194))
    d.polygon([(x+w,y0),(x+w+12*scale,y0-10*scale),(x+w+12*scale,y+h-10*scale),(x+w,y+h)],fill=(60,83,104),outline=(113,141,158))
    rr(d,(x0,y0,x+w,y+h),int(7*scale),(90,115,137),(166,191,201),2)
    rr(d,(x0+5*scale,y0+5*scale,x+w-5*scale,y+h-6*scale),int(5*scale),(27,48,64),(78,111,130),2)
    for j in range(5):
        xp=x0+11*scale+j*7*scale; line(d,[(xp,y0+9*scale),(xp,y+h-12*scale)],(63,96,116),max(1,int(2*scale)))
    dot(d,x+w-12*scale,y+7*scale,3*scale,col)
def switch(d,x,y,pressed,scale=1):
    w=26*scale; h=37*scale
    rr(d,(x-w+5*scale,y-h+6*scale,x+w+5*scale,y+h+6*scale),int(6*scale),(17,31,45))
    rr(d,(x-w,y-h,x+w,y+h),int(7*scale),(118,142,159),(185,203,213),max(1,int(2*scale)))
    rr(d,(x-w+4*scale,y-h+4*scale,x+w-4*scale,y+h-4*scale),int(6*scale),(31,51,69),(163,180,192),max(1,int(2*scale)))
    shift=pressed*4*scale
    rr(d,(x-w+8*scale,y-h+8*scale+shift,x+w-8*scale,y+h-10*scale+shift),int(4*scale),(157,178,188),(214,224,225),max(1,int(2*scale)))
    line(d,[(x-w+11*scale,y-h+10*scale+shift),(x+w-11*scale,y-h+10*scale+shift)],(214,228,232),max(1,int(2*scale)))
    rr(d,(x-6*scale,y-15*scale+shift,x+6*scale,y-11*scale+shift),int(2*scale),mix((55,76,89),C,pressed))
def lamp(d,x,y,on,scale=1):
    # The receiver sits at base; the lamp is dark until the packet reaches it.
    rr(d,(x-40*scale,y-2*scale,x+45*scale,y+10*scale),int(4*scale),(79,99,115),(155,173,179),max(1,int(2*scale)))
    line(d,[(x,y-1*scale),(x,y-103*scale)],(116,139,152),max(2,int(7*scale)))
    line(d,[(x-2*scale,y-1*scale),(x-2*scale,y-105*scale)],(181,196,200),max(1,int(2*scale)))
    shade=mix((87,108,124),(255,198,130),on)
    d.polygon([(x-27*scale,y-135*scale),(x+27*scale,y-135*scale),(x+51*scale,y-91*scale),(x-51*scale,y-91*scale)],fill=shade,outline=mix((151,171,182),(255,230,184),on))
    d.ellipse((x-51*scale,y-98*scale,x+51*scale,y-84*scale),fill=mix((42,63,80),(255,211,150),on),outline=mix((127,147,163),(255,239,209),on),width=max(1,int(2*scale)))
    # Receiver enclosure / LED, not a fictional beam terminating at the shade.
    rr(d,(x-20*scale,y-16*scale,x+21*scale,y+3*scale),int(4*scale),(26,45,63),(125,152,170),max(1,int(2*scale)))
    dot(d,x+11*scale,y-6*scale,3*scale,mix((57,81,98),C,on))
@lru_cache(maxsize=4)
def glow_mask(rx,ry):
    mask=Image.new('L',(2*rx,2*ry)); md=ImageDraw.Draw(mask)
    md.ellipse((rx*.48,ry*.41,rx*1.52,ry*1.59),fill=140)
    return mask.filter(ImageFilter.GaussianBlur(max(8,int(min(rx,ry)*.25))))
def glow(im,x,y,rx,ry,on):
    if on<=0:return
    mask=glow_mask(rx,ry).point(lambda v:int(v*on))
    im.paste((243,174,103),(int(x-rx),int(y-ry),int(x+rx),int(y+ry)),mask)

@lru_cache(maxsize=1)
def house():
    im=background().copy();d=ImageDraw.Draw(im)
    d.ellipse((14,250,706,1050),fill=(20,33,49))
    # Cutaway, with roof and side-wall thickness inspired by approved heat-pump artwork.
    d.polygon([(47,433),(348,277),(682,434),(682,984),(47,984)],fill=(50,69,87),outline=(110,139,160))
    d.polygon([(39,423),(348,267),(693,424),(678,449),(348,298),(56,452)],fill=(81,99,120),outline=(125,152,170))
    d.polygon([(75,453),(348,316),(655,453),(655,955),(75,955)],fill=(35,53,71),outline=(99,130,148))
    d.polygon([(655,453),(682,434),(682,984),(655,955)],fill=(66,88,111),outline=(120,145,162))
    d.rectangle((47,453,73,984),fill=(86,109,129))
    # Distinct living and study sections, architectural cross-section and planks.
    d.rectangle((74,709,656,724),fill=(98,115,127),outline=(137,154,166),width=2)
    d.rectangle((74,955,682,984),fill=(65,84,100),outline=(111,137,151),width=2)
    d.rectangle((75,690,654,708),fill=(93,79,73))
    d.rectangle((75,938,654,955),fill=(93,79,73))
    for yy in (697,945):
        for xx in range(95,650,55): line(d,[(xx,yy-5),(xx+9,yy+7)],(62,66,73),1)
    window(d,192,437,120,88); window(d,454,430,115,94)
    # Sofa depth, cushions, table and floor shadow.
    rr(d,(210,624,382,686),8,(21,35,49))
    rr(d,(219,597,367,666),10,(78,100,121),(110,137,152),2)
    rr(d,(228,600,287,642),7,(101,122,140),(139,156,169),2)
    rr(d,(291,600,356,642),7,(93,117,138),(139,156,169),2)
    rr(d,(221,642,365,670),6,(71,93,117),(118,139,155),2)
    rr(d,(206,622,231,672),6,(83,107,128),(129,147,162),2)
    rr(d,(355,622,382,672),6,(83,107,128),(129,147,162),2)
    for xx in (224,367): line(d,[(xx,672),(xx,687)],(116,105,95),5)
    d.ellipse((410,658,511,686),fill=(23,39,53))
    d.ellipse((413,647,506,673),fill=(116,100,86),outline=(147,138,124),width=2)
    for xx in (431,491): line(d,[(xx,670),(xx,687)],(102,89,80),4)
    # Lower study desk, monitor & wall shelves.
    window(d,111,756,110,96)
    rr(d,(432,770,613,781),3,(115,134,148))
    for k in range(5):
        rr(d,(446+k*19,740,459+k*19,769),2,(75+k*10,93+k*4,111+k*4))
    rr(d,(437,890,613,905),4,(106,96,91),(145,143,131),2)
    for xx in (452,597): line(d,[(xx,905),(xx,937)],(107,121,129),6)
    rr(d,(475,814,581,878),5,(20,36,51),(115,142,156),3)
    rr(d,(483,822,573,870),3,(29,61,83))
    for yy in range(832,865,10): line(d,[(493,yy),(549-(yy%3)*8,yy)],(67,119,150),2)
    line(d,[(529,878),(529,890)],(124,147,162),5)
    rr(d,(494,886,565,891),2,(112,136,150))
    # router support surfaces
    rr(d,(316,592,396,603),3,(100,120,134),(133,155,168),2)
    rr(d,(314,893,400,905),4,(105,123,136),(139,155,165),2)
    for xx in (324,390): line(d,[(xx,905),(xx,937)],(75,94,110),5)
    return im

def wide(t):
    im=house().copy(); d=ImageDraw.Draw(im)
    on=ease((t-5.45)/.55)
    glow(im,585,658-96,88,96,on)
    # All links are radio paths. At 2.25 primary node becomes unavailable.
    failed=t>=2.25
    dotted(d,PRIMARY,(54,91,113) if not failed else (69,73,79),spacing=13,w=3)
    dotted(d,BACKUP,(42,73,92) if t<3.25 else (48,125,155),spacing=13,w=3)
    if 1.55<=t<2.25: packet(d,PRIMARY[:3],(t-1.55)/.70)
    if failed:
        # broken connection visual at failed router, no packet reaches light along it
        q=ease((t-2.25)/.25); r=41+int(5*math.sin(t*5))
        d.arc((A[0]-r,A[1]-r,A[0]+r,A[1]+r),20,340,fill=mix(DARK,HOT,q),width=3)
    if 3.25<=t<=5.45: packet(d,BACKUP,(t-3.25)/2.20)
    switch(d,*S,ease((t-1.2)/.4)*(1-ease((t-2.15)/.4)))
    router(d,*A,not failed);router(d,*B,True)
    lamp(d,585,658,on,.93)
    if failed:
        line(d,[(A[0]-14,A[1]-48),(A[0]+14,A[1]-20)],HOT,5);line(d,[(A[0]+14,A[1]-48),(A[0]-14,A[1]-20)],HOT,5)
    if t<2.25: wave(d,*S,t)
    if 3.5<t<4.7: wave(d,*B,t,size=.8)
    if on>.01: wave(d,*R,t,size=.8)
    return im

def macro_switch(t):
    im=background().copy();d=ImageDraw.Draw(im)
    d.ellipse((68,300,655,1030),fill=(20,33,49))
    # Same switch appearance, enlarged on a wall section.
    d.polygon([(128,378),(493,355),(566,400),(566,955),(128,955)],fill=(35,53,71),outline=(96,131,153))
    d.polygon([(493,355),(566,400),(566,955),(493,922)],fill=(64,85,106),outline=(115,143,163))
    pressed=ease((t-.35)/.28)*(1-ease((t-1.1)/.28))
    switch(d,310,646,pressed,scale=4.4)
    if t>=.5: wave(d,430,646,t-.5,size=2)
    # narrow actuation glow at top: only when pressed
    return im
def macro_lamp(t):
    im=background().copy();d=ImageDraw.Draw(im)
    d.ellipse((60,287,674,1050),fill=(20,33,49))
    d.polygon([(97,378),(601,378),(601,948),(97,948)],fill=(35,53,71),outline=(112,141,158))
    d.polygon([(97,912),(601,912),(601,948),(97,948)],fill=(104,90,78))
    window(d,125,440,130,155)
    # receiver stays at the same relative lamp-base position; message has already arrived.
    on=1
    glow(im,385,889-105*2.8,235,245,on)
    lamp(d,385,889,on,scale=2.8)
    wave(d,385,874,t,size=1.6)
    dotted(d,[(105,861),(230,861),(416,872)],(45,133,164),spacing=13,w=3)
    return im

def render(t):
    if t<1.55:return macro_switch(t)
    if t<6.05:return wide(t)
    return macro_lamp(t)
