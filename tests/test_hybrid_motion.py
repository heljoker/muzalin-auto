"""Smart v5. No provider, production account or external assets needed."""
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_core import build
from local_video import LocalVideoLibrary
from motion_director import apply_direction, direct, rig_for, validate_bound
from remotion_visual import render
from remotion_preview import select
from semantic_motion import restore, serialize
from shot_beats import verify_object_motion
import visual_cache


LINES = ['Inspect the phone.', 'Heat spreads through metal.', 'The circuit is closed.',
         'Current flows around the circuit.', 'Check the shaft.', 'The rotor spins.',
         'Notice the nozzle.', 'Water sprays out.', 'Look at the switch.', 'Lift the sample.']


def fixture():
    scenes = [dict(narration=line, _chapter=i//5) for i, line in enumerate(LINES)]
    words = [(word, 2.5*i+.2*j, 2.5*i+.2*j+.15)
             for i, line in enumerate(LINES) for j,word in enumerate(line.split())]
    return scenes, dict(words=words, durs=[2.5]*len(scenes))


class HybridMotion(unittest.TestCase):
    def test_smart_avoids_provider_retries_and_keeps_cues(self):
        scenes, data = fixture()
        with patch('llm.ask_json', side_effect=AssertionError('unexpected provider')):
            for short in (True,False):
                beats = (direct(scenes, data, dict(codex_smart=True)) if short else
                         serialize(scenes, data['durs'], data['words'], dict(codex_smart=True), private=True))
                inserts = [b for b in beats if b['kind']=='mechanism']
                sample = select(beats)
                self.assertTrue({0,1,9}.issubset(sample))
                self.assertTrue(9 <= sum(beats[i]['duration'] for i in sample) <= 12)
                self.assertEqual([b['rig']['type'] for b in inserts],
                                 ['heat_spread','current','rotor','water_jet'])
                self.assertEqual([round(b['cue']*build.FPS) for b in inserts], [6,6,12,6])
                kinds = iter(['character_lean','hand_point','object_lift','object_turn','hand_reach','character_nod'])
                edits = [dict(shot=i,kind=next(kinds)) for i,b in enumerate(beats) if 'rig' not in b]
                result = apply_direction(beats, edits, physical=True)
                validate_bound(result, data['words'], build.FPS)
                planned, _, _ = restore(scenes, data['durs'], (result, list(range(len(beats)))))
                self.assertEqual([s['_motion_request']['chapter'] for s in planned], [0]*5+[1]*5)
                with self.assertRaises(ValueError):
                    apply_direction(beats, [dict(e, kind='hand_point') for e in edits], physical=True)
                result[1] = dict(result[1], rig=dict(type='rotor'))
                with self.assertRaises(ValueError):
                    restore(scenes, data['durs'], (result, list(range(len(beats)))))

    def test_no_invented_mechanism(self):
        for phrase in ('The rotor never spins.', 'Heat can move.', 'If water sprays.',
                       'Heat is trapped.', 'Water stops flowing.', 'Current does not flow.'):
            self.assertIsNone(rig_for(phrase))

    def test_resume_after_second_chapter_fails(self):
        def part(*args, output, **kwargs):
            if args[1] == ['B'] and not cache.get('run'):
                raise subprocess.CalledProcessError(1, 'render')
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                            'color=blue:s=96x64:r=30:d=0.5',output],check=True)

        with TemporaryDirectory() as folder, patch.dict(os.environ, ART_BRIDGE_TOKEN='fixture'), \
                patch('remotion_visual._render',side_effect=part) as renderer, \
                patch('common.gh') as download, patch('common.increment_usage'):
            root = Path(folder)
            cache = dict(binding=['job','rev',1])
            def assemble():
                return visual_cache.render(root, ['A','B'], [15,15], 96,64,30, [True]*2,
                                           [dict(chapter=i) for i in range(2)], ['A','B'], cache)
            with self.assertRaisesRegex(RuntimeError,'главы 2'):
                assemble()
            saved = (root/'picture.enc').read_bytes()
            download.side_effect = lambda *a, **kw: (Path(a[-1])/'picture.enc').write_bytes(saved)
            cache['run'] = 1
            self.assertEqual(assemble(), {0})
            self.assertEqual([call.args[1] for call in renderer.call_args_list], [['A'],['B'],['B']])
            frames = subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
                      '-count_frames','-show_entries','stream=nb_read_frames','-of','csv=p=0',root/'silent.mp4'])
            self.assertEqual(int(frames),30)

    @unittest.skipUnless(os.getenv('MUZALIN_REMOTION_QA') == '1', 'isolated browser render')
    def test_render_four_rigs(self):
        scenes, data = fixture()
        beats = direct(scenes, data, dict(codex_smart=True))
        library = object.__new__(LocalVideoLibrary)
        for style,w,h in [('short',360,640),('long',640,360)]:
            with TemporaryDirectory() as folder:
                root = Path(folder)
                motions = []
                for b in beats:
                    if b['kind'] != 'mechanism':
                        continue
                    request = dict(b)
                    if style == 'short':
                        request.pop('chapter')
                    motion = dict(kind='mechanism', subject=b['subject'], caption_zone='bottom')
                    motions.append(library._motion(dict(motion=motion), request))
                subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                                f'color=0x143341:s={w}x{h}:r=30:d=2.5',str(root/'plate.mp4')],check=True)
                counts = [75]*4
                render(root, ['plate.mp4']*4, counts, w, h, 30, [True]*4, motions=motions)
                activity = []
                verify_object_motion(root/'silent.mp4', motions, counts, 30, activity=activity)
                self.assertTrue(all(t > 1 for t in activity), activity)
                target = os.environ.get('MUZALIN_REMOTION_QA_OUTPUT')
                if target:
                    Path(target).mkdir(exist_ok=True, parents=True)
                    shutil.copy(root/'silent.mp4', Path(target)/f'hybrid-{style}.mp4')
                    subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(root/'silent.mp4'),
                                    '-vf','fps=2/5,tile=2x2','-frames:v','1',
                                    str(Path(target)/f'hybrid-{style}.png')],check=True)


@unittest.skipUnless(os.getenv('MUZALIN_REMOTION_QA') == '1', 'isolated browser render')
class PrivateScreenTests(unittest.TestCase):
    def exercise(self, topic, line):
        import art_bridge as art
        import studio_sample
        from test_art_bridge import MemoryGitHub, CFG
        from test_physical_motion import sprite
        db = MemoryGitHub()
        bridge = art.Bridge(CFG,session=db,token='fixture')
        lines = [f'Inspect the {topic}.', line, 'Look at this detail.', 'Observe the result.']
        scenes = [dict(narration=v) for v in lines]
        timing = [(w, i*2.5+j*.2, i*2.5+j*.2+.15)
                  for i,v in enumerate(lines) for j,w in enumerate(v.split())]
        beats = direct(scenes,dict(durs=[2.5]*4,words=timing),dict(codex_smart=True))
        self.assertEqual(beats[1]['kind'],'mechanism')
        edits = [dict(shot=i,kind=k) for i,k in zip([0,2,3],['character_lean','hand_point','object_turn'])]
        beats = apply_direction(beats,edits,physical=True)
        binding = dict(orientation='portrait',job_id=topic,draft_id='a'*64)
        key=art.digest(binding)
        commit='d'*40
        path=lambda name:bridge._path(key,name)
        req=dict(binding=binding,beats=beats)
        db.files[path('request.json'),None]=art.canonical(req)
        order=art.canonical(dict(commit=commit,request_digest=art.digest(req)))
        db.files[path('sample.json'),None]=db.files[path('samples/'+commit+'/started.json'),None]=order
        with TemporaryDirectory() as folder:
            root=Path(folder)
            sprite(root/'cel.png')
            cel=(root/'cel.png').read_bytes()
            db.files[path('sample/cel.png'),commit]=cel
            rows=[]
            backgrounds=('24213b','143341','38291c','18372a')
            for i,(b,background) in enumerate(zip(beats,backgrounds,strict=True)):
                name=f'base-{i}.mp4'
                subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                                f'color=0x{background}:s=360x640:r=30:d=2.5',str(root/name)],check=True)
                base=(root/name).read_bytes()
                db.files[path('sample/'+name),commit]=base
                motion=dict(kind=b['kind'],subject=b['subject'],caption_zone='bottom')
                if b['kind']!='mechanism':
                    motion.update(file='cel.png',sha256=art.sha256(cel).hexdigest(),box=[.2,.25,.6,.4])
                rows.append(dict(shot=i,id=str(i),approved=True,rights='original',creator='fixture',
                    license='fixture',tags=topic,style='brand_anime',orientation='portrait',motion=motion,
                    file=name,sha256=art.sha256(base).hexdigest()))
            db.files[path('sample/clips.json'),commit]=art.canonical(dict(version=1,clips=rows))
            (root/'stage').mkdir()
            studio_sample.render_sample(bridge,key,commit,root/'stage')
            self.assertGreater(len(db.files[path('samples/'+commit+'/control.mp4'),None]),1000)
            for sheet in ('open.jpg', 'rest.jpg'):
                self.assertTrue(db.files[path('samples/'+commit+'/'+sheet),None].startswith(bytes.fromhex('ffd8')))

    def test_phone(self):
        self.exercise('phone','Heat spreads through metal.')

    def test_dishwasher(self):
        self.exercise('dishwasher','Water sprays out.')

    def test_motor(self):
        self.exercise('motor','The rotor spins.')
