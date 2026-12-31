import base64
from concurrent.futures import Future
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_core import poll, common
import art_bridge


class Reply:
    def __init__(self, status, data):
        self.status_code, self.data = status, data
    def __enter__(self):
        return self
    def __exit__(self,*args):
        pass
    def iter_content(self, count):
        yield self.data


class MemoryGitHub:
    def __init__(self):
        self.files = {}
        self.private = True
        self.puts = 0

    def request(self, method, url, *, params, json, allow_redirects, **kwargs):
        assert not allow_redirects
        repo = 'https://api.github.com/repos/fixture/art'
        assert url.startswith(repo)
        path = url[len(repo):]
        if not path:
            return Reply(200,art_bridge.canonical({'private':self.private,
                                                   'visibility':'private' if self.private else 'public'}))
        if method == 'PUT':
            self.puts += 1
            if (path,None) in self.files:
                return Reply(422,b'{}')
            self.files[path,None] = base64.b64decode(json['content'])
            return Reply(201,b'{}')
        data = self.files.get((path,(params or {}).get('ref')))
        return Reply(404,b'{}') if data is None else Reply(200,data)


CFG = {'art_bridge_repo':'fixture/art','video_sources':{'brand_anime_only':True,
                                                      'semantic_motion':True,'anime_renderer':'remotion'}}


class BridgeTests(unittest.TestCase):
    def test_provider_failure_still_submits_private_plan_once_from_voice_worker(self):
        import json
        import os
        from test_core import pipeline, worker
        import semantic_motion
        session = MemoryGitHub()
        bridge = art_bridge.Bridge(CFG,session=session,token='fixture')
        scene = {'narration':'The rear wheel rotates.','visual_query':''}
        job = dict(id='job',kind='short',draft={'scenes':[scene]},topic={'title':'Wheel'})
        words = [['The',0,.2],['rear',.3,.5],['wheel',.6,.8],['rotates.',.85,1.1]]
        def prepared(job,cfg,out):
            (out/'narration.mp3').write_bytes(b'fixture audio')
            (out/'audio_manifest.json').write_text(json.dumps(dict(durs=[2],words=words)))
            return {'audio_seconds':2}
        def bad_reply(prompt,cfg,**kw):
            self.assertFalse(kw['check']({'shots':[]}))
            raise RuntimeError('provider rejected output')
        with tempfile.TemporaryDirectory() as td, \
             patch('private_worker.snapshot', return_value=job), patch.dict(os.environ,WORKER_MODE='voice',WORKER_REQUEST_ID='a'*32,GITHUB_RUN_ID='42'), \
             patch.object(common,'ROOT',Path(td)),patch.object(common,'load_config',return_value=CFG), \
             patch.object(common,'apply_usage_baseline'),patch.object(common,'increment_usage'), \
             patch.object(worker,'_copy_usage'),patch.object(pipeline,'prepare_voice',side_effect=prepared), \
             patch.object(art_bridge,'Bridge',return_value=bridge), \
             patch.object(semantic_motion.llm,'ask_json',side_effect=bad_reply) as ask:
            worker.main()
            worker.main()  # same committed request and voice content
            result = json.loads((Path(td)/'worker-output'/'result.json').read_text())
        self.assertTrue(result['ok'])
        self.assertNotIn('rear wheel',json.dumps(result))
        plan = bridge.bound_request(result['art_request'])['beats']
        self.assertEqual((plan[0]['subject'],plan[0]['kind'],plan[0]['frames']),('rear wheel','spin',60))
        ask.assert_called_once()
        self.assertEqual(session.puts,1)

    def test_literal_plan_does_not_animate_negated_or_ambiguous_motion(self):
        from semantic_motion import _literal_plan
        rows = _literal_plan(['The wheel never rotates.', 'The wheel turns off the motor.',
                              'The rear wheel drives the motor.'])['shots']
        self.assertEqual([r['kind'] for r in rows],['hold','hold','transfer'])
        self.assertEqual(rows[-1]['subject'],'rear wheel')

    def test_private_immutable_request_repeat_and_reissue(self):
        session = MemoryGitHub()
        session.private = False
        with self.assertRaisesRegex(art_bridge.BridgeError,'приватным'):
            art_bridge.Bridge(CFG,session=session,token='fixture')
        session.private = True
        bridge = art_bridge.Bridge(CFG,session=session,token='fixture')
        binding = dict(job_id='job',draft_id='a'*64,voice_run_id=21,epoch=0)
        prepare = Mock(return_value=[{'subject':'rear wheel'}])
        ref = bridge.publish(binding,prepare)
        self.assertEqual(bridge.publish(binding,prepare),ref)
        prepare.assert_called_once()
        self.assertEqual(session.puts,1)
        session.files[bridge._path(ref['key'],'receipt.json'),None] = art_bridge.canonical({
            'approved':True,'commit':'b'*40,'catalog_sha256':'c'*64,'request_digest':ref['digest']})
        self.assertEqual(bridge.status(ref)[1]['commit'],'b'*40)
        renewed, receipt = bridge.status(ref,'new-epoch')
        self.assertNotEqual(renewed['key'],ref['key'])
        self.assertIsNone(receipt)
        self.assertEqual(bridge.bound_request(renewed)['beats'],prepare.return_value)
        self.assertEqual(bridge.status(ref,'new-epoch'),(renewed,None))
        self.assertEqual(session.puts,2)
        session.files[bridge._path(renewed['key'],'receipt.json'),None] = session.files[
            bridge._path(ref['key'],'receipt.json'),None]
        with self.assertRaisesRegex(art_bridge.BridgeError,'текущего'):
            bridge.status(renewed)

    def test_voice_hash_and_unapproved_catalog_are_rejected(self):
        session = MemoryGitHub()
        bridge = art_bridge.Bridge(CFG,session=session,token='fixture')
        binding = dict(job_id='job',draft_id='a'*64,voice_run_id=21,orientation='portrait',
                       voice_sha256='b'*64,timing_sha256='c'*64)
        ref = bridge.publish(binding,lambda:[dict(kind='hold',subject='rotor',caption_zones=['bottom'])])
        commit = 'd'*40
        raw = art_bridge.canonical(dict(version=1,request_digest=ref['digest'],files={},clips=[
            dict(shot=0,orientation='portrait',approved=True,file='../bad.mp4')]))
        from hashlib import sha256
        receipt = dict(commit=commit,catalog_sha256=sha256(raw).hexdigest(),request_digest=ref['digest'])
        session.files[bridge._path(ref['key'],'catalog/manifest.json'),commit] = raw
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(art_bridge.BridgeError,'не совпадают'):
                bridge.materialize(ref,receipt,root,'e'*64,'c'*64,'portrait')
            with self.assertRaisesRegex(art_bridge.BridgeError,'не покрывает'):
                bridge.materialize(ref,receipt,root,'b'*64,'c'*64,'portrait')
            self.assertFalse(list(root.iterdir()))

    def test_stop_resets_queue_and_durably_retries_cancellation(self):
        job = dict(id='job',kind='short',draft={'scenes':[]},topic={'title':'Fixture'},status='await_art')
        ref = dict(job_id='job',draft_id=art_bridge.draft_id(job),voice_run_id=21,key='a'*64,digest='b'*64)
        job.update(art_request=ref,voice_artifact_run_id=21)
        state = {'current':job,'queue':[{'id':'next'}]}
        late, failed, delivered = Future(), Future(), Future()
        pool = Mock()
        pool.submit.side_effect = [late,failed,delivered]
        with patch.object(common,'persist',return_value=True), patch.object(poll,'save_state'), \
             patch.object(poll.tg,'send'), patch.object(poll,'_start_worker') as dispatch:
            task = poll._tick_art(CFG,state,None,pool)
            poll._stop(state)
            self.assertFalse(state['current'])
            self.assertEqual(state['queue'],[])
            marker, = state['art_cancellations'].values()
            self.assertEqual(marker,art_bridge.cancellation('job',ref['draft_id']))
            late.set_result((ref,{'commit':'e'*40}))
            self.assertIsNone(poll._tick_art(CFG,state,task,pool))
            poll._restart(state,CFG)
            self.assertFalse(state['current'])
            task = poll._tick_art_cancellations(CFG,state,None,pool)
            failed.set_exception(art_bridge.BridgeError('fixture outage'))
            task = poll._tick_art_cancellations(CFG,state,task,pool)
            self.assertTrue(state['art_cancellations'])
            task = poll._tick_art_cancellations(CFG,state,(task[0],None,0),pool)
            delivered.set_result(None)
            poll._tick_art_cancellations(CFG,state,task,pool)
            self.assertEqual(state['art_cancellations'],{})
            dispatch.assert_not_called()

    def test_cancellation_blocks_late_publish_and_receipt(self):
        session = MemoryGitHub()
        bridge = art_bridge.Bridge(CFG,session=session,token='fixture')
        binding = dict(job_id='job',draft_id='a'*64,voice_run_id=21)
        ref = bridge.publish(binding,lambda:[{'subject':'rear wheel'}])
        marker = art_bridge.cancellation('job',binding['draft_id'])
        bridge.cancel(marker)
        bridge.cancel(marker)
        self.assertEqual(session.puts,2)
        session.files[bridge._path(ref['key'],'receipt.json'),None] = art_bridge.canonical({
            'approved':True,'commit':'b'*40,'catalog_sha256':'c'*64,'request_digest':ref['digest']})
        self.assertEqual(bridge.status(ref),(ref,None))
        prepare = Mock()
        with self.assertRaisesRegex(art_bridge.BridgeError,'отменён'):
            bridge.publish(dict(binding,voice_run_id=22),prepare)
        prepare.assert_not_called()
