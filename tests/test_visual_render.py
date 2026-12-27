"""Offline regression tests: no Pixabay, TTS, LLM, Telegram or YouTube access."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
import footage
import subs
from visual_style import PALETTE
from video_providers import VideoAsset


def _ffmpeg(*args):
    return subprocess.run(['ffmpeg', '-v', 'error', '-y', *map(str, args)],
                          check=True, capture_output=True).stdout


class CaptionTests(unittest.TestCase):
    def test_caption_timing_animation_keywords_and_scene_placement(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'subs.ass'
            subs.build_ass([
                ('268', 0, .31), ('horsepower', .32, .68), ('motor', .7, .99),
                ('Share', 1.0, 1.30), ('your', 1.31, 1.55), ('thoughts!', 1.56, 1.90),
            ], path, 1080, 1920, 78, 560, keywords=['electric motor', 'horsepower'],
                coral_ranges=[(1, 2)], scene_durations=[1, 1], centered_scenes={0})
            events = [x for x in path.read_text().splitlines() if x.startswith('Dialogue:')]
            self.assertTrue(events)
            self.assertIn(r'\an5\move(', events[0])
            self.assertIn(r'\fs92', events[0])
            self.assertIn(r'\fad(', events[0])
            self.assertIn(r'\t(', events[0])
            self.assertIn('&H00F8BD38', events[0])
            self.assertIn('268', events[0])
            self.assertIn('HORSEPOWER', events[0])
            self.assertTrue(any(r'\an2\move(' in e and '&H00658AFF' in e for e in events))
            self.assertTrue(all(r'\R' not in e and r'\T(' not in e for e in events))
            # Every event stays at or before the next scene/group boundary.
            for previous, following in zip(events, events[1:]):
                self.assertLessEqual(previous.split(',')[2], following.split(',')[1])
            self.assertEqual(subs._ts(59.999), '0:01:00.00')

    def test_line_wrap_and_ass_literal_safety(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'subs.ass'
            words = [('EXTRAORDINARILY', 0, .35), ('COMPLICATED', .35, .7),
                     ('MECHANISM', .7, 1), (r'{\pos(0,0)}', 1.1, 1.4)]
            subs.build_ass(words, path, 1080, 1920, 78, 560, group=5)
            events = [x for x in path.read_text().splitlines() if x.startswith('Dialogue:')]
            self.assertGreater(len(events), 1)
            self.assertTrue(all(e.count(r'\N') <= 1 for e in events))
            self.assertNotIn(r'{\POS', ''.join(events))
            self.assertIn('｛＼POS(0,0)｝', ''.join(events))

    def test_cumulative_frame_boundaries(self):
        durs = [3.03] * 20
        counts = list(build._scene_frame_counts(durs))
        self.assertEqual(sum(counts), 1818)
        self.assertTrue(all(x > 0 for x in counts))


class StockFallbackTests(unittest.TestCase):
    def test_missing_key_no_network(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {'PIXABAY_API_KEY': ''}), \
                patch.object(footage, 'CACHE_DIR', Path(td)), patch.object(footage, 'increment_usage'), \
                patch.object(footage._session, 'get') as get:
            self.assertIsNone(footage.find_clip('electric motor closeup', 'portrait', 1080, set()))
            get.assert_not_called()

    def test_search_is_not_replaced_by_generic_technology(self):
        with patch.object(footage, 'increment_usage'), patch.object(footage, '_cached_hits', return_value=[]) as hits:
            self.assertIsNone(footage.find_clip('electric motor closeup', 'portrait', 1080, set()))
            self.assertEqual([c.args[0] for c in hits.call_args_list], ['electric motor closeup', 'electric motor'])

    def test_rate_limit_uses_cache_and_does_not_retry_api(self):
        response = Mock(status_code=429, headers={'Retry-After': '60'})
        with tempfile.TemporaryDirectory() as td, patch.object(footage, 'CACHE_DIR', Path(td)), \
                patch.object(footage, '_blocked_until', 0.0), patch.object(footage, 'increment_usage'), \
                patch.object(footage._session, 'get', return_value=response) as get:
            self.assertEqual(footage._cached_hits('electric motor', 'fixture-key'), [])
            self.assertEqual(footage._cached_hits('wireless transformer', 'fixture-key'), [])
            get.assert_called_once()


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class OfflineRenderTests(unittest.TestCase):
    def test_long_fixture_has_no_black_flash_on_repeat(self):
        from tools.offline_long import fixture
        with tempfile.TemporaryDirectory() as td:
            clip = Path(td) / 'loop.mp4'
            fixture('https://example.invalid/101827', clip)
            result = subprocess.run(
                ['ffmpeg', '-nostats', '-stream_loop', '1', '-i', str(clip),
                 '-vf', 'blackdetect=d=0.01:pix_th=0.03', '-f', 'null', '-'],
                capture_output=True, check=True, text=True)
            self.assertNotIn('black_start:', result.stderr)

    def test_real_ffmpeg_render_with_valid_missing_and_corrupt_footage(self):
        for orientation, width, height in [('portrait', 480, 854), ('landscape', 854, 480)]:
            with self.subTest(orientation=orientation), tempfile.TemporaryDirectory() as td:
                out = Path(td)
                scenes = [{'visual_type': 'realistic', 'visual_query': q}
                          for q in ('missing footage', 'broken footage', 'fixture video', 'download failure')]
                scenes.append({'visual_type': 'infographic'})
                durs = [1.1] * len(scenes)
                words = [('TECH', i * 1.1 + .05, i * 1.1 + .6) for i in range(len(scenes))]
                # Silence is only a synthetic test fixture, not production narration.
                _ffmpeg('-f', 'lavfi', '-i', 'anullsrc=r=24000:cl=mono', '-t', '5.5',
                        '-c:a', 'libmp3lame', out / 'narration.mp3')
                _ffmpeg('-f', 'lavfi', '-i', f'color=red:s={width}x{height}:r=30',
                        '-t', '0.6', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', out / 'fixture.mp4')
                broken = VideoAsset('https://example.invalid/broken', 'pixabay', 'broken', 'fixture')
                valid = VideoAsset('https://example.invalid/valid', 'pixabay', 'valid', 'fixture')
                failed = VideoAsset('https://example.invalid/failed', 'pixabay', 'failed', 'fixture')

                def download(url, path):
                    if url.endswith('broken'):
                        path.write_bytes(b'not media')
                    elif url.endswith('valid'):
                        shutil.copyfile(out / 'fixture.mp4', path)
                    else:
                        raise RuntimeError('fixture download failed')

                seen = []
                def captions(fallback):
                    seen.append(fallback)
                    subs.build_ass(words, out / 'subs.ass', width, height, 34, 100,
                                   keywords=['tech'], palette=PALETTE, scene_durations=durs,
                                   centered_scenes=fallback)

                with patch.object(build, 'find_clip', side_effect=[None, broken, valid, failed]), \
                        patch.object(build, 'download', side_effect=download), patch.object(build, 'increment_usage'):
                    final = build.build_video(scenes, durs, out, {'width': width, 'height': height},
                                              orientation, {}, prepare_captions=captions)

                manifest = json.loads((out / 'asset_manifest.json').read_text())
                self.assertEqual(seen, [{0, 1, 3, 4}])
                self.assertEqual([m['fallback_reason'] for m in manifest],
                                 ['stock_unavailable', 'render_failed', '', 'download_failed', 'infographic'])
                self.assertEqual(manifest[2]['provider'], 'pixabay')
                self.assertTrue(all(m['provider'] == 'generated_graphic' for i, m in enumerate(manifest) if i != 2))
                self.assertFalse(list(out.glob('visual_text_*')))
                meta = json.loads(subprocess.check_output([
                    'ffprobe', '-v', 'error', '-show_entries',
                    'format=duration:stream=codec_type,width,height,r_frame_rate,sample_rate,channels',
                    '-of', 'json', str(final)]))
                video = next(s for s in meta['streams'] if s['codec_type'] == 'video')
                audio = next(s for s in meta['streams'] if s['codec_type'] == 'audio')
                self.assertEqual((video['width'], video['height'], video['r_frame_rate']), (width, height, '30/1'))
                self.assertEqual((audio['sample_rate'], audio['channels']), ('48000', 2))
                self.assertAlmostEqual(float(meta['format']['duration']), 5.5, delta=.08)
                # The original background moves even before captions are burnt in.
                first = _ffmpeg('-ss', '0.2', '-i', out / 's00.mp4', '-frames:v', '1',
                                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-')
                later = _ffmpeg('-ss', '0.8', '-i', out / 's00.mp4', '-frames:v', '1',
                                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-')
                self.assertNotEqual(first, later)
                # libass must actually draw a high-contrast caption in the centre.
                rendered = _ffmpeg('-ss', '0.35', '-i', final, '-frames:v', '1',
                                   '-vf', f'crop={width//2}:{height//3}:{width//4}:{height//3}',
                                   '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-')
                bright = sum(g > 150 and b > 180 for _, g, b in zip(rendered[::3], rendered[1::3], rendered[2::3]))
                self.assertGreater(bright, 100)


if __name__ == '__main__':
    unittest.main()
