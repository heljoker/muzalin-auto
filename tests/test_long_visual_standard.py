import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))


class LongVisualStandard(unittest.TestCase):
    def test_uncovered_opening_stops_before_upload(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(sys.modules, {'yt': Mock(), 'tts': Mock()}):
            import long_form
            out = Path(temp)
            (out / 'narration.mp3').touch()
            (out / 'audio_manifest.json').touch()
            narration = 'Zigbee mesh works with a coordinator; Thread mesh uses a border router.'
            words = [(w, i * .6, i * .6 + .4) for i, w in enumerate(narration.split())]
            scene = dict(narration=narration, visual_query='generic animation', visual_type='realistic')
            job = dict(draft=dict(title='Zigbee and Thread', description='', chapters=[
                dict(title='Opening', paragraphs=[scene])]))
            cfg = {'long': dict(width=640, height=360, font_size=24, margin_v=25)}
            def build_fixture(scenes, durs, root, fmt, orientation, cfg, **kwargs):
                expanded, lengths, _ = long_form.build._visual_shots(
                    scenes, durs, kwargs['words'], kwargs['title'], planned_long=True)
                self.assertGreaterEqual(len(expanded), 4)
                self.assertTrue(all(0 < duration <= 3 for duration in lengths))
                self.assertAlmostEqual(sum(lengths), 10)
                self.assertEqual(orientation, 'landscape')
                self.assertTrue(all(not row['visual_query'] for row in expanded))
                (root / 'asset_manifest.json').write_text(json.dumps([
                    dict(duration=d, visual_gap_seconds=d, editorial_coverage=False)
                    for d in lengths]))
                return root / 'final.mp4'
            with patch.object(long_form, 'ensure_ffmpeg'), \
                 patch.object(long_form.tts, 'load_manifest', return_value={'durs': [10], 'words': words}), \
                 patch.object(long_form.build, 'build_video', side_effect=build_fixture), \
                 patch('pipeline.verify_video', return_value=360), patch.object(long_form.yt, 'upload') as upload:
                with self.assertRaisesRegex(RuntimeError, 'Приватная загрузка не начата'):
                    long_form.render_draft(job, cfg, out)
                upload.assert_not_called()

    def test_grounded_landscape_search_rejects_unrelated_stock(self):
        import build
        import footage
        def hit(number, tags):
            return {'id': number, 'tags': tags, 'videos': {'medium': dict(
                width=1920, height=1080, url=f'https://example.invalid/{number}')}}
        with patch.object(footage, '_cached_hits', return_value=[
            hit(1, 'trees space viral marketing'), hit(2, 'thread border router')]), \
             patch.object(footage, 'increment_usage'):
            assets, _ = build._search_assets([
                dict(visual_query='thread border router', _opening_subject={'thread'})
            ], 'landscape', 1920, {}, planned_long=True)
        self.assertEqual(assets[0].asset_id, '2')

    def test_green_screen_is_detected_in_encoded_shot(self):
        import shutil
        import subprocess
        import build
        if not shutil.which('ffmpeg'):
            self.skipTest('ffmpeg required')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'shot.mp4'
            for colour, expected in (('lime', True), ('0x101827', False)):
                subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                                f'color={colour}:s=96x54:d=1', str(path)], check=True)
                self.assertEqual(build._mostly_green(path), expected)

    def test_compound_device_rejects_network_switch(self):
        import build
        import footage
        scene = dict(narration='A light switch starts a command.', visual_query='light switch')
        words = [(word, i*.35, i*.35+.2) for i, word in enumerate(scene['narration'].split())]
        shots, _, _ = build._visual_shots([scene], [3.], words, planned_long=True)
        def hit(number, tags):
            return {'id': number, 'tags': tags, 'videos': {'medium': dict(
                width=1920, height=1080, url=f'https://example.invalid/{number}')}}
        with patch.object(footage, '_cached_hits', return_value=[
                hit(14900, 'light, network switch'), hit(2, 'wall switch')]), \
                patch.object(footage, 'increment_usage'):
            assets, _ = build._search_assets(shots, 'landscape', 1920, {}, planned_long=True)
        self.assertEqual(assets[0].asset_id, '2')
