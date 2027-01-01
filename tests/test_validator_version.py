"""Studio motion regression tests. No network, state or external providers."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import art_bridge as art
import poll


class ValidatorVersion(unittest.TestCase):
    def check_repair(self, remote, current=None, *, bound=True):
        job = dict(id='job', kind='short', draft={}, voice_artifact_run_id=1, status='await_art')
        job['art_request'] = dict(job_id='job', voice_run_id=1, draft_id=art.draft_id(job),
                                  key='a'*64, digest='b'*64, motion_review=True)
        bridge = Mock()
        rejected = ValueError('invalid fields')
        if bound:
            rejected.response_key = job['art_request']['key']
            rejected.response_revision = art.digest({'approved': True})
        bridge.pending_short.side_effect = rejected
        bridge.cancelled.return_value = False
        bridge._json.return_value = {'approved': True} if current is None else current
        pool = Mock()
        pool.submit.side_effect = lambda fn: fn()
        with patch.object(poll, '_poll_revision', 'c'*40), patch.object(poll, '_dispatch', None), \
             patch.object(poll, '_reload_poll', poll.Event()) as reload_event, \
             patch.object(art, 'Bridge', return_value=bridge), patch.object(art, 'enabled', return_value=True), \
             patch.object(poll.common, '_git', return_value=SimpleNamespace(stdout='d'*40, returncode=0)), \
             patch.object(poll.common, 'gh', return_value=SimpleNamespace(stdout=remote)), \
             patch.object(poll, 'save_state'), patch.object(poll.common, 'persist'), \
             self.assertRaises((ValueError, art.BridgeError)):
            poll._tick_art({'studio_event_branch':'events'}, {'current':job}, None, pool)
        return reload_event.is_set(), bridge.repair.call_count

    def test_new_source_restarts_without_repair(self):
        self.assertEqual(self.check_repair('e'*40), (True, 0))

    def test_same_source_rejects_bad_answer(self):
        self.assertEqual(self.check_repair('d'*40), (False, 1))

    def test_unknown_source_preserves_repair_budget(self):
        self.assertEqual(self.check_repair(''), (False, 0))

    def test_new_or_unbound_answer_is_not_rejected(self):
        self.assertEqual(self.check_repair('d'*40, {'approved': True, 'revision': 2}), (False, 0))
        self.assertEqual(self.check_repair('d'*40, bound=False), (False, 0))

    def test_asset_integrity_failure_requests_layer_repair(self):
        for reason in ('CATALOG_ASSET_MISSING', 'CATALOG_ASSET_SIZE_MISMATCH', 'CATALOG_ASSET_HASH_MISMATCH'):
            with self.subTest(reason=reason):
                job = dict(id='job', kind='short', draft={}, voice_artifact_run_id=1, status='await_art')
                job['art_request'] = dict(job_id='job', voice_run_id=1, draft_id=art.draft_id(job),
                                          key='a'*64, digest='b'*64, motion_version=5)
                bridge = Mock()
                rejected = art.BridgeError(reason)
                rejected.response_key = 'a'*64
                rejected.response_revision = art.digest({'approved': True})
                bridge.pending_short.side_effect = rejected
                bridge.cancelled.return_value = False
                bridge._json.return_value = {'approved': True}
                pool = Mock()
                pool.submit.side_effect = lambda fn: fn()
                with patch.object(poll, '_poll_revision', None), patch.object(poll,'_dispatch',None), \
                     patch.object(poll,'_reload_poll',poll.Event()), patch.object(art,'Bridge',return_value=bridge), \
                     patch.object(poll, 'save_state'), patch.object(poll.common, 'persist'), \
                     patch.object(art,'enabled',return_value=True), self.assertRaisesRegex(art.BridgeError,reason):
                    poll._tick_art({'studio_event_branch':'events'}, {'current':job}, None, pool)
                bridge.repair.assert_called_once_with('layers', 'a'*64, art.digest({'approved': True}), reason)
                self.assertEqual(job['status'], 'await_art')


class MotionStaging(unittest.TestCase):
    def direction(self, shot):
        bridge = object.__new__(art.Bridge)
        route = {'requested':'test'}
        plan = dict(binding={'smart':{'motion':route}}, beats=[])
        ref = dict(key=art.digest(plan['binding']), digest=art.digest(plan))
        edit = dict(shot=0, kind='hand_point')
        staging = [dict(edit, shot=shot, subject='lamp', action='Point at lamp')]
        answer = dict(approved=True, actor='Codex', route=route, model='test',
                      plan_digest=ref['digest'], edits=[edit], staging=staging)
        bridge._json = Mock(side_effect=[answer, plan])
        bridge.publish = Mock()
        with patch('motion_director.apply_direction') as apply:
            bridge._direction(ref)
            apply.assert_called_once_with([], staging, physical=True)

    def test_preserve_staging(self):
        self.direction(0)

    def test_no_retargeting(self):
        for shot in (1, False):
            with self.assertRaisesRegex(art.BridgeError, 'SHOT_MOTION_MISMATCH'):
                self.direction(shot)
