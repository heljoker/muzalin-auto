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
                req=dict(binding=binding,beats=[dict(subject=topic,kind='point',caption_zones=['bottom'])])
                ref=dict(binding,key=art.digest(binding),digest=art.digest(req))
                path=lambda name:self.bridge._path(ref['key'],name)
                self.raw[path('request.json'),None]=art.canonical(req)
                self.raw[path('receipt.json'),None]=art.canonical({'layers':{},'quality':{}})
                with self.assertRaises(art.BridgeError) as err:
                    self.bridge.status(ref)
                self.assertEqual(poll._bridge_code(err.exception),'RECEIPT_SCHEMA_INVALID')
                clip=dict(approved=True,shot=0,id=topic,style='brand_anime',file='base.mp4',rights='original',
                    creator='test',license='test',orientation='portrait',tags=topic,sha256=art.sha256(b'abc').hexdigest(),
                    motion=dict(kind='point',subject=topic,caption_zone='bottom',file='layer.png',sha256=art.sha256(b'layer').hexdigest()))
                raw=art.canonical(dict(version=1,request_digest=ref['digest'],clips=[clip],
                    files={'base.mp4':dict(bytes=3,sha256=art.sha256(b'abc').hexdigest()),
                           'layer.png':dict(bytes=5,sha256=art.sha256(b'layer').hexdigest())}))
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
                with self.assertRaisesRegex(art.BridgeError, 'CATALOG_ASSET_MISSING'):
                    self.bridge.status(ref)
                self.raw[path('catalog/manifest.json'),commit]=raw
                self.raw[path('catalog/base.mp4'), commit] = b'abc'
                asset = (path('catalog/layer.png'), commit)
                for data, reason in ((None, 'CATALOG_ASSET_MISSING'), (b'lay', 'CATALOG_ASSET_SIZE_MISMATCH'),
                                     (b'layer!', 'CATALOG_ASSET_SIZE_MISMATCH'), (b'other', 'CATALOG_ASSET_HASH_MISMATCH')):
                    if data is None:
                        self.raw.pop(asset, None)
                    else:
                        self.raw[asset] = data
                    with self.assertRaises(art.BridgeError) as err:
                        self.bridge.status(ref)
                    self.assertEqual(poll._bridge_code(err.exception), reason)
                self.raw[asset] = b'layer'
                self.assertEqual(self.bridge.status(ref)[1]['commit'],commit)
                self.raw[path('catalog/manifest.json'),commit]=raw+b' '
                with self.assertRaises(art.BridgeError) as err:
                    self.bridge.status(ref)
                self.assertEqual(poll._bridge_code(err.exception),'CATALOG_HASH_MISMATCH')
                self.bridge.cancel(art.cancellation(topic,binding['draft_id']))
                self.assertIsNone(self.bridge.status(ref)[1])

    def test_large_png_is_losslessly_chunked_and_verified_before_receipt(self):
        import io
        import random
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PIL import Image
        from catalog_transport import pack_catalog

        routes={role:route(role,'short') for role in ['layers','quality']}
        binding=dict(job_id='png',voice_run_id=7,draft_id='a'*64,smart=routes,
            orientation='portrait',voice_sha256='1'*64,timing_sha256='2'*64,motion_version=5)
        req=dict(binding=binding,beats=[dict(subject='lamp',kind='point',caption_zones=['bottom'])])
        ref=dict(binding,key=art.digest(binding),digest=art.digest(req))
        path=lambda name:self.bridge._path(ref['key'],name)
        self.raw[path('request.json'),None]=art.canonical(req)
        stream=io.BytesIO()
        Image.frombytes('RGBA',(640,640),random.Random(42).randbytes(640*640*4)).save(stream,format='PNG')
        original=stream.getvalue()
        self.assertGreater(len(original), 1024*1024)
        base=b'test MP4 bytes'
        def metadata(data):
            return dict(bytes=len(data),sha256=art.sha256(data).hexdigest())
        clip=dict(approved=True,shot=0,id='lamp',style='brand_anime',file='base.mp4',rights='original',
                  creator='test',license='test',orientation='portrait',tags='lamp',sha256=metadata(base)['sha256'],
                  motion=dict(kind='point',subject='lamp',caption_zone='bottom',file='lamp.png',
                              sha256=metadata(original)['sha256']))
        manifest=dict(version=1,request_digest=ref['digest'],clips=[clip],
                      files={'base.mp4':metadata(base),'lamp.png':metadata(original)})
        commit='c'*40
        with TemporaryDirectory() as d:
            root=Path(d)
            source=root/'source'
            source.mkdir()
            (source/'base.mp4').write_bytes(base)
            (source/'lamp.png').write_bytes(original)
            (source/'manifest.json').write_bytes(art.canonical(manifest))
            dest=root/'upload'
            packed=pack_catalog(source/'manifest.json',dest)
            parts=packed['files']['lamp.png']['parts']
            self.assertGreater(len(parts), 2)
            self.assertTrue(all(x['bytes'] <= art.ASSET_PART_BYTES for x in parts))
            self.assertFalse((dest/'lamp.png').exists())
            for file in dest.iterdir():
                self.raw[path('catalog/'+file.name),commit]=file.read_bytes()
            raw=(dest/'manifest.json').read_bytes()
            def review(role):
                return dict(actor='Codex',model=routes[role]['requested'],route=routes[role],approved=True,
                            checks=dict(motion=True,captions=True,geometry=True,consistency=True),
                            request_digest=ref['digest'],catalog_sha256=art.sha256(raw).hexdigest(),review_id=role)
            packet=receipt(req,raw,commit,review('layers'),review('quality'))
            self.raw[path('receipt.json'),None]=art.canonical(packet)
            key=(path('catalog/'+art.asset_part_name('lamp.png',1)),commit)
            saved=self.raw[key]
            self.raw[key]=saved[:-1]
            with self.assertRaisesRegex(art.BridgeError,'CATALOG_ASSET_SIZE_MISMATCH'):
                self.bridge.status(ref)
            self.raw[key]=saved
            self.assertEqual(self.bridge.status(ref)[1]['commit'],commit)
            out=root/'materialized'
            out.mkdir()
            self.bridge.materialize(ref,packet,out,'1'*64,'2'*64,'portrait')
            self.assertEqual((out/(metadata(original)['sha256']+'.png')).read_bytes(),original)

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

    def test_sample_schema_rejects_nested_mp4_and_wrong_subject(self):
        from remotion_preview import validate_sample_catalog
        req = dict(binding=dict(orientation='portrait'),
                   beats=[dict(frames=60,fps=30,kind='hold',subject='demand',caption_zones=['bottom'])])
        row = dict(shot=0,id='sample',approved=True,rights='original',creator='fixture',
                   license='fixture',tags='demand',style='brand_anime',orientation='portrait',
                   motion=dict(kind='hold',subject='memory',caption_zone='bottom',
                               file='base.mp4',sha256='a'*64))
        catalog = dict(version=1,clips=[row])
        with self.assertRaisesRegex(ValueError,'SAMPLE_CLIP_SCHEMA_INVALID'):
            validate_sample_catalog(req,catalog)
        for field in ('file','sha256'):
            row[field] = row['motion'].pop(field)
        with self.assertRaisesRegex(ValueError,'SAMPLE_MOTION_INVALID'):
            validate_sample_catalog(req,catalog)
        row['motion']['subject'] = 'demand'
        self.assertEqual(validate_sample_catalog(req,catalog),[0])

    def test_sample_restores_only_selected_clips_and_emits_private_video(self):
        import studio_sample
        from tempfile import TemporaryDirectory
        from pathlib import Path
        binding=dict(job_id='sample',draft_id='a'*64,orientation='portrait')
        key=art.digest(binding)
        commit='c'*40
        path=lambda name:self.bridge._path(key,name)
        req=dict(binding=binding,beats=[dict(frames=60,fps=30,kind='hold',subject='phone',caption_zones=['bottom'])])
        self.raw[path('request.json'),None]=art.canonical(req)
        order=art.canonical(dict(commit=commit,request_digest=art.digest(req)))
        self.raw[path('sample.json'),None]=self.raw[path('samples/'+commit+'/started.json'),None]=order
        self.raw[path('sample/clips.json'),commit]=art.canonical(dict(
            version=1,clips=[dict(shot=0,id='sample',file='base.mp4',sha256=art.sha256(b'fixture').hexdigest(),
                approved=True,rights='original',creator='fixture',license='fixture',tags='phone',
                style='brand_anime',orientation='portrait',motion=dict(kind='hold',subject='phone',caption_zone='bottom'))]))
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
            self.assertEqual(sum("retry_from" not in call.kwargs for call in notify.call_args_list), 2)
            with self.assertRaisesRegex(art.BridgeError,'REPAIR_LIMIT'):
                self.bridge.repair('motion',key,'c'*64,'MOTION_HASH_MISMATCH')
            self.assertEqual(sum("retry_from" not in call.kwargs for call in notify.call_args_list), 2)

    def test_retry_after_signal_failure(self):
        self.bridge.event_branch = 'fixture'
        key = 'b'*64
        args = ('layers', key, 'd'*64, 'CATALOG_SCHEMA_INVALID')
        self.assertEqual(poll._bridge_code(art.BridgeError(args[-1])), args[-1])
        self.assertEqual(poll._bridge_code(art.BridgeError('Art bridge HTTP 503')), 'BRIDGE_HTTP')
        with patch.object(self.bridge, 'notify', side_effect=art.BridgeError('SIGNAL_CONFLICT')):
            with self.assertRaises(art.BridgeError):
                self.bridge.repair(*args)
        for current in ['a'*64, key]:
            signal = dict(version=1, stage='layers', key=current, revision=None)
            self.raw['/contents/signal.json','fixture'] = art.canonical(dict(
                content=base64.b64encode(art.canonical(signal)).decode(), sha='a'*40))
            self.bridge.repair(*args)
            self.assertEqual(self.db.puts, 2 if current == key else 1)
        self.assertNotIn((self.bridge._path(key, 'repair-2.json'), None), self.raw)

    def test_corrected_sample_despite_rejected_receipt(self):
        binding = dict(motion_version=5, job_id='sample', draft_id='a'*64)
        key = art.digest(binding)
        order = dict(binding=binding)
        self.bridge.event_branch = 'fixture'
        path = lambda name: self.bridge._path(key, name)
        self.raw[path('request.json'), None] = art.canonical(order)
        self.raw[path('sample.json'), None] = art.canonical(dict(
            commit='f'*40, request_digest=art.digest(order)))
        with patch.object(self.bridge, 'notify'), patch('studio_sample.common.gh') as dispatch:
            for _ in range(3):
                self.bridge.repair('layers', key, 'd'*64, 'CATALOG_ASSET_SIZE_MISMATCH')
            dispatch.assert_called_once()
