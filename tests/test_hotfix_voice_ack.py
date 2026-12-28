import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_core

import pipeline
import poll


class Hotfix(unittest.TestCase):
    def test_inclusive_short_hook(self):
        job = {'draft': {'scenes': [{'role': 'body'}, {'role': 'mid_hook'}]}}
        cfg = {'short': {'min_seconds': 62, 'max_seconds': 90}}
        with tempfile.TemporaryDirectory() as directory, patch.object(pipeline, 'ensure_ffmpeg'), patch.object(
                pipeline, '_script_roles_ok', return_value=True), patch.object(pipeline.tts, 'synth_scenes'), patch.object(
                pipeline.tts, 'save_manifest'), patch.object(pipeline.tts, 'enforce_min_duration') as audio:
            for seconds, valid in [(23.9, False), (24.0, True), (24.7, True), (26.6, True), (36.0, True), (36.1, False)]:
                with self.subTest(seconds=seconds):
                    audio.return_value = {'durs': [seconds, 65 - seconds]}
                    if valid:
                        self.assertEqual(pipeline.prepare_voice(job, cfg, Path(directory))['audio_seconds'], 65)
                    else:
                        with self.assertRaisesRegex(RuntimeError, '24–36'):
                            pipeline.prepare_voice(job, cfg, Path(directory))

    def test_ack_precedes_persist_and_duplicate_does_not_persist(self):
        order = []
        state = {}
        with patch.object(poll, '_authorized', return_value=True), patch.object(
                poll.tg, 'answer_callback', side_effect=lambda *_: order.append('ack')), patch.object(
                poll, 'save_state'), patch.object(poll.common, 'persist', side_effect=lambda *_: order.append('persist')):
            for _ in range(2):
                poll.on_callback({'id': 'test', 'data': ''}, {}, state)
        self.assertEqual(order, ['ack', 'persist', 'ack'])
