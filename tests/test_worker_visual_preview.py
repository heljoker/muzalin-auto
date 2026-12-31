"""Check the real Shorts worker's visual routing without making media or network calls."""
import importlib.util
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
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
            externals = {name: Mock() for name in
                         "common requests llm news prompts tts yt long_form send_topics topic_task tg".split()}
            common, tts, yt = (externals[name] for name in ("common", "tts", "yt"))
            common.ROOT = common.WORK = root
            common.NL = "\n"
            common.current_stage.return_value = "fixture"
            common.usage_snapshot.return_value = {}
            common.load_config.return_value = {"short": {
                "width": 1080, "height": 1920, "min_seconds": 62, "max_seconds": 90,
                "font_size": 78, "margin_v": 560,
            }}
            with patch.dict(sys.modules, externals):
                footage = read_module("footage")
                sys.modules["footage"] = footage
                builder = read_module("build")
                sys.modules["build"] = builder
                pipeline = read_module("pipeline")
                sys.modules["pipeline"] = pipeline
                worker = read_module("worker")
                mix_review = read_module("mix_review")
                poll = read_module("poll")
            self.addCleanup(poll._dispatch_pool.shutdown)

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

            def hit(asset_id, tags):
                return {"id": asset_id, "tags": tags, "videos": {"medium": {
                    "url": f"https://example.invalid/{asset_id}", "width": 1080, "height": 1920,
                }}}
            hits = {
                "LED flashes": [hit(40, "tropical beach"), hit(41, "LED flashes"),
                                hit(42, "LED flashes")],
                "laser spot": [hit(42, "laser spot LED flashes")],
                "lens focuses": [hit(43, "lens focuses")],
                "glass reflections": [hit(40, "tropical beach")],
                "PCB controller": [hit(41, "PCB controller")],
            }
            footage._cached_hits = Mock(side_effect=lambda query, _: hits.get(query, []))
            history_bytes = b"already used footage"
            bytes_by_id = {"42": b"new footage", "43": history_bytes}
            footage.download = Mock(side_effect=lambda url, path: path.write_bytes(
                bytes_by_id[url.rsplit("/", 1)[1]]))
            builder.download = footage.download
            common.gh.side_effect = stage_voice
            tts.load_manifest.return_value = {
                "durs": [4., 2., 2., 2., 2., 2.], "words": [(word, i + .15, i + .4) for i, word in enumerate(intro[:2])]
                + [(word, i + 2., i + 2.4) for i, word in enumerate(intro[2:])]
                + [(word, 4.1 + i * .24, 4.25 + i * .24) for i, word in enumerate(device)]
                + [("Laser", 6.1, 6.7), ("spot", 7.1, 7.6)],
            }
            scenes = [
                dict(narration=" ".join(intro), visual_type="realistic", visual_query="sensor", storyboard=[
                    beat(0, "LED flashes.", "LED", "flashes", "lit surface"),
                    beat(2, "Two frames.", "sensor", "captures", "two frames", typography="emphasis"),
                ]),
                dict(narration=" ".join(device), visual_type="animated",
                     visual_query="heat pump", mechanism="heat_pump_cycle"),
            ]
            for query in list(hits)[1:]:
                scenes.append(dict(narration=query, visual_type="realistic", visual_query=query))
            scenes[2]["storyboard"] = [beat(0, "Laser spot", "laser", "spot", "visible point")]
            job = dict(id="fixture", kind="short", topic={"title": "Fixtures"}, voice_artifact_run_id=42,
                       draft={"title": "Fixtures", "description": "Offline routing", "scenes": scenes})

            # A different job persisted this asset receipt before this dispatch.
            completed = json.loads(json.dumps([{"id": "previous", "kind": "short",
                "completed_at": 10, "assets": [{"provider": "pixabay", "asset_id": "41",
                                               "sha256": sha256(history_bytes).hexdigest()}]}]))
            dispatch = {"current": job, "completed": completed}
            common.dispatch_worker.side_effect = lambda mode, snapshot: snapshot
            self.assertTrue(poll._start_worker(dispatch, job, "render"))
            job = poll._dispatch[1].result(timeout=2)
            self.assertEqual(job["recent_visual_assets"], [
                ["pixabay", "41", sha256(history_bytes).hexdigest()]])
            self.assertNotIn("recent_visual_assets", dispatch["current"])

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
            with patch.dict(os.environ, WORKER_MODE="render", WORKER_REQUEST_ID='a'*32), patch('private_worker.snapshot', return_value=job), \
                    patch.object(builder, "run", side_effect=write_output), \
                    patch("rich_device.render_segment") as cutaway, \
                    patch.object(pipeline, "ensure_ffmpeg"), \
                    patch.object(pipeline, "verify_video", return_value=66):
                worker.main()

            self.assertEqual(sorted(call.args[0].rsplit("/", 1)[1] for call in footage.download.call_args_list),
                             ["42", "43"])
            cutaway.assert_called_once()
            self.assertEqual(cutaway.call_args.kwargs["mode"], "heat_pump_cycle")
            out = root / "worker-output"
            result = json.loads((out / "result.json").read_text())
            assets = result["meta"]["assets"]
            self.assertEqual([shot["duration"] for shot in assets], [2.] * 7)
            self.assertEqual(assets[0]["provider"], "pixabay")
            self.assertIsNotNone(assets[0]["sha256"])
            self.assertEqual(assets[1]["typography"], "emphasis")
            self.assertEqual(assets[2]["fallback_reason"], "rich_cutaway")
            self.assertEqual([row["fallback_reason"] for row in assets[3:]], [
                "stock_unavailable", "recent_content", "stock_unavailable", "stock_unavailable"])
            self.assertEqual(assets[3]["typography"], "sequence")
            self.assertEqual(result["meta"]["visual_coverage"]["gap_seconds"], 6)
            self.assertEqual(result["meta"]["visual_coverage"]["media_percent"], 14.3)
            self.assertEqual(result["meta"]["visual_coverage"]["fallback_percent"], 85.7)
            self.assertTrue(result["meta"]["review_mix"])
            self.assertNotIn("video_id", result["meta"])
            self.assertTrue((out / "preview.mp4").is_file())
            yt.client.assert_not_called()
            yt.upload.assert_not_called()
            yt.publish.assert_not_called()

class OpeningRegression(unittest.TestCase):
    def test_airpods_opening_requires_subject_and_distinct_short_shots(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            externals = {name: Mock() for name in
                         "common requests llm news prompts tts yt".split()}
            common = externals["common"]
            common.ROOT = common.WORK = root
            common.NL = "\n"
            with patch.dict(sys.modules, externals):
                footage = read_module("footage")
                sys.modules["footage"] = footage
                builder = read_module("build")
                sys.modules["build"] = builder
                pipeline = read_module("pipeline")

            def hit(asset_id, tags):
                return {"id": asset_id, "tags": tags, "videos": {"medium": {
                    "url": f"https://example.invalid/{asset_id}", "width": 1080, "height": 1920,
                }}}

            footage._cached_hits = Mock(return_value=[
                hit(152408, "phone alert animation cartoon character"),
                hit(150001, "AirPods phone alert animation Bluetooth earbuds"),
                hit(150002, "AirPods earbuds walk away charging case"),
            ])
            builder.download = Mock(side_effect=lambda url, path: path.write_bytes(url.encode()))
            narration = "AirPods can trigger a phone alert when you walk away from your earbuds"
            scene = dict(narration=narration, visual_query="phone alert animation",
                         visual_type="animated", role="opening_hook")
            job = {"topic": {}, "draft": {"title": "AirPods Lost Alert", "description": "",
                                          "scenes": [scene]}}
            duration = 8.164917
            words = [(word, i * .62, i * .62 + .4) for i, word in enumerate(narration.split())]
            cfg = {"short": {"width": 360, "height": 640, "font_size": 26,
                             "margin_v": 180, "min_seconds": 8, "max_seconds": 10}}

            frames = []

            def encode(cmd, cwd):
                if "-frames:v" in cmd:
                    frames.append(int(cmd[cmd.index("-frames:v") + 1]))
                (cwd / cmd[-1]).write_bytes(b"encoder fixture")

            with patch.object(pipeline, "ensure_ffmpeg"), \
                    patch.object(pipeline, "_load_prepared_audio", return_value={
                        "durs": [duration], "words": words}), \
                    patch.object(pipeline, "verify_video", return_value=duration), \
                    patch.object(builder, "run", side_effect=encode):
                result = pipeline.render_draft(job, cfg, root)

            assets = result["assets"]
            self.assertTrue(footage._cached_hits.call_args_list[0].args[0] == "AirPods phone alert")
            self.assertNotIn("152408", [row["asset_id"] for row in assets])
            self.assertGreaterEqual(len(assets), 3)
            self.assertTrue(all(0 < row["duration"] <= 3 for row in assets))
            self.assertAlmostEqual(sum(row["duration"] for row in assets), duration)
            self.assertEqual(len(frames), len(assets))
            self.assertTrue(all(0 < count <= 90 for count in frames))
            self.assertEqual(sum(frames), round(duration * 30))
            stock = [row["asset_id"] for row in assets if row["provider"] == "pixabay"]
            self.assertEqual(stock, ["150001", "150002"])
            self.assertEqual([row["query"] for row in assets], ["", "AirPods phone alert", "AirPods walk away", "AirPods earbuds"])
            self.assertEqual(assets[0]["fallback_reason"], "spoken_visual_query_unavailable")
            self.assertGreater(result["visual_coverage"]["gap_seconds"], 0)
            self.assertEqual(result["visual_coverage"]["graphic_percent"], 0)

    def test_overlapping_word_marks_keep_spoken_phrases(self):
        beats = read_module("shot_beats")
        words = [("AirPods", 0.1, 2.2), ("phone", 2.0, 2.6), ("alert", 2.7, 3.1),
                 ("earbuds", 5.3, 5.8)]
        shots = beats.plan(words, 8.164917, [{"first": 999}])
        self.assertEqual(" ".join(shot["phrase"] for shot in shots if shot["phrase"]),
                         "AirPods phone alert earbuds")
        self.assertTrue(all(shot["end"] - shot["start"] <= 3 for shot in shots))
