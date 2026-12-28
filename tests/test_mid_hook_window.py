"""Regression for the owner-approved 24–36-second Shorts mid-hook window."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import sys

SRC = Path(__file__).resolve().parents[1] / "src"


class MidHookWindow(unittest.TestCase):
    def test_prepare_voice_accepts_actual_hook_window_and_rejects_outside(self):
        deps = {name: Mock() for name in (
            "build editorial llm news prompts subs shot_beats tts yt visual_style common"
        ).split()}
        deps["common"].NL = "\n"
        spec = importlib.util.spec_from_file_location("mid_hook_pipeline_fixture", SRC / "pipeline.py")
        pipeline = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, deps):
            spec.loader.exec_module(pipeline)
        scenes = [
            {"role": "opening_hook", "narration": "Ten devices changed everything."},
            {"role": "body", "narration": "The explanation continues."},
            {"role": "mid_hook", "narration": "But here is the surprising part."},
            {"role": "body", "narration": "Another detail."},
            {"role": "audience_question", "narration": "What would you choose? Tell us in the comments."},
            {"role": "final_cta", "narration": "Like, subscribe and share with friends."},
        ]
        job = {"draft": {"scenes": scenes}}
        cfg = {"short": {"min_seconds": 62, "max_seconds": 90}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(pipeline, "ensure_ffmpeg"):
            for start, allowed in ((23.9, False), (24.0, True), (24.7, True), (36.0, True), (36.1, False)):
                with self.subTest(start=start):
                    durs = [10.0, start - 10.0, 7.0, 7.0, 7.0, 65.0 - start - 21.0]
                    audio = {"durs": durs, "words": []}
                    deps["tts"].synth_scenes.return_value = audio
                    deps["tts"].enforce_min_duration.return_value = audio
                    deps["tts"].save_manifest.reset_mock()
                    if allowed:
                        self.assertEqual(pipeline.prepare_voice(job, cfg, Path(tmp))["audio_seconds"], 65.0)
                        deps["tts"].save_manifest.assert_called_once()
                    else:
                        with self.assertRaisesRegex(RuntimeError, "24–36"):
                            pipeline.prepare_voice(job, cfg, Path(tmp))
                        deps["tts"].save_manifest.assert_not_called()


if __name__ == "__main__":
    unittest.main()
