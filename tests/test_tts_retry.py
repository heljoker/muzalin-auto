import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import tts


class AudioRetry(unittest.TestCase):
    def test_only_damaged_scene_is_requested_again(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = subprocess.check_output([
                'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                'sine=frequency=440:duration=0.4', '-f', 'mp3', 'pipe:1'])
            calls = []

            async def speak(text, voice, rate, path):
                calls.append(text)
                damaged = text == 'second' and calls.count(text) == 1
                path.write_bytes(b'invalid' if damaged else sample)
                return []

            with patch.object(tts, '_speak', speak), patch.object(asyncio, 'sleep', AsyncMock()):
                result = tts.synth_scenes([{'narration': 'first'}, {'narration': 'second'}],
                                          {'tts_voice': 'test', 'tts_rate': '+0%'}, root)
            self.assertEqual(calls, ['first', 'second', 'second'])
            self.assertEqual(len(result['durs']), 2)
            self.assertGreater(tts.duration(root / 'narration.mp3'), 0)

    def test_duration_rejects_invalid_numbers(self):
        for value in (b'NaN', b'0', b'-2', b'inf', b'N/A'):
            with self.subTest(value=value), patch.object(subprocess, 'check_output', return_value=value):
                with self.assertRaises(ValueError):
                    tts.duration('scene.mp3')
