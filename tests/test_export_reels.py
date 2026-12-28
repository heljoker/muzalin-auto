import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'src' / 'export_reels.py'


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class ReelsExport(unittest.TestCase):
    def test_cli_receipt_codec_and_conflicts(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            out = root / 'exports'
            out.mkdir()
            stem = 'short-qa-abcdefghijk'
            master = root / (stem + '.mp4')
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=navy:s=1080x1920:r=30',
                            '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '3.1',
                            '-threads', '2', '-c:v', 'libx264', '-c:a', 'aac', str(master)], check=True)
            sha = hashlib.sha256(master.read_bytes()).hexdigest()
            receipt = root / (stem + '.json')
            value = {'kind': 'short', 'job_id': 'qa', 'video_id': 'abcdefghijk', 'sha256': sha}
            command = [sys.executable, str(SCRIPT), str(root), stem, str(out)]
            receipt.write_text(json.dumps(dict(value, sha256='bad')))
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(list(out.iterdir()), [])
            receipt.write_text(json.dumps(value))
            success = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(success.returncode, 0, success.stderr)
            derivative = out / (stem + '-reels.mp4')
            old = derivative.read_bytes()
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(derivative.read_bytes(), old)
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), sha)
