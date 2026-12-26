import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
import subs
from visual_style import PALETTE


class SceneCache(unittest.TestCase):
    def test_asset_content_and_duration_change(self):
        with tempfile.TemporaryDirectory() as td, patch.object(build, 'run') as render:
            out = Path(td)
            (out / 's00.mp4').write_bytes(b'encoded')
            cmd = ['ffmpeg', '-frames:v', '30', 's00.mp4']
            first = build._render_segment(out, cmd, 'old', {})
            self.assertTrue(build._render_segment(out, cmd, 'old', first)['reused'])
            self.assertFalse(build._render_segment(out, cmd, 'new', first)['reused'])
            cmd[2] = '31'
            self.assertFalse(build._render_segment(out, cmd, 'old', first)['reused'])
            self.assertEqual(render.call_count, 3)

    def test_no_production_history(self):
        with tempfile.TemporaryDirectory() as td, patch.object(build, 'run'), \
                patch.object(build, 'increment_usage'), patch.dict(os.environ, {'GITHUB_ACTIONS': 'true'}):
            out = Path(td)
            build.build_video([{'visual_type': 'infographic'}], [1], out,
                              {'width': 360, 'height': 640}, 'portrait', {'local_scene_cache': True})
            self.assertFalse((out / 'scene_history.jsonl').exists())
            self.assertNotIn('key', json.loads((out / 'asset_manifest.json').read_text())[0])

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
    def test_local_rebuild_and_repair(self):
        with tempfile.TemporaryDirectory() as td, patch.object(build, 'increment_usage'), \
                patch.dict(os.environ, {'GITHUB_ACTIONS': ''}), patch.object(build, 'run', wraps=build.run) as render:
            out = Path(td)
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=24000:cl=mono',
                            '-t', '2', '-c:a', 'libmp3lame', out / 'narration.mp3'], check=True)
            subs.build_ass([('TEST', 0, .35)], out / 'subs.ass', 216, 384, 18, 40, palette=PALETTE)
            scenes = [{'visual_type': 'infographic', 'role': r}
                      for r in ('opening_hook', 'mid_hook', 'audience_question', 'body')]
            scenes[-1]['visual_template'] = 'timeline'

            def rebuild():
                render.reset_mock()
                final = build.build_video(scenes, [.5] * 4, out, {'width': 216, 'height': 384},
                                          'portrait', {'local_scene_cache': True})
                self.assertGreater(final.stat().st_size, 0)
                return [call.args[0][-1] for call in render.call_args_list]

            mux = ['silent.mp4', 'final.mp4']
            self.assertEqual(rebuild(), ['s00.mp4', 's01.mp4', 's02.mp4', 's03.mp4'] + mux)
            self.assertEqual(rebuild(), mux)
            scenes[1]['visual_template'] = 'comparison'
            self.assertEqual(rebuild(), ['s01.mp4'] + mux)
            (out / 's00.mp4').write_bytes(b'damaged')
            self.assertEqual(rebuild(), ['s00.mp4'] + mux)
            history = [json.loads(row) for row in (out / 'scene_history.jsonl').read_text().splitlines()]
            self.assertEqual(len(history), 4)
            self.assertEqual([r['reused'] for r in history[2]], [True, False, True, True])
            self.assertNotEqual(history[1][1]['segment_sha256'], history[2][1]['segment_sha256'])
            subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', out / 'final.mp4', '-f', 'null', '-'],
                           check=True)
