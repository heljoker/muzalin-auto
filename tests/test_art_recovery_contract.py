"""Synthetic bridge and coordinator contracts, without network or production state."""
from pathlib import Path
import base64
from tempfile import TemporaryDirectory
import subprocess
from unittest import TestCase
from unittest.mock import Mock, patch

import art_bridge as art
import poll
import worker
from remotion_preview import check_base_plan
from studio_packet import CatalogReadback


def metadata(data):
    return {'bytes': len(data), 'sha256': art.sha256(data).hexdigest()}


class CatalogContract(TestCase):
    def test_signal_retry_preserves_active_key_and_is_bounded_by_persisted_signal(self):
        bridge = object.__new__(art.Bridge)
        bridge.event_branch = 'fixture'
        signal = dict(version=1, stage='layers', key='a'*64, revision=None)
        def record(value):
            return dict(sha='b'*40, content=base64.b64encode(art.canonical(value)).decode())
        bridge._json = Mock(side_effect=[record(signal), record(dict(signal, delivery_attempt=2)),
                                        record(dict(signal, key='c'*64))])
        bridge._call = Mock(return_value=True)
        self.assertTrue(bridge.notify('layers', 'a'*64, retry_from={None}, replay=True))
        self.assertFalse(bridge.notify('layers', 'a'*64, retry_from={None}, replay=True))
        self.assertFalse(bridge.notify('layers', 'a'*64, retry_from={None}, replay=True))
        bridge._call.assert_called_once()
        payload = bridge._call.call_args.kwargs['payload']
        self.assertEqual(payload['sha'], 'b'*40)
        self.assertEqual(base64.b64decode(payload['content']), art.canonical(dict(signal, delivery_attempt=2)))

    def test_old_receipt_cannot_authorize_modified_directory(self):
        bridge = object.__new__(art.Bridge)
        bridge._json = Mock(side_effect=[[{'sha': 'a'*40}], [{'sha': 'b'*40}]])
        with self.assertRaisesRegex(art.BridgeError, 'CATALOG_REVISION_STALE'):
            bridge.assert_catalog_current({'key': 'd'*64}, {'commit': 'c'*40})

    def test_revoked_receipt_cannot_authorize_unchanged_catalog(self):
        bridge = object.__new__(art.Bridge)
        previous = {'approved': True, 'commit': 'a'*40}
        bridge.assert_catalog_current = Mock()
        bridge._json = Mock(return_value=dict(previous, approved=False))
        with self.assertRaisesRegex(art.BridgeError, 'CATALOG_REVISION_STALE'):
            bridge.assert_receipt_current({'key': 'd'*64}, previous)

    def test_stale_duplicate_catalog_cannot_consume_a_replacement(self):
        bridge = object.__new__(art.Bridge)
        bridge.event_branch = 'fixture'
        ref = dict(digest='b'*64, key='c'*64, motion_version=5)
        receipt = dict(request_digest=ref['digest'], approved=True, commit='c'*40, catalog_sha256='d'*64)
        bridge.bound_request = Mock(return_value={'binding': dict(voice_sha256='v', timing_sha256='t',
                                                                  orientation='portrait')})
        duplicate = art.DuplicateBaseError([2, 3])
        bridge._catalog_chain = Mock(side_effect=duplicate)
        bridge.assert_receipt_current = Mock(side_effect=art.BridgeError('CATALOG_REVISION_STALE'))
        with self.assertRaisesRegex(art.BridgeError, 'CATALOG_REVISION_STALE'):
            bridge._accept_receipt(ref, receipt)
        self.assertIsNone(duplicate.repair_ref)

    def test_27_ordinary_bases_and_narrow_mechanism_exception(self):
        beats = [{'kind': 'hold'}] * 27
        copies = ['a' * 64] * 27
        with self.assertRaises(art.DuplicateBaseError) as rejected:
            check_base_plan({'beats': beats}, copies)
        self.assertEqual(rejected.exception.shots, list(range(2, 28)))
        mechanism = dict(kind='mechanism', rig={'type': 'float_switch'}, background_group='one')
        check_base_plan({'beats': [mechanism, mechanism]}, copies[:2])
        with self.assertRaises(art.DuplicateBaseError):
            check_base_plan({'beats': [mechanism, dict(mechanism, background_group='two')]}, copies[:2])

    def test_pinned_chunks_missing_truncated_reordered_and_same_size_corruption(self):
        count = art.ASSET_PART_BYTES
        split = [b'A' * count, b'B' * count, b'C' * 41]
        original = b''.join(split)
        entry = dict(metadata(original), parts=[metadata(part) for part in split])
        revision = 'a' * 40
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / revision
            root.mkdir()
            manifest = art.canonical({'files': {'layer.png': entry}})
            (root / 'manifest.json').write_bytes(manifest)
            names = [root / art.asset_part_name('layer.png', i) for i in range(3)]
            for path, data in zip(names, split, strict=True):
                path.write_bytes(data)
            reader = CatalogReadback(tmp, revision)
            reader.verify(manifest)
            self.assertEqual(reader._verified_asset('', revision, 'layer.png', entry), original)
            for data, code in [(None, 'MISSING'), (split[0][1:], 'SIZE_MISMATCH'),
                               (split[1], 'HASH_MISMATCH'), (b'X' * count, 'HASH_MISMATCH')]:
                with self.subTest(code=code):
                    if data is None:
                        names[0].unlink()
                    else:
                        names[0].write_bytes(data)
                    with self.assertRaisesRegex(art.BridgeError, 'CATALOG_ASSET_' + code):
                        reader.verify(manifest)
                    names[0].write_bytes(split[0])

    def test_merged_26_replacements_keep_first_shot_and_voice(self):
        owner = dict(job_id='synthetic', draft_id='a' * 64, voice_run_id=22)
        parent = dict(owner, key='b' * 64, digest='c' * 64)
        receipt = {'commit': 'a' * 40}
        epoch = {'shots': list(range(2, 28)), 'receipt': receipt}
        old = [({'kind': 'hold', 'duration': 1}, {'sha256': 'x'}) for _ in range(27)]
        replacements = [(row[0], {'sha256': f'{i:064x}'}) for i, row in enumerate(old[1:])]
        bridge = object.__new__(art.Bridge)
        with patch.object(bridge, '_catalog', side_effect=[(dict(owner, parent_request=parent, epoch=epoch),
                                                           replacements), (owner, old.copy())]) as read:
            binding, rows, patched = bridge._catalog_chain({}, {}, 'voice', 'timing', 'portrait')
        self.assertEqual(binding['voice_run_id'], 22)
        self.assertTrue(patched)
        self.assertEqual(rows, old[:1] + replacements)
        self.assertEqual(read.call_args_list[1].args, (parent, receipt, 'voice', 'timing', 'portrait'))
        replacements[-1] = old[0]
        with patch.object(bridge, '_catalog', side_effect=[(dict(owner, parent_request=parent, epoch=epoch),
                                                           replacements), (owner, old.copy())]):
            with self.assertRaises(art.DuplicateBaseError) as duplicate:
                bridge._catalog_chain({}, {}, 'voice', 'timing', 'portrait')
        self.assertEqual(duplicate.exception.shots, [27])

    def test_actual_mp4_video_duration_not_audio(self):
        with TemporaryDirectory() as tmp:
            sha = 'a' * 40
            root = Path(tmp, sha)
            root.mkdir()
            clip = root / 'test.mp4'
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error',
                            '-f', 'lavfi', '-i', 'testsrc2=size=180x320:rate=30:duration=1',
                            '-f', 'lavfi', '-i', 'sine=frequency=250:duration=3',
                            '-c:v', 'libx264', '-c:a', 'aac', str(clip)], check=True)
            entry = metadata(clip.read_bytes())
            row = dict(shot=0, id='base', approved=True, rights='original', creator='test',
                       license='test', tags='wheel', orientation='portrait', style='brand_anime',
                       file=clip.name, sha256=entry['sha256'],
                       motion={'kind': 'hold', 'subject': 'wheel', 'caption_zone': 'bottom'})
            beat = {'subject': 'wheel', 'kind': 'hold', 'cue': 0, 'duration': 1}
            reader = CatalogReadback(tmp, sha)
            reader.verify_media([(beat, dict(row), '', sha, {clip.name: entry})], 'portrait', 5, False)
            with self.assertRaisesRegex(art.BridgeError, 'CATALOG_MEDIA_INVALID'):
                reader.verify_media([(dict(beat, duration=2), dict(row), '', sha, {clip.name: entry})],
                                    'portrait', 5, False)


class CoordinatorContract(TestCase):
    @staticmethod
    def waiting_job():
        job = dict(id='test', kind='short', draft={}, status='await_art', voice_artifact_run_id=9)
        ref = dict(job_id='test', draft_id=art.draft_id(job), voice_run_id=9, key='a'*64, digest='b'*64)
        job['art_request'] = ref
        job['art_wait'] = dict(key=ref['key'], started=poll.time.time())
        identity = job['id'], ref['draft_id'], 9, ref['key'], 0
        return job, identity

    def test_restore_failure_rechecks_same_receipt_and_voice_before_any_dispatch(self):
        job = dict(id='test', kind='short', draft={'scenes': []}, voice_artifact_run_id=9,
                   status='worker_render', art_receipt={'commit': 'a' * 40})
        job['art_request'] = dict(job_id='test', voice_run_id=9, draft_id=art.draft_id(job),
                                  key='b' * 64, digest='c' * 64)
        state = dict(current=job, worker=dict(run_id=11, mode='render', job_id='test'))
        failure = dict(ok=False, mode='render', job_id='test', failed_stage='restore_private_art')
        failure.update(worker._art_failure(art.BridgeError('CATALOG_ASSET_SIZE_MISMATCH'),
                                          job, 'restore_private_art'))
        with TemporaryDirectory() as tmp, patch.object(poll, 'save_state'), patch.object(poll, 'tg'), \
                patch.multiple(poll.common, worker_status=Mock(return_value=('completed', 'failure')),
                               download_worker_artifact=Mock(side_effect=lambda _: (failure, Path(tmp))),
                               merge_worker_usage=Mock(), persist=Mock(return_value=True)), \
                patch.object(poll.yt, 'find_upload_by_job', return_value=None) as find, \
                patch.object(poll, '_start_worker') as start:
            poll._worker_finished(state)
            self.assertIsNone(state['worker'])
            self.assertEqual(job['status'], 'await_art')
            self.assertEqual(job['voice_artifact_run_id'], 9)
            self.assertEqual(job['art_recheck']['receipt'], failure['art_receipt_digest'])
            find.assert_not_called()
            start.assert_not_called()

    def test_late_receipt_after_stop_cannot_apply(self):
        job, identity = self.waiting_job()
        task = (identity, Mock(), 0)
        task[1].done.return_value = True
        state = dict(control={'stop_pending': True}, current=job)
        pool = Mock()
        with patch.object(art, 'enabled', return_value=True):
            self.assertIsNone(poll._tick_art({}, state, task, pool))
        task[1].result.assert_not_called()
        pool.submit.assert_not_called()

    def test_rate_limit_pause_survives_restart_of_poll_loop(self):
        job, identity = self.waiting_job()
        job['art_transient_attempts'] = 3
        request = Mock()
        request.done.return_value = True
        request.result.side_effect = art.BridgeError('Art bridge HTTP 429')
        state = dict(current=job)
        pool = Mock()
        with patch.object(art, 'enabled', return_value=True), patch.object(poll, 'tg'), \
             patch.object(poll, 'save_state'), patch.object(poll.common, 'persist'):
            self.assertIsNone(poll._tick_art({}, state, (identity, request, 0), pool))
            self.assertIsNone(poll._tick_art({}, state, None, pool))
        self.assertTrue(job['art_retry_paused'])
        self.assertEqual(job['art_transient_attempts'], 4)
        pool.submit.assert_not_called()

    def test_failed_telegram_notice_does_not_prevent_reconciliation(self):
        job, identity = self.waiting_job()
        job['art_wait']['started'] -= 120 * 60
        ref = job['art_request']
        state = dict(current=job)
        bridge = Mock()
        bridge.pending_short.return_value = (ref, None)
        bridge.cancelled.return_value = False
        bridge.notify.return_value = True
        pool = Mock()
        pool.submit.side_effect = lambda run: run()
        with patch.object(art, 'enabled', return_value=True), patch.object(art, 'Bridge', return_value=bridge), \
             patch.object(poll, 'save_state'), patch.object(poll.common, 'persist'), \
             patch.object(poll.tg, 'send', side_effect=RuntimeError('429')):
            signal, result, _ = poll._tick_art({'studio_event_branch': 'fixture'}, state, None, pool)
        self.assertTrue(job['art_wait']['reconcile_due'])
        self.assertNotIn('escalated', job['art_wait'])
        self.assertEqual(signal, identity)
        self.assertEqual(result, (ref, None, True))
        bridge.notify.assert_called_once_with('layers', ref['key'], retry_from={None}, replay=True)
