"""Rebuild the approved five-image silent fixture through the portrait builder."""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import build
import subs

root = Path(sys.argv[1]).resolve()
out = Path(sys.argv[2]).resolve()
out.mkdir(exist_ok=False)
manifest = json.loads((root / 'mouse-image-beats/shot-manifest.json').read_text())
objects = ('optical mouse', 'mouse underside', 'LED', 'lens', 'sensor chip')
actions = ('reveal the camera', 'reveal the aperture', 'light the surface',
           'focus reflected light', 'compare two frames')
words, storyboard, images = [], [], {}
offset = 0.
for item, subject, action in zip(manifest, objects, actions, strict=True):
    seconds = item['duration_seconds']
    tokens = item['caption'].split()
    dt = seconds / len(tokens)
    first = len(words)
    words.extend((token, round(offset+i*dt, 6), round(offset+(i+.85)*dt, 6))
                 for i, token in enumerate(tokens))
    storyboard.append(dict(first=first, last=len(words), phrase=item['caption'],
                           object=subject, action=action, framing='close-up', effect=action))
    images[f'{subject} {action}'] = ('library-fixture:'+item['image'],
                                    root/'generated_images'/item['image'])
    offset = round(offset+seconds, 6)
subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc', '-t',
                str(offset), out/'narration.mp3'], check=True)
fmt = dict(width=720, height=1280)
scene = dict(narration=' '.join(x['caption'] for x in manifest), storyboard=storyboard)
def captions(_):
    subs.build_ass(words, out/'subs.ass', 720, 1280, 50, 300,
                   scene_durations=[offset], keyword_pulse=True)
with patch.object(build, 'increment_usage'), patch.object(
        build, 'find_clip', side_effect=AssertionError('fixture must not search stock')) as search:
    build.build_video([scene], [offset], out, fmt, 'portrait', {}, captions,
                      words=words, approved_stills=images)
    assert not search.called
rows = json.loads((out/'asset_manifest.json').read_text())
assert len(rows) == len({r['sha256'] for r in rows}) == 5
assert all(r['provider']=='approved_still' and 1 <= r['duration'] <= 3 for r in rows)
assert abs(sum(row['duration'] for row in rows)-10.6)<1e-6
subprocess.run(['ffmpeg','-v','error','-xerror','-i',out/'silent.mp4','-f','null','-'],check=True)
