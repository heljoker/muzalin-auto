"""Offline recovery stays bound to the reviewed draft and stops at mix approval."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import build, common, pipeline, worker
import art_bridge
import codex_smart as smart
import private_worker


class VisualRecovery(unittest.TestCase):
    def setUp(self):
        self.cfg = common.load_config()
        self.job = dict(id='sample', kind='short', script_revision=2, visual_recovery=True,
                        topic=dict(title='Camera'), voice_artifact_run_id=17,
                        draft=dict(title='Camera', description='A lens',
                                   scenes=[dict(role='opening_hook', narration='Two lenses')]))
        self.job['editor_receipt'] = dict(revision=2, draft=art_bridge.digest(self.job['draft']))

    def test_selective_visual_override(self):
        for mode in ('voice', 'render'):
            self.assertEqual(smart.worker_plan(self.job, mode, self.cfg)['stage'], mode)
        for change in (dict(visual_recovery=False), dict(visual_recovery='yes'), dict(kind='long'),
                       dict(script_revision=3), dict(editor_receipt=None), dict(art_receipt={'approved': True})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                smart.worker_plan(dict(self.job, **change), 'render', self.cfg)

    def test_recovery_voice_does_not_create_new_art_request(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, WORKER_MODE='voice',
                WORKER_REQUEST_ID='test'), patch.object(common, 'ROOT', Path(tmp)), \
                patch.object(common, 'load_config', return_value=self.cfg), \
                patch.object(private_worker, 'snapshot', return_value=self.job), \
                patch.object(pipeline, 'prepare_voice', return_value={'audio_seconds': 65}), \
                patch.object(worker, '_create_art_request', side_effect=AssertionError):
            worker.main()
            result = json.loads((Path(tmp) / 'worker-output/result.json').read_text())
            self.assertTrue(result['ok'])
            self.assertNotIn('art_request', result)

    def test_existing_voice_to_review_without_media_or_publication(self):
        def voice(*args, **kwargs):
            folder = Path(args[args.index('-D') + 1])
            folder.mkdir()
            (folder / 'narration.mp3').write_bytes(b'voice')
            (folder / 'audio_manifest.json').write_text(json.dumps(dict(
                words=[['Two', 0, .35], ['lenses', .4, .9]], durs=[1.])))
            (folder / 'result.json').write_text(json.dumps(dict(
                ok=True, mode='voice', job_id=self.job['id'], draft_id=worker._draft_id(self.job))))

        def encode(cmd, cwd):
            if cmd[-1] == 'final.mp4':
                self.assertIn('TWO', (cwd / 'subs.ass').read_text())
            (cwd / cmd[-1]).write_bytes(b'video')

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, WORKER_MODE='render',
                WORKER_REQUEST_ID='test'), patch.object(common, 'ROOT', Path(tmp)), \
                patch.object(common, 'load_config', return_value=self.cfg), \
                patch.object(private_worker, 'snapshot', return_value=self.job), \
                patch.object(common, 'gh', side_effect=voice), patch.object(build, 'run', side_effect=encode), \
                patch.object(pipeline, 'verify_video', return_value=65), patch.object(pipeline, 'ensure_ffmpeg'), \
                patch.object(art_bridge, 'Bridge', side_effect=AssertionError), \
                patch.object(build, '_search_assets', side_effect=AssertionError), \
                patch.object(build.LocalVideoLibrary, 'from_config', side_effect=AssertionError), \
                patch.object(pipeline.yt, 'upload', side_effect=AssertionError):
            worker.main()
            folder = Path(tmp) / 'worker-output'
            result = json.loads((folder / 'result.json').read_text())
            self.assertTrue(result['meta']['review_mix'])
            self.assertIn('Recovery', result['meta']['warning'])
            self.assertEqual(result['generation']['renderer'], 'recovery_ffmpeg')
            self.assertEqual((folder / 'preview.mp4').read_bytes(), b'video')
            self.assertEqual((folder / 'narration.mp3').read_bytes(), b'voice')
