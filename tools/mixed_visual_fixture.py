"""Silent samples of the three visual treatments via the portrait builder."""
from pathlib import Path
import json
import resource
import subprocess
import sys
from time import monotonic
from unittest.mock import patch

import build
import subs

start = monotonic()
archive = Path(sys.argv[1]).resolve()
out = Path(sys.argv[2]).resolve()
out.mkdir()
original = json.loads((archive/'mouse-image-beats/shot-manifest.json').read_text())[0]
picture = archive/'generated_images'/original['image']
phrases = [original['caption'], 'Light reflects back.', 'Compare 2 frames.',
           'In heating mode the heat pump moves heat around its refrigerant circuit.']
durs = [2., 2.2, 2.2, 6.]
scenes, words = [], []
elapsed = 0.
for i, (phrase, duration) in enumerate(zip(phrases, durs)):
    subject, action = [('optical mouse', 'reveal its camera'), ('light', 'reflect'),
                       ('sensor', 'compare frames'), ('heat pump', 'transfer heat')][i]
    tokens = phrase.split()
    step = duration/len(tokens)
    words += [(word, round(elapsed+n*step, 6), round(elapsed+(n+.85)*step, 6))
              for n, word in enumerate(tokens)]
    if i == 3:
        scenes.append(dict(narration=phrase, visual_type='infographic',
                           mechanism='heat_pump_cycle', visual_query='heat pump'))
    else:
        scenes.append(dict(narration=phrase, storyboard=[dict(
            first=0, last=len(tokens), phrase=phrase, object=subject, action=action,
            framing='close-up', effect=action, typography=[None,'sequence','emphasis'][i])]))
    elapsed += duration

def ff(*args):
    subprocess.run(['ffmpeg','-nostdin','-v','error','-y',*map(str,args)],check=True)

ff('-f','lavfi','-i','anullsrc','-t',elapsed,out/'narration.mp3')
def captions(centered):
    subs.build_ass(words, out/'subs.ass', 720, 1280, 50, 300,
                   scene_durations=durs, centered_scenes=centered - {3}, keyword_pulse=True)
with patch.object(build, 'increment_usage'), patch.object(build, 'find_clip') as search:
    final = build.build_video(scenes,durs,out,dict(width=720,height=1280),'portrait',{},
                              captions, words=words,
                              approved_stills={'optical mouse reveal its camera':('approved:mouse',picture)})
    search.assert_not_called()
rows = json.loads((out/'asset_manifest.json').read_text())
assert [r['typography'] for r in rows] == [None,'sequence','emphasis',None]
assert rows[0]['provider']=='approved_still' and rows[3]['fallback_reason']=='rich_cutaway'
assert all(r['visual_gap_seconds']==0 for r in rows)
path = out/'Mixed-Visual-Review.mp4'
ff('-i',final,'-map','0:v:0','-c','copy',path)
ff('-xerror','-i',path,'-f','null','-')
ff('-i',path,'-vf',"select='eq(n,24)+eq(n,110)+eq(n,166)+eq(n,270)',scale=180:320,tile=4x1",
   '-frames:v',1,out/'Mixed-Visual-Frames.png')
parent = resource.getrusage(resource.RUSAGE_SELF)
child = resource.getrusage(resource.RUSAGE_CHILDREN)
print(f'wall={monotonic()-start:.2f}s cpu={parent.ru_utime+parent.ru_stime+child.ru_utime+child.ru_stime:.2f}s')
