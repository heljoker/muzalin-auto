"""Restored previews start on fresh workers; FFmpeg must be prepared before use."""
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / "src"


class RestoredMixDependencies(unittest.TestCase):
    def test_restore_prepares_dependencies_before_remix_and_private_upload(self):
        modules = {name: Mock() for name in ("common", "pipeline", "short_audio")}
        common, pipeline, audio = (modules[n] for n in ("common", "pipeline", "short_audio"))
        spec = importlib.util.spec_from_file_location("mix_restore_fixture", SRC / "mix_review.py")
        mix = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(mix)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            common.ROOT = root
            saved = root / "saved"
            saved.mkdir()
            (saved / "preview.mp4").write_bytes(b"fixture video")
            (saved / "narration.mp3").write_bytes(b"fixture narration")
            meta = {"draft_id": "draft", "mix_hash": mix.digest(saved / "preview.mp4"),
                    "voice_hash": mix.digest(saved / "narration.mp3"), "track": None,
                    "voice_only": True}
            (saved / "result.json").write_text(json.dumps({"ok": True, "job_id": "job",
                                                         "mode": "render", "meta": meta}))
            common.gh.side_effect = lambda *args, **kwargs: shutil.copytree(saved, args[-1])
            ready = [False]

            def ensure():
                ready[0] = True

            def remix(video, narration, catalog, entry, preview, level):
                if not ready[0]:
                    raise FileNotFoundError(2, "No such file or directory", "ffmpeg")
                shutil.copyfile(video, preview)
                return {"track": None}

            def verify(*args, **kwargs):
                if not ready[0]:
                    raise FileNotFoundError(2, "No such file or directory", "ffprobe")
                return 63.0

            pipeline.ensure_ffmpeg.side_effect = ensure
            audio.remix.side_effect = remix
            pipeline.verify_video.side_effect = verify
            pipeline.yt.upload.return_value = "abcdefghijk"
            cfg = {"short": {"width": 1080, "height": 1920, "min_seconds": 62, "max_seconds": 90}}
            job = {"id": "job", "draft": {"description": "Fixture"}, "mix_run": 42,
                   "mix_hash": meta["mix_hash"], "voice_only": True}
            out = root / "remix"
            out.mkdir()
            result = mix.process(job, cfg, out, "draft")
            self.assertTrue(result["review_mix"])
            pipeline.ensure_ffmpeg.assert_called_once()
            pipeline.yt.upload.assert_not_called()

            ready[0] = False  # New worker has no FFmpeg again.
            out = root / "approval"
            out.mkdir()
            job["approve_mix"] = meta["mix_hash"]
            result = mix.process(job, cfg, out, "draft")
            self.assertEqual(result["video_id"], "abcdefghijk")
            self.assertEqual(mix.digest(out / "final.mp4"), meta["mix_hash"])
            self.assertEqual(pipeline.ensure_ffmpeg.call_count, 2)
            pipeline.yt.upload.assert_called_once()


if __name__ == "__main__":
    unittest.main()
