"""Real browser smoke is restricted to the isolated Remotion CI job."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_core import build, pipeline, long_form


def ffmpeg(*args):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *map(str, args)], check=True)


@unittest.skipUnless(os.getenv('MUZALIN_REMOTION_QA') == '1', 'isolated browser smoke')
class RemotionVisualTests(unittest.TestCase):
    def test_render_draft_short_and_long(self):
        results = Path(os.environ['MUZALIN_REMOTION_QA_OUTPUT'])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            catalog = root/'catalog'
            catalog.mkdir()
            for kind, orientation, w, h in [('short','portrait',1080,1920),('long','landscape',1920,1080)]:
                with self.subTest(kind=kind):
                    rows, scenes, words = [], [], []
                    for i,(phrase, generator) in enumerate([('Zigbee switch command','testsrc2'),
                                                            ('Zigbee router receiver','smptehdbars')]):
                        out = catalog/f'{kind}-{i}.mp4'
                        ffmpeg('-f','lavfi','-i',f'{generator}=size={w}x{h}:rate=30',
                               '-t',2,'-c:v','libx264','-pix_fmt','yuv420p',out)
                        rows.append(dict(id=f'{kind}-{i}',file=out.name,approved=True,rights='original',
                                         creator='CI technical fixture',license='Original test fixture', tags=phrase,
                                         sha256=hashlib.sha256(out.read_bytes()).hexdigest(),
                                         orientation=orientation,style='brand_anime'))
                        scenes.append(dict(narration=phrase, visual_query=phrase, visual_type='animated'))
                        words.extend((word,i*2+j*.5,i*2+j*.5+.4) for j,word in enumerate(phrase.split()))
                    (catalog/'clips.json').write_text(json.dumps(dict(version=1,clips=rows)))
                    work = root/kind
                    work.mkdir()
                    (work/'audio_manifest.json').write_text(json.dumps(dict(durs=[2]*2,words=words)))
                    ffmpeg('-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t',4,work/'narration.mp3')
                    cfg = {kind:dict(width=w,height=h,font_size=round(h*.035),margin_v=round(h*.09),
                                     min_seconds=4,max_seconds=5),
                           'video_sources':dict(brand_anime_only=True,anime_renderer='remotion',
                                                local_library_root=str(catalog))}
                    draft = dict(title='Zigbee',description='Technical fixture',scenes=scenes,
                                 chapters=[dict(title='Zigbee',paragraphs=scenes)])
                    render = pipeline if kind=='short' else long_form
                    with patch.object(build,'increment_usage'), patch.object(build,'find_clip') as search, \
                         patch.object(long_form.yt,'upload',return_value='ci-dummy'):
                        result = render.render_draft(dict(id='ci',topic={},draft=draft),cfg,work)
                        search.assert_not_called()
                    self.assertEqual([a['renderer'] for a in result['assets']],['remotion','remotion'])
                    probe = subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
                        '-count_frames','-show_entries','stream=width,height,r_frame_rate,nb_read_frames',
                        '-of','json',str(work/'final.mp4')])
                    streams = json.loads(probe)['streams']
                    self.assertEqual(len(streams), 1)
                    actual = streams[0]
                    expected = dict(width=w,height=h,r_frame_rate='30/1',nb_read_frames='120')
                    self.assertEqual({key:actual[key] for key in expected}, expected)
                    ffmpeg('-i',work/'final.mp4','-map','0:v:0','-c','copy',results/f'{kind}-CI-smoke.mp4')
                    ffmpeg('-i',work/'final.mp4','-vf','fps=1,scale=iw/4:ih/4,tile=2x2',
                           '-frames:v',1,results/f'{kind}-CI-frames.png')
