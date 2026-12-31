import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import worker
import test_poll_controls


class VoiceBinding(unittest.TestCase):
    setUp = test_poll_controls.Controls.setUp
    event = test_poll_controls.Controls.event

    def test_expired_before_render(self):
        self.job.update(status='failed', worker_mode='render', failed_stage='restore_voice_artifact',
                        voice_artifact_run_id=10, draft={'title':'approved'})
        self.event('/restart')
        self.p._start_worker.assert_called_once_with(self.state, self.job, 'voice')
        self.assertNotIn('voice_artifact_run_id', self.job)

    def test_restore_private_art_failure_rechecks_receipt_without_dispatch(self):
        import art_bridge
        self.job.update(status='failed', worker_mode='render', failed_stage='restore_private_art',
                        voice_artifact_run_id=10, draft={'title':'approved'}, kind='short',
                        art_receipt={'commit':'c'*40})
        ref = dict(job_id=self.job['id'], draft_id=art_bridge.draft_id(self.job), voice_run_id=10,
                   key='a'*64, digest='b'*64, motion_version=5)
        self.job['art_request'] = ref
        self.event('/restart')
        self.p._start_worker.assert_not_called()
        self.assertEqual(self.job['status'], 'await_art')
        self.assertEqual(self.job['art_request'], ref)
        self.assertEqual(self.job['voice_artifact_run_id'], 10)
        self.assertEqual(self.job['draft'], {'title':'approved'})
        self.assertNotIn('art_receipt', self.job)

    def test_search_video_assets_rechecks_bound_art_before_dispatch(self):
        import art_bridge
        self.job.update(status='failed', worker_mode='render', failed_stage='search_video_assets',
                        voice_artifact_run_id=10, draft={'title':'approved'}, kind='short',
                        art_receipt={'commit':'c'*40})
        self.job['art_request'] = dict(job_id=self.job['id'], draft_id=art_bridge.draft_id(self.job),
                                      voice_run_id=10, key='a'*64, digest='b'*64, motion_version=5)
        self.event('/restart')
        self.p._start_worker.assert_not_called()
        self.assertEqual(self.job['status'], 'await_art')
        self.assertEqual(self.job['voice_artifact_run_id'], 10)
        self.assertNotIn('art_receipt', self.job)

    def test_wrong_job_revision_or_missing_track(self):
        job = dict(id='one', draft={'title':'fixture'}, script_revision=1)
        receipt = dict(ok=True, mode='voice', job_id='one', draft_id=worker._draft_id(job))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out/'result.json').write_text(json.dumps(receipt))
            (out/'audio_manifest.json').write_text('{}')
            with self.assertRaises(RuntimeError):
                worker._verify_voice(out, job)
            (out/'narration.mp3').write_bytes(b'fixture')
            worker._verify_voice(out, job)
            for change in [dict(id='other'), dict(script_revision=2), dict(draft={'title':'changed'})]:
                with self.assertRaises(RuntimeError):
                    worker._verify_voice(out, dict(job, **change))

    def test_ambiguous_upload_never_restarts_render(self):
        for stage in ['youtube_upload', 'unknown', None]:
            self.job.update(status='failed', worker_mode='render', failed_stage=stage)
            self.p.yt.find_upload_by_job.return_value = None
            self.event('/restart')
            self.p._start_worker.assert_not_called()
            self.assertEqual(self.job['status'], 'failed')
        self.p.yt.studio_url.return_value = 'fixture'
        self.p.yt.find_upload_by_job.return_value = {'video_id':'fixture'}
        self.event('/restart')
        self.p._start_worker.assert_not_called()
        self.assertEqual(self.job['status'], 'await_ready')
