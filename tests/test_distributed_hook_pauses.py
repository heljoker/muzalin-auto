"""Near-boundary hook correction through the actual Shorts voice preparation."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / "src"


def load(name, deps):
    spec = importlib.util.spec_from_file_location("fixture_" + name, SRC / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, deps):
        spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class DistributedHookPauses(unittest.TestCase):
    def setUp(self):
        deps = {name: Mock() for name in (
            "build editorial llm news prompts subs shot_beats yt visual_style common edge_tts"
        ).split()}
        deps["common"].NL = "\n"
        self.tts = load("tts", deps)
        deps["tts"] = self.tts
        self.pipeline = load("pipeline", deps)
        self.cfg = {"short": {"min_seconds": 62, "max_seconds": 90}}
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.out = Path(self.td.name)

    def simulate(self, before, tail, after):
        # Pure tone is a synthetic test signal, not generated speech.
        roles = ["opening_hook"] + ["body"] * (len(before) - 1) + ["mid_hook"]
        roles += ["body"] * (len(after) - 3) + ["audience_question", "final_cta"]
        lines = {"opening_hook": "Ten examples.", "body": "Some details.",
                 "mid_hook": "But here's the surprise.",
                 "audience_question": "What do you think? Tell us in the comments.",
                 "final_cta": "Like, subscribe and share with friends."}
        scenes = [{"role": role, "narration": lines[role]} for role in roles]
        durations = before + after
        self.assertEqual(len(scenes), len(durations))
        source = {}
        def synthesizer(*args):
            words = []
            for index, seconds in enumerate(durations):
                extra = tail if index < len(before) else 0.15
                speech = seconds - extra
                path = self.out / ("a%02d.mp3" % index)
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=450:duration={speech}", "-af", f"apad=pad_dur={extra}",
                    "-c:a", "libmp3lame", "-b:a", "128k", str(path)], check=True)
                source[index] = (self.tts._decoded_duration(path), hashlib.sha256(path.read_bytes()).hexdigest())
                words.append([(f"scene{index}", 0.10, speech - 0.10)])
            return words
        with patch.object(self.pipeline, "ensure_ffmpeg"), patch.object(self.tts, "_synth_any", side_effect=synthesizer):
            result = self.pipeline.prepare_voice({"draft": {"scenes": scenes}}, self.cfg, self.out)
        manifest = self.tts.load_manifest(self.out / "audio_manifest.json")
        old_durs = [source[i][0] for i in range(len(durations))]
        old_hook = sum(old_durs[:len(before)])
        new_hook = sum(manifest["durs"][:len(before)])
        deltas = [new-old for old,new in zip(old_durs,manifest["durs"])]
        self.assertTrue(24 <= new_hook <= 36)
        self.assertTrue(62 <= result["audio_seconds"] <= 90)
        self.assertGreaterEqual(sum(abs(d) > 0.05 for d in deltas[:len(before)]), 2)
        self.assertLessEqual(max(abs(d) for d in deltas[:len(before)]), 0.60)
        for i in range(len(before),len(durations)):
            self.assertAlmostEqual(deltas[i],0.0,places=6)
            self.assertEqual(hashlib.sha256((self.out / ("a%02d.mp3" % i)).read_bytes()).hexdigest(), source[i][1])
        self.assertAlmostEqual(manifest["words"][len(before)][1],new_hook + .1,places=3)
        self.assertLess(abs(self.tts._decoded_duration(self.out/"narration.mp3")-sum(manifest["durs"])),.12)
        return old_hook, new_hook

    def test_early_voice_is_padded_across_existing_scene_breaks(self):
        old, new = self.simulate([7.7, 7.7, 7.9], 0.15, [8, 10, 9, 7, 8])
        self.assertTrue(23 <= old < 24)
        self.assertGreater(new, old)

    def test_late_voice_removes_only_verified_tail_silence(self):
        old, new = self.simulate([9.05, 9.10, 9.10, 9.10], 0.45, [8, 8, 8, 8])
        self.assertTrue(36 < old <= 37)
        self.assertLess(new, old)

    def test_late_without_safe_silence_keeps_speech_and_rejects(self):
        durs, words, hashes = [], [], []
        cursor = 0.0
        for i, seconds in enumerate((18.2, 18.2, 28.0)):
            p = self.out / ("a%02d.mp3" % i)
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            f"sine=frequency=450:duration={seconds}", str(p)], check=True)
            measured = self.tts.duration(p)
            durs.append(measured)
            words.append((f"scene{i}", cursor + 0.1, cursor + seconds - 0.01))
            cursor += measured
            hashes.append(hashlib.sha256(p.read_bytes()).hexdigest())
        self.tts._concat_audio(self.out, 3)
        corrected = self.tts.adjust_mid_hook_pauses({"durs": durs, "words": words},
                                                    self.out, 2, 24, 36, 62, 90)
        self.assertGreater(sum(corrected["durs"][:2]), 36)
        self.assertEqual(hashes, [hashlib.sha256((self.out / ("a%02d.mp3" % i)).read_bytes()).hexdigest()
                                 for i in range(3)])

    def test_large_deviation_or_no_audio_does_not_weaken_gate(self):
        for durs in ([10, 12, 43], [18, 19.2, 28], [12, 11.6, 65]):
            audio = {"durs": durs, "words": []}
            self.assertIs(self.tts.adjust_mid_hook_pauses(audio,self.out,2,24,36,62,90),audio)


if __name__ == "__main__":
    unittest.main()
