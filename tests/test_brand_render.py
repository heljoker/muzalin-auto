"""Exercise the actual Short/Long render entry points with offline visual fixtures."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_core import build, long_form, pipeline
from mechanism import mechanism_for


MESH = ("A Zigbee mesh carries a command from a wireless wall switch. "
        "The first router goes offline. The second powered router carries the command "
        "to the lamp receiver. The lamp turns on after delivery.")
SCENE = {'narration': MESH, 'visual_type': 'infographic', 'visual_query': 'zigbee mesh switch',
         'mechanism': 'zigbee_mesh'}
ART = {'narration': 'The wall switch sits inside the house.',
       'visual_type': 'animated', 'visual_query': 'wall switch house',
       'art_direction': 'brand_anime'}


def ffmpeg(*args):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *map(str, args)],
                   capture_output=True, check=True)


class BrandRenderTests(unittest.TestCase):
    def test_mesh_requires_the_supported_subject_and_action(self):
        self.assertEqual(mechanism_for(SCENE), 'zigbee_mesh')
        for narration in (MESH.replace('Zigbee', 'Thread'), MESH.replace('goes offline', 'still works'),
                          MESH.replace('turns on', 'dims'), 'A Zigbee mesh has many routers.'):
            self.assertIsNone(mechanism_for(dict(SCENE, narration=narration)))
        rows, lengths, parents = build._visual_shots([SCENE], [13], [], 'Zigbee mesh')
        self.assertAlmostEqual(sum(lengths), 13)
        self.assertAlmostEqual(sum(dt for row, dt in zip(rows, lengths)
                                   if mechanism_for(row)), 8)
        self.assertTrue(all(0 < dt <= 3 for dt in lengths))
        self.assertEqual(parents, [0] * len(rows))

    def test_entry_points_render_mesh_and_use_a_rights_checked_local_clip(self):
        review = os.getenv('MUZALIN_BRAND_QA_DIR')
        approved_art = os.getenv('MUZALIN_BRAND_QA_ART')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(review or temp)
            stock = root / 'catalog'
            stock.mkdir(parents=True, exist_ok=True)
            catalog = []
            for kind, orientation in [('short', 'portrait'), ('long', 'landscape')]:
                size = ((1080, 1920) if kind == 'short' else (1920, 1080)) if review else (
                        (432, 768) if kind == 'short' else (768, 432))
                w, h = size
                clip = stock / f'{kind}.mp4'
                source = (['-loop', '1', '-i', Path(approved_art) / f'{kind}.png', '-vf',
                           f'scale={w}:{h}:force_original_aspect_ratio=decrease,'
                           f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x101827,setsar=1']
                          if approved_art else ['-f', 'lavfi', '-i', f'color=0x24344b:s={w}x{h}:r=30'])
                ffmpeg(*source, '-t', 2, '-r', 30, '-c:v', 'libx264', '-preset', 'ultrafast',
                       '-pix_fmt', 'yuv420p', clip)
                catalog.append(dict(id=kind, file=clip.name, approved=True, rights='original',
                                    creator='muzalinAI QA', license='Original offline QA asset',
                                    sha256=sha256(clip.read_bytes()).hexdigest(), orientation=orientation,
                                    style='brand_anime', tags='wall switch house'))
                (stock / 'clips.json').write_text(json.dumps(dict(version=1, clips=catalog)))
                out = root / kind
                out.mkdir()
                ffmpeg('-f', 'lavfi', '-i', 'anoisesrc=r=48000:c=pink:a=0.06:s=17', '-t', 10, out / 'narration.mp3')
                words = []
                for scene, start, length in [(SCENE, 0, 8), (ART, 8, 2)]:
                    tokens = scene['narration'].split()
                    step = length / len(tokens)
                    words.extend([word, start+i*step, start+(i+.85)*step] for i, word in enumerate(tokens))
                (out / 'audio_manifest.json').write_text(json.dumps(dict(durs=[8, 2], words=words)))
                size_cfg = dict(width=w, height=h, font_size=round(h*.034),
                                margin_v=round(h*.09), min_seconds=9, max_seconds=11)
                cfg = {kind: size_cfg, 'video_sources': {'local_library_root': str(stock)}}
                scenes = [SCENE, ART]
                draft = dict(title='Zigbee mesh wall switch', description='Offline QA', scenes=scenes,
                             chapters=[dict(title='Zigbee mesh', paragraphs=scenes)])
                module = pipeline if kind == 'short' else long_form
                with patch.object(module, 'ensure_ffmpeg'), patch.object(build, 'increment_usage'), \
                     patch.object(build, 'find_clip', side_effect=AssertionError('external search')) as search, \
                     patch.object(long_form.yt, 'upload', return_value='offline-test') as upload:
                    result = module.render_draft(dict(id='offline', draft=draft, topic={}), cfg, out)
                    self.assertEqual(upload.call_count, int(kind == 'long'))
                    search.assert_not_called()
                self.assertAlmostEqual(sum(row['duration'] for row in result['assets']), 10)
                self.assertAlmostEqual(sum(row['duration'] for row in result['assets']
                                           if row['fallback_reason'] == 'rich_cutaway'), 8)
                asset = result['assets'][-1]
                self.assertEqual((asset['provider'], asset['asset_id'], asset['art_direction']),
                                 ('local_library', kind, 'brand_anime'))
                ffmpeg('-xerror', '-i', out / 'final.mp4', '-f', 'null', '-')
