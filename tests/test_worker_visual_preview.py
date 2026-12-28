"""Check the real Shorts worker's visual routing without making media or network calls."""
import importlib.util
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def read_module(name):
    path = Path(__file__).resolve().parents[1] / "src" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkerVisualPreview(unittest.TestCase):
    def test_word_timing_selects_stock_cutaway_and_typography(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            externals = {name: Mock() for name in "common footage llm news prompts tts yt".split()}
            common, footage, tts, yt = (externals[name] for name in ("common", "footage", "tts", "yt"))
            common.ROOT = common.WORK = root
            common.NL = "\n"
            common.current_stage.return_value = "fixture"
            common.load_config.return_value = {"short": {
                "width": 1080, "height": 1920, "min_seconds": 62, "max_seconds": 90,
                "font_size": 78, "margin_v": 560,
            }}
            with patch.dict(sys.modules, externals):
                builder = read_module("build")
                sys.modules["build"] = builder
                pipeline = read_module("pipeline")
                sys.modules["pipeline"] = pipeline
                worker = read_module("worker")
                mix_review = read_module("mix_review")

            intro = ["LED", "flashes.", "Two", "frames."]
            device = "A heat pump compressor moves refrigerant.".split()
            def beat(first, phrase, subject, action, effect, **style):
                return dict(first=first, last=first + len(phrase.split()), phrase=phrase,
                            object=subject, action=action, framing="macro", effect=effect, **style)

            def stage_voice(*args, **kwargs):
                out = Path(args[args.index("-D") + 1])
                out.mkdir()
                (out / "narration.mp3").write_bytes(b"voice receipt fixture")
                (out / "audio_manifest.json").write_text("{}")
                (out / "result.json").write_text(json.dumps({
                    "ok": True, "mode": "voice", "job_id": job["id"], "draft_id": worker._draft_id(job)
                }))

            stock = SimpleNamespace(provider="pixabay", asset_id="42",
                                    url="https://example.invalid/fixture", license_name="fixture")
            footage.find_clip.return_value = stock
            footage.download.side_effect = lambda _, path: path.write_bytes(b"stock fixture")
            common.gh.side_effect = stage_voice
            tts.load_manifest.return_value = {
                "durs": [4., 2.], "words": [(word, i + .15, i + .4) for i, word in enumerate(intro[:2])]
                + [(word, i + 2., i + 2.4) for i, word in enumerate(intro[2:])]
                + [(word, 4.1 + i * .24, 4.25 + i * .24) for i, word in enumerate(device)],
            }
            scenes = [
                dict(narration=" ".join(intro), visual_type="realistic", visual_query="sensor", storyboard=[
                    beat(0, "LED flashes.", "LED", "flashes", "lit surface"),
                    beat(2, "Two frames.", "sensor", "captures", "two frames", typography="emphasis"),
                ]),
                dict(narration=" ".join(device), visual_type="animated",
                     visual_query="heat pump", mechanism="heat_pump_cycle"),
            ]
            job = dict(id="fixture", kind="short", topic={"title": "Fixtures"}, voice_artifact_run_id=42,
                       draft={"title": "Fixtures", "description": "Offline routing", "scenes": scenes})

            def write_output(command, cwd):
                if command[-1] == "final.mp4":
                    self.assertIn("ass=subs.ass", " ".join(command))
                    self.assertNotIn("amix", " ".join(command))
                    ass = (cwd / "subs.ass").read_text()
                    self.assertRegex(ass, r"Dialogue: 2,0:00:02.00,0:00:04.00,.*TWO")
                    ordinary = [line for line in ass.splitlines() if line.startswith("Dialogue: 1,")]
                    self.assertNotIn("TWO", "\n".join(ordinary))
                    self.assertIn("LED", "\n".join(ordinary))
                (cwd / command[-1]).write_bytes(b"encoder fixture")

            # Only the dynamic worker import needs the same isolated review module.
            isolated = patch.dict(sys.modules, {"mix_review": mix_review})
            isolated.start()
            self.addCleanup(isolated.stop)
            with patch.dict(os.environ, WORKER_MODE="render", WORKER_JOB_JSON=json.dumps(job)), \
                    patch.object(builder, "run", side_effect=write_output), \
                    patch("rich_device.render_segment") as cutaway, \
                    patch.object(pipeline, "ensure_ffmpeg"), \
                    patch.object(pipeline, "verify_video", return_value=66):
                worker.main()

            footage.find_clip.assert_called_once()
            self.assertEqual(footage.find_clip.call_args.args[0], "LED flashes")
            self.assertEqual(footage.find_clip.call_args.kwargs, {"require_relevance": True})
            cutaway.assert_called_once()
            self.assertEqual(cutaway.call_args.kwargs["mode"], "heat_pump_cycle")
            out = root / "worker-output"
            result = json.loads((out / "result.json").read_text())
            assets = result["meta"]["assets"]
            self.assertEqual([shot["duration"] for shot in assets], [2., 2., 2.])
            self.assertEqual(assets[0]["provider"], "pixabay")
            self.assertIsNotNone(assets[0]["sha256"])
            self.assertEqual(assets[1]["typography"], "emphasis")
            self.assertEqual(assets[2]["fallback_reason"], "rich_cutaway")
            self.assertTrue(all(not shot["visual_gap_seconds"] for shot in assets))
            self.assertTrue(result["meta"]["review_mix"])
            self.assertNotIn("video_id", result["meta"])
            self.assertTrue((out / "preview.mp4").is_file())
            yt.client.assert_not_called()
            yt.upload.assert_not_called()
            yt.publish.assert_not_called()
