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

    def test_voice_wait_stop_and_restart_ignore_late_receipt(self):
        job = dict(id='job',kind='short',draft={'scenes':[]},topic={'title':'Fixture'},status='worker_voice')
        ref = dict(job_id='job',draft_id=art_bridge.draft_id(job),voice_run_id=21,key='a'*64,digest='b'*64)
        state = {'current':job,'worker':{'job_id':'job','run_id':21,'mode':'voice'},'queue':[{'id':'next'}]}
        voice = dict(ok=True,job_id='job',mode='voice',art_request=ref,audio={'audio_seconds':2})
        pool = Mock()
        old = Future()
        refreshed = Future()
        refreshed.set_result((dict(ref,key='c'*64,digest='d'*64),None))
        ready = Future()
        pool.submit.side_effect = [old, refreshed, ready]
        with tempfile.TemporaryDirectory() as tmp, patch.object(common,'worker_status',return_value=('completed','success')), \
             patch.object(common,'download_worker_artifact',return_value=(voice,Path(tmp))), \
             patch.object(common,'merge_worker_usage'), patch.object(common,'increment_usage'), \
             patch.object(common,'persist',return_value=True), patch.object(poll,'save_state'), \
             patch.object(poll,'load_config',return_value=CFG), patch.object(poll.tg,'send'), \
             patch.object(poll,'_start_worker') as dispatch:
            (Path(tmp)/'audio_manifest.json').write_text('{}')
            poll._worker_finished(state)
            self.assertEqual(job['status'],'await_art')
            dispatch.assert_not_called()
            task = poll._tick_art(CFG,state,None,pool)
            poll._stop(state)
            self.assertEqual((job['status'],state['queue'][0]['id']),('art_stopped','next'))
            poll._restart(state,CFG)
            old.set_result((ref,{'commit':'e'*40}))
            task = poll._tick_art(CFG,state,task,pool)
            self.assertEqual(job['status'],'await_art')
            task = poll._tick_art(CFG,state,task,pool)
            self.assertEqual(job['art_request']['key'],'c'*64)
            self.assertNotIn('art_receipt',job)
            receipt = {'commit':'f'*40}
            ready.set_result((job['art_request'],receipt))
            task = poll._tick_art(CFG,state,(task[0],None,0),pool)
            poll._tick_art(CFG,state,task,pool)
            self.assertEqual((job['status'],job['art_receipt']),('queued_render',receipt))
            dispatch.assert_not_called()
