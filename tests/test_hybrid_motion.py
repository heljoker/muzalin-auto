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
