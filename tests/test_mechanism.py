import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
import footage
import subs
from mechanism import mechanism_for


class Mechanisms(unittest.TestCase):
    def test_metadata_rejects_unrelated_or_invalid(self):
        for mode in ('belt_drive', [], 'unknown'):
            self.assertIsNone(mechanism_for(dict(mechanism=mode, narration='A piston compresses gas inside a cylinder.')))
        self.assertEqual(mechanism_for(dict(mechanism='piston_compression',
            narration='The piston enters the cylinder to compress the gas.')), 'piston_compression')

    def test_rank_real_tags_before_orientation(self):
        def hit(i,tags):
            return dict(id=i,tags=tags,videos={'medium':dict(url=str(i),width=1080,height=1920)})
        with patch.object(footage,'increment_usage'), patch.object(footage,'_cached_hits',
                return_value=[hit(1,'car road'),hit(2,'belt pulleys')]) as search:
            self.assertEqual(footage.find_clip('belt pulley','portrait',1080,set()).asset_id,'2')
            search.return_value = [hit(1,'car road')]
            self.assertIsNone(footage.find_clip('belt pulley','portrait',1080,set()))

    def test_two_cutaways_through_video_builder(self):
        width,height=360,640
        scenes=[dict(mechanism=m,visual_type='infographic',narration=t) for m,t in [
            ('piston_compression','The piston enters the cylinder to compress the gas.'),
            ('belt_drive','The moving belt makes the second pulley turn.')]]
        with tempfile.TemporaryDirectory() as directory, patch.object(build,'increment_usage'), patch.object(
                build,'find_clip',side_effect=AssertionError('Unexpected network lookup')):
            out=Path(directory)
            def ff(*args):
                return subprocess.check_output(['ffmpeg','-v','error','-y',*map(str,args)])
            ff('-f','lavfi','-i','anullsrc=r=48000','-t','4',out/'narration.mp3')
            def captions(_):
                subs.build_ass([('piston',.1,.35),('pulley',2.1,2.4)], out/'subs.ass',width,height,32,130,
                    keywords=['piston','pulley'],scene_durations=[2,2],keyword_pulse=True)
            video=build.build_video(scenes,[2,2],out,dict(width=width,height=height),'portrait',{},captions)
            ff('-xerror','-i',video,'-f','null','-')
            for second in (0,2):
                def sample(t):
                    return ff('-ss',str(second+t),'-i',video,'-vf','crop=260:240:50:110',
                          '-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-')
                self.assertNotEqual(sample(.3),sample(1.6))
            ass=(out/'subs.ass').read_text()
            self.assertIn('Dialogue: 1,0:00:00.10,',ass)
            self.assertIn('Dialogue: 1,0:00:02.10,',ass)
            self.assertIn(r'\fscy115',ass)
            self.assertEqual(len(json.loads((out/'asset_manifest.json').read_text())),2)
