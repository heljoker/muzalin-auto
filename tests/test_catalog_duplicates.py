"""Regression: aliases with different IDs/files but identical base bytes."""
from concurrent.futures import Future
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import art_bridge as art
from test_core import poll, common
from test_art_bridge import MemoryGitHub, CFG


class CatalogDuplicates(unittest.TestCase):
    def setUp(self):
        self.api = MemoryGitHub()
        self.bridge = art.Bridge(CFG, session=self.api, token='fixture')
        self.job = dict(id='sample', kind='short', draft={'scenes':[]},
                        voice_artifact_run_id=11, status='await_art')
        self.binding = dict(job_id='sample', draft_id=art.draft_id(self.job), voice_run_id=11,
                            orientation='portrait', voice_sha256='1'*64, timing_sha256='2'*64,
                            motion_version=5)
        self.beats = [dict(kind='hand_point', subject='wheel', caption_zones=['bottom'],
                           frames=60, fps=30, cue=.2) for _ in range(27)]
        self.ref = self.bridge.publish(self.binding, lambda: self.beats)
        self.job['art_request'] = self.ref

    def packet(self, ref, contents):
        request = self.bridge.bound_request(ref)
        commit = ref['key'][:40]
        prefix = self.bridge._path(ref['key'], 'catalog/')
        files, clips = {}, []
        for i, (beat, data) in enumerate(zip(request['beats'], contents, strict=True)):
            name = f'{i}.mp4'
            hashed = art.sha256(data).hexdigest()
            files[name] = dict(bytes=len(data), sha256=hashed)
            self.api.files[prefix+name, commit] = data
            motion = dict(subject=beat['subject'], kind=beat['kind'], caption_zone='bottom')
            if beat['kind'] not in ('hold','mechanism'):
                layer = f'layer-{i}.png'
                sprite = b'fixture layer'
                h = art.sha256(sprite).hexdigest()
                files[layer] = dict(bytes=len(sprite), sha256=h)
                self.api.files[prefix+layer,commit] = sprite
                motion.update(file=layer,sha256=h)
            clips.append(dict(id=str(i), shot=i, orientation='portrait', approved=True,
                              creator='test', license='original', rights='original', style='brand_anime',
                              file=name, sha256=hashed, tags=beat['subject'],
                              motion=motion))
        manifest = dict(version=1, files=files, clips=clips, request_digest=ref['digest'])
        raw = art.canonical(manifest)
        self.api.files[prefix+'manifest.json', commit] = raw
        receipt = dict(request_digest=ref['digest'], approved=True, commit=commit, catalog_sha256=art.sha256(raw).hexdigest())
        self.api.files[self.bridge._path(ref['key'],'receipt.json'), None] = art.canonical(receipt)
        return request, manifest, receipt

    def test_bad_catalog_rejected_by_producer_coordinator_and_worker(self):
        request, manifest, receipt = self.packet(self.ref, [b'same plate']*27)
        for validate in (
            lambda: art.validate_manifest(manifest, request, self.ref['digest']),
            lambda: self.bridge.status(self.ref),
        ):
            with self.assertRaisesRegex(art.BridgeError, 'CATALOG_DUPLICATE_BASE') as error:
                validate()
            self.assertEqual(error.exception.shots, list(range(2,28)))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            with self.assertRaisesRegex(art.BridgeError, 'CATALOG_DUPLICATE_BASE'):
                self.bridge.materialize(self.ref, receipt, out, '1'*64, '2'*64, 'portrait')
            self.assertFalse(list(out.iterdir()))

    def test_selective_repair_retains_nonduplicate_and_rejects_parent_collision(self):
        _, _, receipt = self.packet(self.ref, [b'same plate']*27)
        epoch = dict(receipt=receipt, shots=list(range(2,28)))
        ref, pending = self.bridge.status(self.ref, epoch)
        self.assertIsNone(pending)
        self.assertEqual(len(self.bridge.bound_request(ref)['beats']), 26)
        contents = [b'same plate']+[str(i).encode() for i in range(3,28)]
        self.packet(ref, contents)
        with self.assertRaisesRegex(art.BridgeError, 'CATALOG_DUPLICATE_BASE') as error:
            self.bridge.status(ref)
        self.assertEqual(error.exception.shots, [2])
        contents[0] = b'new plate'
        _, _, repaired = self.packet(ref, contents)
        self.assertEqual(self.bridge.status(ref)[1]['commit'], repaired['commit'])
        with tempfile.TemporaryDirectory() as td:
            beats, ids = self.bridge.materialize(ref, repaired, Path(td), '1'*64, '2'*64, 'portrait')
            self.assertEqual(beats, self.beats)
            self.assertEqual(len(set(ids)),27)

    def test_poll_requests_only_duplicate_plans_and_never_queues_render(self):
        self.packet(self.ref, [b'same plate']*27)
        state = dict(current=self.job, queue=[{'id':'next'}])
        pool = Mock()
        def execute(fn):
            f = Future()
            try:
                f.set_result(fn())
            except Exception as e:
                f.set_exception(e)
            return f
        pool.submit.side_effect = execute
        with patch.object(art, 'Bridge', return_value=self.bridge), patch.object(poll,'_poll_revision',None), \
             patch.object(poll,'_dispatch',None), patch.object(poll,'_reload_poll',poll.Event()), \
             patch.object(poll,'save_state'), patch.object(common,'persist',return_value=True), \
             patch.object(poll.tg,'send'), patch.object(poll,'_start_worker') as start:
            task=poll._tick_art(CFG,state,None,pool)
            poll._tick_art(CFG,state,task,pool)
            start.assert_not_called()
        self.assertEqual(self.job['status'],'await_art')
        self.assertEqual(self.job['art_epoch']['shots'],list(range(2,28)))
        self.assertNotIn('art_receipt',self.job)
        self.assertEqual(self.job['voice_artifact_run_id'],11)
        self.assertEqual(state['queue'],[{'id':'next'}])

    def test_only_approved_mechanism_plates_can_repeat(self):
        _, manifest, _ = self.packet(self.ref, [b'same plate']*27)
        req = dict(binding=self.binding,beats=[
            dict(kind='mechanism', subject='wheel', caption_zones=['bottom'],
                 rig={'type':'float_switch'}) for _ in range(27)])
        for clip in manifest['clips']:
            clip['motion']['kind'] = 'mechanism'
            manifest['files'].pop(clip['motion'].pop('file'))
            clip['motion'].pop('sha256')
        manifest['request_digest'] = art.digest(req)
        art.validate_manifest(manifest,req,manifest['request_digest'])
        req['beats'][0].pop('rig')
        manifest['request_digest'] = art.digest(req)
        with self.assertRaisesRegex(art.BridgeError, 'CATALOG_DUPLICATE_BASE'):
            art.validate_manifest(manifest,req,manifest['request_digest'])
