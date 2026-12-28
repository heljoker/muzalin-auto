"""Offline Telegram acceptance with durable state and external service fixtures."""
import importlib.util
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / "src"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, SRC / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CloudAcceptance(unittest.TestCase):
    def test_private_receipt_survives_lost_dispatch_reply_and_stop(self):
        with TemporaryDirectory() as folder, patch.dict(
            os.environ, TELEGRAM_OWNER_ID="", POLL_MINUTES="0"
        ):
            root = Path(folder)
            persisted = root / "state-fixture.json"
            state = {"queue": [], "control": {}}
            deps = {name: Mock() for name in (
                "common llm long_form pipeline news prompts trends topic_task tg requests yt"
            ).split()}
            common, tg, yt = (deps[k] for k in ("common", "tg", "yt"))
            common.NL = "\n"
            common.env.return_value = "42"
            common.WORK = root / "work"
            common.usage_snapshot.return_value = {}
            common.STATE_FILE = root / "legacy-absent"
            common.load_state.side_effect = lambda: json.loads(persisted.read_text())
            common.save_state.side_effect = lambda value: (root / "local.json").write_text(json.dumps(value))
            def persist(_):
                next_state = root / "next.json"
                next_state.write_bytes((root / "local.json").read_bytes())
                next_state.replace(persisted)
                return True
            common.persist.side_effect = persist
            tg.get_updates.return_value = []
            with patch.dict(sys.modules, deps):
                deps["send_topics"] = load_module("send_topics")
                sys.modules["send_topics"] = deps["send_topics"]
                poll, recovered = load_module("poll"), load_module("poll")
            self.addCleanup(poll._dispatch_pool.shutdown)
            self.addCleanup(recovered._dispatch_pool.shutdown)

            def send(number, text, callback=False):
                sender = {"id": 42}
                message = {"chat": sender, "from": sender, "text": text, "message_id": number}
                update = {"callback_query": {
                    "from": sender, "message": message, "id": str(number), "data": text
                }} if callback else {"message": message}
                poll.consume_update(dict(update, update_id=number), {}, state)

            def complete_dispatch():
                poll._dispatch[1].result(timeout=2)
                poll._tick_dispatch(state)

            topics = [{"title": "Device " + str(i), "angle": "mechanism",
                       "visual_idea": "cutaway"} for i in range(5)]
            send(1, "/topic optical devices")
            task = deps["topic_task"].TopicTask.return_value
            task.request = state["topic_request"].copy()
            task.process.poll.return_value = None
            self.assertIs(poll._tick_topics({}, state, None), task)
            self.assertIs(poll._tick_topics({}, state, task), task)
            task.process.poll.return_value = 0
            task.result.return_value = {"id": task.request["id"], "topics": topics}
            self.assertIsNone(poll._tick_topics({}, state, task))

            runs = {}
            def dispatch(mode, snapshot):
                saved = json.loads(persisted.read_text())["current"]
                self.assertEqual(saved["dispatch_request_id"], snapshot["dispatch_request_id"])
                run = len(runs) + 101
                runs[run] = (mode, snapshot["dispatch_request_id"])
                if run == 104:
                    raise TimeoutError("dispatch accepted, response lost")
                return run
            common.dispatch_worker.side_effect = dispatch
            common.matches_worker_run.side_effect = lambda run, req: runs.get(run, ("", None))[1] == req
            common.worker_status.return_value = ("completed", "success")

            proposal = state["proposal"]["id"]
            send(2, "toggle:" + proposal + ":0", True)
            send(3, "queue:" + proposal, True)
            complete_dispatch()
            job = state["current"]
            job_id = job["id"]

            def artifact(run, result, name=None, payload="{}"):
                path = root / ("artifact-" + str(run))
                path.mkdir()
                if name:
                    (path / name).write_text(payload)
                common.download_worker_artifact.return_value = result, path

            artifact(101, {"ok": True, "mode": "draft", "job": {
                "id": job_id, "draft": {"title": "Optical device"}
            }})
            poll._worker_finished(state)
            self.assertEqual(job["status"], "await_script_approval")
            approval = "approve_script:" + job_id + ":1"
            send(4, approval, True)
            send(4, approval, True)
            send(5, approval, True)
            complete_dispatch()
            artifact(102, {"ok": True, "mode": "voice", "job_id": job_id,
                           "audio": {"audio_seconds": 66}}, "audio_manifest.json")
            poll._worker_finished(state)
            complete_dispatch()
            artifact(103, {"ok": True, "mode": "render", "job_id": job_id, "meta": {
                "review_mix": True, "mix_hash": "preview", "voice_only": True
            }}, "preview.mp4")
            poll._worker_finished(state)
            mix = "accept_mix:" + job_id + ":103"
            self.assertEqual(job["status"], "await_mix")
            self.assertNotIn("video_id", job)
            send(6, mix, True)
            with self.assertRaises(TimeoutError):
                poll._dispatch[1].result(timeout=2)
            send(7, "/stop")
            send(8, "/restart")
            # New coordinator, with no Future and no shared state object.
            poll = recovered
            poll.main()
            state = common.load_state()
            self.assertEqual(state["current"]["status"], "dispatch_uncertain")
            self.assertTrue(state["control"]["stop_pending"])
            send(9, mix, True)
            send(10, "/restart")
            send(11, "/adopt_worker 103")
            self.assertFalse(state.get("worker"))
            send(12, "/adopt_worker 104")
            self.assertEqual(state["worker"]["run_id"], 104)
            artifact(104, {}, "upload_receipt.json", json.dumps({
                "video_id": "private-fixture-104", "title": "Optical device", "seconds": 66
            }))
            poll._worker_finished(state)
            send(13, mix, True)
            send(14, "/restart")
            poll._worker_finished(state)

            self.assertEqual([mode for mode, _ in runs.values()], ["draft", "voice", "render", "render"])
            final = common.load_state()
            self.assertIsNone(final["worker"])
            self.assertIsNone(final["current"])
            archived = final["legacy_jobs"]
            self.assertEqual([job["video_id"] for job in archived], ["private-fixture-104"])
            self.assertTrue(archived[0]["private_video_preserved"])
            self.assertEqual(archived[0]["worker_run"]["run_id"], 104)
            self.assertEqual(common.download_worker_artifact.call_count, 4)
            common.log.assert_not_called()
            yt.publish.assert_not_called()
            yt.find_upload_by_job.assert_not_called()
