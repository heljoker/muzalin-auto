"""Isolated silent visual fixture. No bot, account operations or upload calls."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
import common
import footage
import subs

ROOT = Path(os.environ.get('VISUAL_REVIEW_DIR', '/tmp/long-process-review'))
W, H, FPS = 960, 540, 30
CYAN, CORAL = '#38BDF8', '#FF8A65'
FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
BEATS = [
 ('living room', 'A living room can contain several connected devices.', 'stock'),
 ('light switch', 'A light switch starts a command.', 'stock'),
 ('Zigbee switch', 'Press the Zigbee switch to request light.', 'press'),
 ('Zigbee command', 'The Zigbee command travels to the lamp.', 'command'),
 ('Zigbee lamp', 'The Zigbee lamp receives the command and lights.', 'light'),
 ('Thread sensor', 'A Thread sensor sends data into the mesh.', 'sensor'),
 ('Thread mesh', 'The Thread mesh forwards packets through routers.', 'mesh'),
 ('Thread route', 'A Thread route can become unavailable.', 'break'),
 ('Thread routers', 'Thread routers can find another usable path.', 'reroute'),
 ('Thread border router', 'A Thread border router connects the home IP network.', 'border'),
 ('Matter application', 'Matter defines the application commands above that network.', 'matter'),
 ('Zigbee bridge', 'A compatible Zigbee bridge exposes supported devices to Matter.', 'bridge'),
]
def run(args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

def frame(mode, t):
    im = Image.new('RGB',(W,H),'#101827')
    d=ImageDraw.Draw(im)
    # Cutaway room in oblique projection: wall, floor, window and furniture.
    d.polygon([(65,125),(570,90),(890,165),(890,378),(570,457),(65,370)],fill='#253347')
    d.polygon([(65,125),(570,90),(570,308),(65,370)],fill='#344355')
    d.polygon([(570,90),(890,165),(890,378),(570,308)],fill='#29384D')
    d.polygon([(65,370),(570,308),(890,378),(570,457)],fill='#675B54')
    for k in range(8):
        y=320+k*17
        d.line((90,y+48,570,y,856,y+62),fill='#796D64',width=1)
    d.polygon([(140,157),(305,145),(305,263),(140,276)],fill='#13334A',outline='#A3B4C1',width=5)
    d.line((222,151,222,270),fill='#A3B4C1',width=4)
    d.line((140,215,305,203),fill='#A3B4C1',width=4)
    d.rounded_rectangle((270,288,505,365),20,fill='#596B7C',outline='#90A0AD',width=2)
    d.rounded_rectangle((286,278,492,329),15,fill='#718292')
    d.line((387,282,387,325),fill='#536675',width=3)
    d.rounded_rectangle((288,334,486,355),8,fill='#64798A')
    d.ellipse((370,365,550,409),fill='#172130')
    d.ellipse((367,355,547,389),fill='#92775E',outline='#B4A08D',width=2)
    d.line((410,388,410,416),fill='#172130',width=5)
    d.line((508,383,508,407),fill='#172130',width=5)
    lamp=(750,245); switch=(105,270); sensor=(202,328)
    a=(466,234); b=(612,353); hub=(670,165)
    # Floor lamp with visible shade, stem and warm pool of light.
    on=mode in ('light','matter','bridge') or (mode=='command' and t>1.9)
    if on:
        d.polygon([(714,224),(790,224),(844,380),(677,367)],fill='#9D8757')
        d.ellipse((664,351,857,394),fill='#C4A56B')
    d.line((750,245,750,376),fill='#A8B4BC',width=5)
    d.ellipse((720,369,780,385),fill='#142030',outline='#7A8995',width=2)
    d.polygon([(725,190),(775,190),(793,241),(707,241)],
              fill='#FFE3A4' if on else '#B7C0C8',outline='#E1E6EB')
    d.ellipse((707,233,793,250),fill='#FFCA77' if on else '#7B8B99')
    # Wall switch, motion sensor and powered routing devices.
    d.rounded_rectangle((88,240,125,295),5,fill='#EEF2F4',outline='#8B9BAB')
    d.rectangle((96,248,117,283),fill=CORAL if mode=='press' and t>.7 else '#BCC9D3')
    if mode=='press':
        x=52+min(1,t/1.2)*47
        d.ellipse((x-8,259,x+8,275),fill=CORAL)
    d.ellipse((185,305,220,344),fill='#D8E2E8',outline='#8194A5',width=2)
    d.pieslice((190,315,215,340),180,360,fill='#8BA5B7')
    def router(p, name):
        x,y=p
        d.rounded_rectangle((x-31,y-15,x+31,y+19),8,fill='#C2CED7',outline='#F3F6FB',width=2)
        d.line((x-19,y-14,x-24,y-39),fill='#C2CED7',width=4)
        d.line((x+19,y-14,x+23,y-39),fill='#C2CED7',width=4)
        d.ellipse((x-5,y+3,x+2,y+10),fill=CYAN)
        if name:
            d.text((x,y+28),name,anchor='mt',fill='#F3F6FB',font=ImageFont.truetype(FONT,14))
    router(a,'ROUTER');router(b,'ROUTER');router(hub,'BORDER ROUTER' if mode=='border' else 'HUB')
    def path(points, progress, color=CYAN):
        d.line(points,fill='#456A83',width=3)
        n=len(points)-1
        q=min(n-.0001,max(0,progress)*n)
        j=int(q); f=q-j
        x=points[j][0]*(1-f)+points[j+1][0]*f
        y=points[j][1]*(1-f)+points[j+1][1]*f
        d.ellipse((x-11,y-11,x+11,y+11),fill='#24344B',outline=color,width=2)
        d.ellipse((x-5,y-5,x+5,y+5),fill=color)
    if mode in ('command','light'):path([switch,a,lamp],min(.999,t/2.1))
    if mode=='sensor':path([sensor,a],min(.999,t/2.1))
    if mode=='mesh':path([sensor,a,hub],min(.999,t/2.1))
    if mode=='break':
        path([sensor,a,hub],min(.47,t/4))
        x,y=a
        d.line((x-20,y-20,x+20,y+20),fill=CORAL,width=5)
        d.line((x+20,y-20,x-20,y+20),fill=CORAL,width=5)
    if mode=='reroute':
        path([sensor,b,hub],min(.999,t/2.5),CORAL)
        d.line((a[0]-13,a[1]-13,a[0]+13,a[1]+13),fill='#738091',width=3)
    if mode=='border':
        path([sensor,b,hub,(835,110)],min(.999,t/2.6))
        d.text((803,77),'HOME IP',fill='#F3F6FB',font=ImageFont.truetype(FONT,18))
        d.line((835,100,860,85),fill=CYAN,width=4)
    if mode=='matter':
        path([hub,b,lamp],min(.999,t/2.3),CORAL)
        d.text((330,127),'Matter: turn on',fill=CORAL,font=ImageFont.truetype(FONT,23))
        d.text((330,157),'carried over IP',fill='#CEDBE6',font=ImageFont.truetype(FONT,17))
    if mode=='bridge':
        path([hub,b,lamp],min(.999,t/2.6),CORAL)
        d.text((590,397),'BRIDGE',fill=CORAL,font=ImageFont.truetype(FONT,16))
        d.text((753,285),'Zigbee',fill='#F3F6FB',font=ImageFont.truetype(FONT,18))
        d.text((624,105),'Matter',fill=CORAL,font=ImageFont.truetype(FONT,18))
    headings={'room':'CONNECTED DEVICES','press':'PRESS','command':'DELIVER','light':'ACT','sensor':'SENSE','mesh':'FORWARD',
              'break':'ROUTE LOST','reroute':'ALTERNATIVE PATH','border':'CONNECT NETWORKS',
              'matter':'APPLICATION COMMAND','bridge':'BRIDGE PROTOCOLS'}
    d.text((45,35),headings.get(mode,mode),fill=CORAL if mode in ('break','reroute','matter','bridge') else CYAN,font=ImageFont.truetype(FONT,28))
    return im

def main():
    ROOT.mkdir(parents=True,exist_ok=True)
    catalog=ROOT/'catalog';catalog.mkdir(exist_ok=True)
    out=ROOT/'output';out.mkdir(exist_ok=True)
    rows=[]; scenes=[]; words=[]
    selected = [(BEATS[0][0], BEATS[0][1], 'room'),
                (BEATS[1][0], BEATS[1][1], 'press'), BEATS[9]]
    for i,(query,narration,mode) in enumerate(selected):
        dest=catalog/f'{i}.mp4'
        cmd=['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{W}x{H}',
             '-r',str(FPS),'-i','-','-an','-c:v','libx264','-preset','ultrafast',
             '-pix_fmt','yuv420p',str(dest)]
        with subprocess.Popen(cmd,stdin=subprocess.PIPE) as p:
            for f in range(90):p.stdin.write(frame(mode,f/FPS).tobytes())
            p.stdin.close()
            if p.wait():raise RuntimeError('fixture encode failed')
        rows.append(dict(id=f'process-{i}',file=dest.name,rights='original',approved=True,
                         creator='Codex',license='Original QA illustration',orientation='landscape',
                         sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),tags=query))
        tokens=narration.split()
        scenes.append(dict(narration=narration,visual_query=query,visual_type='realistic',
                           storyboard=[dict(first=0,last=len(tokens),phrase=narration,object=query,
                                            action='shown',framing='room',effect='visible result')]))
        for j,w in enumerate(tokens):
            t=i*3+.10+j*2.6/len(tokens)
            words.append((w,t,t+.18))
    (catalog/'clips.json').write_text(json.dumps(dict(version=1,clips=rows)))
    audio=dict(durs=[3.]*3,words=words)
    (out/'audio_manifest.json').write_text(json.dumps(audio))
    run(['ffmpeg','-v','error','-y','-f','lavfi','-i','anullsrc=r=48000:cl=stereo',
         '-t','9','-c:a','libmp3lame',str(out/'narration.mp3')])
    # Only the media search uses the existing Pixabay credentials. No other APIs.
    common.USAGE_FILE=ROOT/'usage-fixture.json'
    with patch.dict(sys.modules,{'tts':Mock(),'yt':Mock()}):
        import long_form,pipeline
        check=pipeline.verify_video
        real_run=subprocess.run
        def silent_verify(*args,**kwargs):
            def quiet(command,*a,**kw):
                if '-af' in command and 'silencedetect' in command[command.index('-af')+1]:
                    n=command.index('-af');command=command[:n]+command[n+2:]
                return real_run(command,*a,**kw)
            with patch.object(pipeline.subprocess,'run',side_effect=quiet):return check(*args,**kwargs)
        job=dict(topic={},draft=dict(title='Connected home',description='Silent process QA',
                                     chapters=[dict(title='How commands travel',paragraphs=scenes)]))
        cfg={'long':dict(width=W,height=H,font_size=31,margin_v=28,min_seconds=8,max_seconds=10),
             'video_sources':dict(local_library_root=str(catalog))}
        library = build.LocalVideoLibrary(catalog, out)
        stock_search = build.find_clip
        used_local, local_hashes = set(), set()
        def stock_then_diagram(query, orientation, width, used, cfg, **options):
            asset = stock_search(query, orientation, width, used, cfg, **options)
            if asset:
                return asset
            return library.search(query, orientation, used_local, set(), local_hashes,
                                  subject=options.get('subject'),
                                  subject_phrase=options.get('subject_phrase'))
        with patch.object(build.LocalVideoLibrary,'from_config',return_value=None), \
             patch.object(build,'find_clip',side_effect=stock_then_diagram), \
             patch.object(build,'increment_usage'),patch.object(footage,'increment_usage'), \
             patch.object(long_form.tts,'load_manifest',return_value=audio), \
             patch.object(pipeline,'verify_video',side_effect=silent_verify), \
             patch.object(long_form.yt,'upload',return_value='offline-only') as upload:
            result=long_form.render_draft(job,cfg,out)
        (ROOT/'evidence.json').write_text(json.dumps(result,indent=2))
    sheet=Image.new('RGB',(960,180),'#101827')
    for i in range(3):
        dest=ROOT/f'frame-{i}.png'
        run(['ffmpeg','-v','error','-y','-ss',str(i*3+1.8),'-i',str(out/'final.mp4'),
             '-frames:v','1','-vf','scale=320:180',str(dest)])
        sheet.paste(Image.open(dest),(i%3*320,i//3*180))
    sheet.save(ROOT/'Process-Frames.png')
    print(json.dumps(result['visual_coverage']))
if __name__=='__main__':main()
