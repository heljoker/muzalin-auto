import unittest
import test_poll_controls


class LegacyGuards(unittest.TestCase):
    setUp = test_poll_controls.Controls.setUp
    event = test_poll_controls.Controls.event

    def test_unknown_format_and_legacy_short_require_review(self):
        self.job.update(status='await_ready', video_id='v', topic={'title':'fixture'})
        self.event('publish:j',button=True)
        self.p.yt.publish.assert_not_called()
        self.job.update(kind='short',voice_only_for='v')
        self.event('publish:j:v',button=True,cid='b')
        self.p.yt.publish.assert_not_called()
        self.event('claims_ok:j:v',button=True,cid='c')
        self.p.yt.publish.assert_not_called()
        self.assertEqual(self.job['claims_for'],'v')

    def test_stop_then_adopt_only_matching_run(self):
        self.job.update(status='dispatch_uncertain', worker_mode='render', dispatch_request_id='known')
        self.state['control']={'dispatch_uncertain':True}
        self.p.common.worker_status.return_value=('in_progress',None)
        self.p.common.matches_worker_run.return_value=False
        self.event('/stop')
        self.event('/adopt_worker 42')
        self.assertFalse(self.state.get('worker'))
        self.p.common.cancel_worker.assert_not_called()
        self.p.common.matches_worker_run.return_value=True
        self.event('/adopt_worker 43')
        self.p.common.cancel_worker.assert_called_once_with(43)
        self.event('/restart')
        self.assertTrue(self.state['control']['stop_pending'])
        self.p._start_worker.assert_not_called()

    def test_real_run_metadata_matching(self):
        import os
        import json
        import sys
        from pathlib import Path
        from unittest.mock import patch
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
        import common
        good = dict(event='workflow_dispatch', head_branch='review', display_title='worker-known',
                    path='.github/workflows/worker.yml')
        with patch.dict(os.environ, {'GITHUB_REF_NAME':'review'}), patch.object(common,'gh') as gh:
            gh.return_value.stdout = json.dumps(good)
            self.assertTrue(common.matches_worker_run(43,'known'))
            for field in good:
                gh.return_value.stdout = json.dumps(dict(good, **{field:'other'}))
                self.assertFalse(common.matches_worker_run(43,'known'))
