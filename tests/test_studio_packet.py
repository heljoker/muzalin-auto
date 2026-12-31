import base64
import unittest
from unittest.mock import patch
from test_art_bridge import MemoryGitHub, CFG
from test_core import poll
import art_bridge as art
import private_worker
from studio_packet import receipt
from codex_smart import route


class StudioPacketTest(unittest.TestCase):
    def setUp(self):
        self.db = MemoryGitHub()
        self.bridge = art.Bridge(CFG,session=self.db,token='fixture')
        self.raw = self.db.files

    def test_claim_and_replay(self):
        key = 'b'*32
        job = dict(dispatch_request_id=key, id='sample')
        with patch.object(art,'Bridge',return_value=self.bridge):
            private_worker.snapshot(CFG,'voice',key,job)
            with self.assertRaises(art.BridgeError):
                private_worker.snapshot(CFG,'render',key)
            self.assertEqual(private_worker.snapshot(CFG,'voice',key),job)
            with self.assertRaises(art.BridgeError):
                private_worker.snapshot(CFG,'voice',key)

    def test_signal_coalescing(self):
        self.bridge.event_branch = 'fixture'
        key = 'b'*64
        signal = dict(version=1,stage='motion',key=key,revision=None)
        self.raw['/contents/signal.json','fixture'] = art.canonical(dict(
            content=base64.b64encode(art.canonical(signal)).decode(),sha='a'*40))
        self.bridge.notify('motion',key)
        self.assertEqual(self.db.puts,0)
        self.bridge.notify('layers',key)
        self.assertEqual(self.db.puts,1)

    def test_three_catalog_roundtrips_and_invalidations(self):
        for topic in ['phone','dishwasher','motor']:
            with self.subTest(topic=topic):
                routes={role:route(role,'short') for role in ['layers','quality']}
                binding=dict(job_id=topic,voice_run_id=7,draft_id='a'*64,smart=routes,
                    orientation='portrait',voice_sha256='1'*64,timing_sha256='2'*64,motion_version=5)
                req=dict(binding=binding,beats=[dict(subject=topic,kind='hold',caption_zones=['bottom'])])
                ref=dict(binding,key=art.digest(binding),digest=art.digest(req))
                path=lambda name:self.bridge._path(ref['key'],name)
                self.raw[path('request.json'),None]=art.canonical(req)
                self.raw[path('receipt.json'),None]=art.canonical({'layers':{},'quality':{}})
                with self.assertRaises(art.BridgeError) as err:
                    self.bridge.status(ref)
                self.assertEqual(poll._bridge_code(err.exception),'RECEIPT_SCHEMA_INVALID')
                clip=dict(approved=True,shot=0,id=topic,style='brand_anime',file='base.mp4',rights='original',
                    creator='test',license='test',orientation='portrait',tags=topic,sha256='c'*64,
                    motion=dict(kind='hold',subject=topic,caption_zone='bottom'))
                raw=art.canonical(dict(version=1,request_digest=ref['digest'],clips=[clip],
                    files={'base.mp4':dict(bytes=3,sha256='c'*64)}))
                commit='b'*40
                def review(role):
                    return dict(actor='Codex',model=routes[role]['requested'],route=routes[role],approved=True,
                        checks=dict(motion=True,captions=True,geometry=True,consistency=True),
                        request_digest=ref['digest'],catalog_sha256=art.sha256(raw).hexdigest(),review_id=role)
                a,b=review('layers'),review('quality')
                with self.assertRaises(ValueError):
                    receipt(req,raw,commit,a,dict(b,review_id='layers'))
                packet=receipt(req,raw,commit,a,b)
                self.raw[path('receipt.json'),None]=art.canonical(packet)
                self.raw[path('catalog/manifest.json'),commit]=raw
                self.assertEqual(self.bridge.status(ref)[1]['commit'],commit)
                self.raw[path('catalog/manifest.json'),commit]=raw+b' '
                with self.assertRaises(art.BridgeError) as err:
                    self.bridge.status(ref)
                self.assertEqual(poll._bridge_code(err.exception),'CATALOG_HASH_MISMATCH')
                self.bridge.cancel(art.cancellation(topic,binding['draft_id']))
                self.assertIsNone(self.bridge.status(ref)[1])

    def test_sample_signal_is_single_use_and_revision_bound(self):
        import studio_sample
        key='c'*64
        ref=dict(key=key,digest='d'*64,job_id='sample',draft_id='e'*64)
        path=self.bridge._path(key,'sample.json')
        self.raw[path,None]=art.canonical(dict(request_digest=ref['digest'],commit='a'*40))
        with patch.object(studio_sample.common,'gh') as dispatch:
            studio_sample.pending(self.bridge,ref)
            studio_sample.pending(self.bridge,ref)
            dispatch.assert_called_once()
            self.raw[path,None]=art.canonical(dict(request_digest=ref['digest'],commit='../escape'))
            with self.assertRaises(art.BridgeError):
                studio_sample.pending(self.bridge,ref)
            dispatch.assert_called_once()

    def test_sample_restores_only_selected_clips_and_emits_private_video(self):
        import studio_sample
        from tempfile import TemporaryDirectory
        from pathlib import Path
        binding=dict(job_id='sample',draft_id='a'*64)
        key=art.digest(binding)
        commit='c'*40
        path=lambda name:self.bridge._path(key,name)
        req=dict(binding=binding,beats=[dict(frames=60,fps=30,kind='hold')])
        self.raw[path('request.json'),None]=art.canonical(req)
        order=art.canonical(dict(commit=commit,request_digest=art.digest(req)))
        self.raw[path('sample.json'),None]=self.raw[path('samples/'+commit+'/started.json'),None]=order
        self.raw[path('sample/clips.json'),commit]=art.canonical(dict(
            version=1,clips=[dict(shot=0,file='base.mp4',motion=dict(kind='hold'))]))
        self.raw[path('sample/base.mp4'),commit]=b'fixture'
        def fake_preview(request,folder,target):
            self.assertEqual((folder/'base.mp4').read_bytes(),b'fixture')
            import subprocess
            subprocess.run(['ffmpeg','-v','error','-nostdin','-f','lavfi','-i',
                            'color=s=64x64:r=30:d=2',str(target)],check=True)
        with TemporaryDirectory() as d,patch.object(studio_sample,'preview',fake_preview),patch.object(self.bridge,'notify') as notify:
            with patch.object(studio_sample.cinetic_review, 'first_look', side_effect=OSError):
                studio_sample.render_sample(self.bridge,key,commit,Path(d))
            notify.assert_called_once_with('layers',key,commit)
            self.assertEqual(self.raw[path('samples/'+commit+'/control.mp4'),None],(Path(d)/'control.mp4').read_bytes())

    def test_limit_two_repair_events_even_after_restart(self):
        key='c'*64
        self.bridge.event_branch='fixture'
        with patch.object(self.bridge,'notify') as notify:
            for revision in ['a','a','b','b']:
                self.bridge.repair('motion',key,revision*64,'MOTION_HASH_MISMATCH')
            self.assertEqual(notify.call_count,2)
            with self.assertRaisesRegex(art.BridgeError,'REPAIR_LIMIT'):
                self.bridge.repair('motion',key,'c'*64,'MOTION_HASH_MISMATCH')
            self.assertEqual(notify.call_count,2)
