import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pipeline


class FinalGate(unittest.TestCase):
    def test_decoding_and_stream_drift(self):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d)/"fixture.mp4"
            for seconds in ("2", "1.5"):
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                                "testsrc2=s=640x360:r=30:d=2", "-f", "lavfi", "-i",
                                "sine=d=" + seconds, "-c:v", "libx264", "-c:a", "aac", str(video)], check=True)
                if seconds == "2":
                    self.assertAlmostEqual(pipeline.verify_video(video, 1, 3, 640, 360, 29.5), 2, delta=.04)
                    data = bytearray(video.read_bytes())
                    start = data.index(b'mdat') + 4
                    data[start:start+20000] = bytes(20000)
                    video.write_bytes(data)
                    with self.assertRaisesRegex(RuntimeError, 'декодирования'):
                        pipeline.verify_video(video)
                else:
                    with self.assertRaisesRegex(RuntimeError, '120'):
                        pipeline.verify_video(video)

    def test_black_silent_and_frozen_intervals(self):
        with tempfile.TemporaryDirectory() as td:
            video=Path(td)/'gate.mp4'
            for effect, sound, reason in [('drawbox=enable=gte(t\\,2):color=black:t=fill','sine','чёрный'),
                                          ('null','anullsrc','тишина'),
                                          ('tpad=stop_mode=clone:stop_duration=16','sine','неподвижный')]:
                subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i',
                                'testsrc2=s=480x270:r=30:d=9','-f','lavfi','-i',sound,
                                '-vf',effect,'-c:v','libx264','-preset','ultrafast',
                                '-c:a','aac','-shortest',str(video)],check=True)
                with self.subTest(reason=reason), self.assertRaisesRegex(RuntimeError,reason):
                    pipeline.verify_video(video)
