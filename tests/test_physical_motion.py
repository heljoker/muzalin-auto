"""Offline v4 direction, transparent cels, timing and measured coverage."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

from test_core import build
from test_semantic_motion import ffmpeg
import motion_director as director
import remotion_visual
from semantic_motion import restore, serialize
from shot_beats import verify_object_motion, visual_coverage


def shot(kind):
    return dict(kind=kind, frames=60, fps=30, cue=0., duration=2.)


def sprite(path):
    image = Image.new('RGBA', (128, 128))
    ImageDraw.Draw(image).polygon([(10, 32), (120, 21), (83, 91), (19, 110)], fill='#ff7755')
    image.save(path)


class PhysicalDirectionTests(unittest.TestCase):
    def test_explicit_gestures_keep_voice_timing_and_restore_both_formats(self):
        kinds = list(director.GESTURES)
        scenes = [dict(narration='The switch stays still.') for _ in kinds]
        words = [(word, 2*i+j*.25, 2*i+j*.25+.2)
                 for i, scene in enumerate(scenes) for j, word in enumerate(scene['narration'].split())]
        durs = [2]*len(kinds)
        for shorts in (True, False):
            source = serialize(scenes, durs, words, {'_local_motion_only': True}, private=True, shorts=shorts)
            for beat, kind in zip(source, ('hold','reveal','cutaway','explode','pulse','transfer')):
                beat.update(kind=kind, art='old overlay')
            edits = [dict(shot=i, kind=k) for i,k in enumerate(kinds)]
            beats = director.apply_direction(source, edits, physical=True)
            self.assertTrue(all(b['art'] == 'old overlay' for b in source[:6]))
            for old, new in zip(source, beats):
                self.assertIn('transparent RGBA PNG', new['art'])
                for key in ('subject','action','parent','frames','line'):
                    self.assertEqual(old[key], new[key])
            planned, spans, _ = restore(scenes, durs, (beats, list(range(len(beats)))))
            self.assertEqual([s['_motion_request']['kind'] for s in planned], kinds)
            self.assertEqual(spans, durs)
            self.assertEqual(director.apply_direction(beats, [], physical=True), beats)
            self.assertAlmostEqual(director.coverage(beats, physical=True), (6*60+9)/(7*60))
            if shorts:
                director.validate_bound(beats, words, build.FPS)

    def test_invalid_or_inadequate_direction(self):
        edit = dict(shot=0, kind='hand_point')
        for original, edits in [
            ([shot('reveal')], []), ([shot('spin')], [edit]), ([shot('mechanism')], [edit]),
            ([shot('hold')], [dict(edit, kind='spin')]), ([shot('hold')], [dict(edit, cue=1)]),
            ([shot('hold')], [dict(edit, kind=[])]), ([shot('hold'),shot('spin')], [edit, edit]),
            ([dict(shot('hold'), frames=7)], [edit]),
        ]:
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                director.apply_direction(original, edits, physical=True)

    def test_metrics_distinguish_masks_and_failed_motion(self):
        rows = [dict(motion=kind, duration=2., visual_gap_seconds=0., motion_seconds=seconds,
                     motion_changed_fraction=score, active_seconds=.2 if score else 0.)
                for kind, seconds, score in [('character_blink',.3,.5), ('object_turn',2,.4),
                                             ('cutaway',2,.6), ('spin',2,0), ('pulse',2,.5)]]
        report = visual_coverage(rows)
        self.assertEqual(report['physical_percent'], 23.)
        self.assertEqual(report['character_percent'], 3.)
        self.assertEqual(report['object_percent'], 20.)
        self.assertEqual(report['editorial_percent'], 20.)
        self.assertEqual(report['active_frame_percent'], 8.)

    def test_alpha_rejects_empty_and_opaque_plates(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/'cel.png'
            for mode, value in [('RGB','red'), ('RGBA','red'), ('RGBA',0)]:
                Image.new(mode, (64,64), value).save(path)
                with self.assertRaises(ValueError):
                    remotion_visual._check_gesture(path)
            sprite(path)
            remotion_visual._check_gesture(path)

    @unittest.skipUnless(os.getenv('MUZALIN_REMOTION_QA') == '1', 'isolated browser run')
    def test_rendered_gestures_move_in_their_box(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            sprite(root/'cel.png')
            ffmpeg('-f','lavfi','-i','color=0x101827:s=320x480:r=30:d=1',root/'still.mp4')
            motions = [dict(kind=kind, box=[.2,.3,.6,.4], cue=.2, file=str(root/'cel.png'))
                       for kind in director.GESTURES]
            n = len(motions)
            remotion_visual.render(root, ['still.mp4']*n, [30]*n, 320, 480, 30, [True]*n, motions=motions)
            activity = []
            verify_object_motion(root/'silent.mp4', motions, [30]*n, 30, activity=activity)
            self.assertTrue(all(0 < t <= .8 for t in activity))
