"""Exercise the opt-in file adapter and a real offline FFmpeg preview."""
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))


def load(name):
    spec = importlib.util.spec_from_file_location(name, SRC / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    return module


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class LocalVideoTests(unittest.TestCase):
    def setUp(self):
        space = TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.root = Path(space.name)
        self.catalog = self.root / 'catalog'
        self.catalog.mkdir()
        self.asset = self.catalog / 'approved.mp4'
        self.media('-f', 'lavfi', '-i', 'testsrc2=s=540x960:r=30',
                   '-t', '3', '-threads', '2', '-c:v', 'libx264', '-preset', 'ultrafast',
                   str(self.asset))
        self.digest = sha256(self.asset.read_bytes()).hexdigest()
        self.row = dict(id='approved', file='approved.mp4', approved=True,
                        rights='original', creator='Test fixture', license='Original test pattern',
                        orientation='portrait', tags='optical sensor mouse', sha256=self.digest)
        self.deps = {n: Mock() for n in ('common', 'requests', 'llm', 'news', 'yt', 'edge_tts')}
        self.common = self.deps['common']
        self.common.ROOT = self.common.WORK = self.root
        self.common.NL = '\n'
        self.common.current_stage.return_value = 'test'
        self.cfg = {'video_sources': {'local_library_root': str(self.catalog)}}

    def media(self, *arguments):
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *arguments], check=True)

    def write_catalog(self, *rows):
        (self.catalog / 'clips.json').write_text(json.dumps({'version': 1, 'clips': rows}))

    def test_invalid_unsafe_duplicate_and_disabled_sources(self):
        outside = self.root / 'outside.mp4'
        shutil.copyfile(self.asset, outside)
        (self.catalog / 'linked.mp4').symlink_to(outside)
        bad_clip = b'This is not a clip.'
        (self.catalog / 'bad.mp4').write_bytes(bad_clip)
        self.write_catalog(
            dict(self.row, id='00-rights', approved=False),
            dict(self.row, id='01-escape', file='../outside.mp4'),
            dict(self.row, id='02-link', file='linked.mp4'),
            dict(self.row, id='03-broken', file='bad.mp4', sha256=sha256(bad_clip).hexdigest()),
            dict(self.row, id='04-absent', file='absent.mp4'),
            dict(self.row, id='05-wrong-hash', sha256='1' * 64),
            dict(self.row, id='06-url', file='https://example.invalid/asset.mp4'),
            self.row, dict(self.row, id='renamed'),
        )
        with patch.dict(sys.modules, self.deps):
            module = load('local_video')
        cls = module.LocalVideoLibrary
        self.assertIsNone(cls.from_config({}, self.root))
        self.assertIsNone(cls.from_config({'video_sources': 'disabled'}, self.root))
        self.assertIsNone(cls.from_config({'video_sources': {'local_library_root': str(self.root / 'none')}}, self.root))
        library = cls.from_config(self.cfg, self.root)
        used, hashes = set(), set()
        self.assertIsNone(library.search('tropical beach', 'portrait', used, set(), hashes))
        self.assertIsNone(library.search('optical sensor', 'landscape', used, set(), hashes))
        chosen = library.search('optical sensor', 'portrait', used, set(), hashes)
        self.assertEqual(chosen.asset_id, 'approved')
        self.assertEqual(chosen.local_path.read_bytes(), self.asset.read_bytes())
        self.assertIsNone(library.search('optical sensor', 'portrait', used, set(), hashes))
        self.assertIsNone(library.search('optical sensor', 'portrait', set(), set(), {self.digest}))
        self.assertEqual(library.search('optical sensor', 'portrait', set(),
                                        {('local_library', 'approved')}, set()).asset_id, 'renamed')

    def test_worker_uses_approved_local_mp4_before_stock_without_upload(self):
        self.write_catalog(self.row)
        self.cfg['short'] = dict(width=540, height=960, min_seconds=2.9, max_seconds=3.2,
                                 font_size=42, margin_v=280)
        self.common.load_config.return_value = self.cfg
        speech = 'Optical sensor'
        job = dict(id='local-fixture', kind='short', topic={'title': speech}, voice_artifact_run_id=42,
                   draft=dict(title=speech, description='Offline clip adapter test', scenes=[
                       dict(narration=speech, visual_query=speech, visual_type='realistic')]))
        with patch.dict(sys.modules, self.deps):
            footage = load('footage')
            footage.find_clip = Mock(side_effect=AssertionError('Local clip should win'))
            builder = load('build')
            load('pipeline')
            load('mix_review')
            worker = load('worker')

            def restore_voice(*args, **kwargs):
                dest = Path(args[args.index('-D') + 1])
                dest.mkdir()
                self.media('-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '3',
                           str(dest / 'narration.mp3'))
                (dest / 'audio_manifest.json').write_text(json.dumps({
                    'durs': [3.0], 'words': [['Optical', .2, .6], ['sensor', 1.1, 1.5]]}))
                (dest / 'result.json').write_text(json.dumps({
                    'ok': True, 'mode': 'voice', 'job_id': job['id'], 'draft_id': worker._draft_id(job)}))

            self.common.gh.side_effect = restore_voice
            original = builder.run

            def bounded_threads(command, cwd):
                original([*command[:2], '-filter_threads', '2', '-filter_complex_threads', '2',
                          *command[2:-1], '-threads', '2', command[-1]], cwd)

            with patch.dict(os.environ, WORKER_MODE='render', WORKER_REQUEST_ID='a'*32), patch('private_worker.snapshot', return_value=job),                     patch.object(builder, 'run', side_effect=bounded_threads):
                worker.main()
        footage.find_clip.assert_not_called()
        meta = json.loads((self.root / 'worker-output' / 'result.json').read_text())['meta']
        self.assertEqual(meta['assets'][0]['provider'], 'local_library')
        self.assertEqual(meta['assets'][0]['sha256'], self.digest)
        self.assertEqual(meta['assets'][0]['source_url'], '')
        self.assertEqual(meta['visual_coverage']['media_percent'], 100.0)
        self.assertTrue(meta['review_mix'])
        self.assertNotIn('video_id', meta)
        self.deps['yt'].client.assert_not_called()
        self.deps['yt'].upload.assert_not_called()
