import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from build import short_music_preview


def ff(*args):
    return subprocess.check_output(['ffmpeg', '-v', 'error', *map(str, args)])


class MixTest(unittest.TestCase):
    def test_preview(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            video, voice = root/'final.mp4', root/'narration.mp3'
            ff('-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=30:d=3', '-c:v', 'libx264', video)
            ff('-f', 'lavfi', '-i', 'sine=frequency=450:duration=3', voice)
            def frames(p):
                return ff('-i', p, '-map', '0:v', '-c', 'copy', '-f', 'hash', '-')
            for n in (1, 5):
                bed, output = root/f'{n}.wav', root/f'{n}.mp4'
                ff('-f', 'lavfi', '-i', f'anoisesrc=d={n}:a=0.05', bed)
                entry = dict(title='noise', author='fixture', source='lavfi', rights='test only',
                             platforms=dict.fromkeys(('youtube','instagram','tiktok'), True),
                             attribution='none', file=bed.name, sha256=hashlib.sha256(bed.read_bytes()).hexdigest())
                result = short_music_preview(root, root, entry, output)
                self.assertEqual(frames(output), frames(video))
                self.assertEqual(result['track'], entry)
                self.assertLessEqual(result['peak_dbtp'], -1)
                duration = subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0',output])
                self.assertAlmostEqual(float(duration), 3, delta=.04)
            entry['platforms']['youtube'] = False
            fallback = short_music_preview(root, root, entry, root/'fallback.mp4')
            self.assertTrue(fallback['hold'])
            self.assertIsNone(fallback['track'])
            entry['platforms']['youtube'] = True
            bed.write_bytes(b'broken')
            self.assertIsNone(short_music_preview(root, root, entry, root/'broken.mp4')['track'])
            bed.unlink()
            self.assertIsNone(short_music_preview(root, root, entry, root/'missing.mp4')['track'])
            for name, gain in [('quiet', '-60dB'), ('clipped', '30dB')]:
                bad = root/(name+'.wav')
                ff('-i', voice, '-af', 'volume='+gain, bad)
                with self.assertRaises(ValueError):
                    from short_audio import remix
                    remix(video, bad, root, None, root/'bad.mp4')
