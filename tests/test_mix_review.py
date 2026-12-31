import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import test_poll_controls

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import mix_review as mix
import worker


class MixCommands(unittest.TestCase):
    setUp = test_poll_controls.Controls.setUp
    event = test_poll_controls.Controls.event

    def test_controls_and_duplicate_delivery(self):
        self.job.update(kind='short',status='await_mix',mix_run=32,mix_hash='abc',
                        track={'title':'Test'},track_count=2,mix_level=-21,mix_index=0)
        for i, (action, key, value) in enumerate([
            ('quieter','mix_level',-24),('louder','mix_level',-21),
            ('replace_music','mix_index',1),('no_music','voice_only',True),
            ('accept_mix','approve_mix','abc')]):
            self.p.log.reset_mock()
            self.event(action+':j:32',button=True,cid=str(i))
            self.assertEqual(self.job[key],value)
            self.p._start_worker.assert_called_with(self.state,self.job,'render')
        self.event('accept_mix:j:31',button=True,cid='stale')
        self.assertEqual(self.p._start_worker.call_count,5)
        self.job.update(status='await_ready',video_id='v')
        for k,action in enumerate(['publish:j','voice_only:j:v','publish:j:v','claims_ok:j:other','claims_ok:j:v']):
            self.event(action,button=True,cid='x'+str(k))
            self.p.yt.publish.assert_not_called()
        self.assertEqual(self.job['claims_for'],'v')
        self.p.yt.publish.return_value='public'
        self.job['topic']={'title':'Test'}
        self.p._start_next=lambda state: None
        self.event('publish:j:v',button=True,cid='final')
        self.p.yt.publish.assert_called_once_with('v')


class MixIntegration(unittest.TestCase):
    def test_remix_approval_and_revocation(self):
        with tempfile.TemporaryDirectory() as td, patch.object(mix.common,'ROOT',Path(td)), \
                patch.object(mix.pipeline.yt,'upload',return_value='private') as upload, \
                patch.object(mix.pipeline,'render_draft') as render:
            root=Path(td)
            music=root/'music'
            music.mkdir()
            def ff(*args):
                return subprocess.check_output(['ffmpeg','-v','error',*map(str,args)])
            def frames(path):
                return ff('-i',path,'-map','0:v','-c','copy','-f','hash','-')
            records=[]
            for i in (1,2):
                path=music/f'fixture{i}.wav'
                ff('-f','lavfi','-i',f'anoisesrc=d={i}:a=0.03',path)
                records.append(dict(title=str(i),author='fixture',source='test',rights='test only',
                    attribution='test',file=path.name,sha256=mix.digest(path),
                    platforms=dict.fromkeys(('youtube','instagram','tiktok'),True)))
            manifest=music/'tracks.json'
            manifest.write_text(json.dumps(records))
            cfg={'short':dict(width=640,height=360,min_seconds=2,max_seconds=4)}
            job=dict(id='j',kind='short',draft={'description':'fixture'})
            out=root/'1'
            out.mkdir()
            ff('-f','lavfi','-i','testsrc2=s=640x360:r=30:d=3','-c:v','libx264',out/'final.mp4')
            ff('-f','lavfi','-i','sine=duration=3',out/'narration.mp3')
            original=frames(out/'final.mp4')
            render.return_value={}
            def download(*args,**kwargs):
                shutil.copytree(root/args[2],args[-1])
            with patch.object(mix.common,'gh',side_effect=download):
                for run in range(1,4):
                    out=root/str(run)
                    out.mkdir(exist_ok=True)
                    if run==2:
                        job['mix_level']=-24
                    if run==3:
                        job['mix_index']=1
                    meta=mix.process(job,cfg,out,'d')
                    self.assertEqual(meta['track']['title'],'2' if run==3 else '1')
                    self.assertEqual(frames(out/'preview.mp4'),original)
                    (out/'result.json').write_text(json.dumps(dict(ok=True,job_id='j',mode='render',meta=meta)))
                    worker._remove_heavy_files(out,'mix')
                    job.update(mix_run=run,mix_hash=meta['mix_hash'])
                render.assert_called_once()
                upload.assert_not_called()
                job['approve_mix']=job['mix_hash']
                manifest.write_text('[]')
                for name in ['revoked','valid']:
                    out=root/name
                    out.mkdir()
                    if name=='revoked':
                        with self.assertRaises(ValueError):
                            mix.process(job,cfg,out,'d')
                        upload.assert_not_called()
                        manifest.write_text(json.dumps(records))
                    else:
                        final=mix.process(job,cfg,out,'d')
                        self.assertEqual(final['video_id'],'private')
                        self.assertEqual(mix.digest(out/'final.mp4'),job['mix_hash'])
                        upload.assert_called_once()

class WorkerBoundary(unittest.TestCase):
    def test_no_catalog_to_explicit_private_decision(self):
        import os
        with tempfile.TemporaryDirectory() as td, patch.object(worker.common,'ROOT',Path(td)), \
                patch.object(worker.common,'load_config',return_value={'short':dict(width=640,height=360,min_seconds=2,max_seconds=4)}), \
                patch.object(worker.common,'increment_usage'),patch.object(worker.common,'apply_usage_baseline'), \
                patch.object(mix.pipeline.yt,'upload',return_value='fixture') as upload, \
                patch.object(mix.pipeline,'prepare_voice') as tts:
            root=Path(td)
            job=dict(id='j',kind='short',topic={'title':'fixture'},draft={'description':'test'},voice_artifact_run_id=1)
            voice=root/'1'
            voice.mkdir()
            (voice/'result.json').write_text(json.dumps(dict(ok=True,mode='voice',job_id='j',draft_id=worker._draft_id(job))))
            (voice/'audio_manifest.json').write_text('{}')
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=duration=3',voice/'narration.mp3'],check=True)
            def download(*args,**kwargs):
                shutil.copytree(root/args[2],args[-1])
            def picture(job,cfg,out):
                subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=640x360:r=30:d=3',
                                '-i',out/'narration.mp3','-c:v','libx264','-c:a','aac',out/'final.mp4'],check=True)
                return {'title':'fixture','kind':'short'}
            with patch.object(worker.common,'gh',side_effect=download),patch.object(mix.pipeline,'render_draft',side_effect=picture) as build:
                for run in (2,3,4):
                    with patch.dict(os.environ,{'WORKER_MODE':'render','WORKER_REQUEST_ID':'a'*32}), patch('private_worker.snapshot', return_value=job):
                        worker.main()
                    folder=root/str(run)
                    (root/'worker-output').rename(folder)
                    meta=json.loads((folder/'result.json').read_text())['meta']
                    if run==4:
                        self.assertEqual(meta['video_id'],'fixture')
                        self.assertFalse((folder/'narration.mp3').exists())
                        break
                    self.assertTrue(meta['review_mix'])
                    self.assertTrue((folder/'narration.mp3').is_file())
                    upload.assert_not_called()
                    job.update(mix_run=run,mix_hash=meta['mix_hash'],voice_only=True)
                    if run==3:
                        job['approve_mix']=meta['mix_hash']
                build.assert_called_once()
                tts.assert_not_called()
                upload.assert_called_once()
