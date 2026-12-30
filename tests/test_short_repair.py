from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

from test_core import common, poll
from test_art_bridge import MemoryGitHub, CFG
import art_bridge as art
import llm
import visual_cache


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.api = MemoryGitHub()
        self.bridge = art.Bridge(CFG, session=self.api, token='fixture')
        self.job = dict(id='sample', kind='short', draft={'scenes':[]}, voice_artifact_run_id=11,
                        status='await_mix', mix_run=17, picture_run=17, assets=[{}, {}])
        self.binding = dict(job_id='sample', draft_id=art.draft_id(self.job), voice_run_id=11,
                            orientation='portrait', voice_sha256='voice', timing_sha256='time', epoch=0)
        self.beats = [dict(kind='hold', subject=s, caption_zones=['top']) for s in ('motor', 'wheel')]
        self.ref = self.bridge.publish(self.binding, lambda: self.beats)
        self.job.update(art_request=self.ref, art_receipt=self.approve(self.ref, [b'first', b'second']))

    def approve(self, ref, contents):
        commit = ref['key'][:40]
        prefix = self.bridge._path(ref['key'], 'catalog/')
        files, clips = {}, []
        for i, (beat, data) in enumerate(zip(self.bridge.bound_request(ref)['beats'], contents, strict=True)):
            name = f'{i}.mp4'
            digest = sha256(data).hexdigest()
            files[name] = dict(bytes=len(data), sha256=digest)
            self.api.files[prefix+name, commit] = data
            clips.append(dict(id=str(i), shot=i, orientation='portrait', approved=True,
                              creator='test', license='original', rights='original', style='brand_anime',
                              file=name, sha256=digest, tags=beat['subject'],
                              motion=dict(subject=beat['subject'], kind='hold', caption_zone='top')))
        manifest = art.canonical(dict(version=1, files=files, clips=clips, request_digest=ref['digest']))
        self.api.files[prefix+'manifest.json', commit] = manifest
        self.api.files[self.bridge._path(ref['key'],'receipt.json'), None] = art.canonical(dict(
            request_digest=ref['digest'], approved=True, commit=commit, catalog_sha256=sha256(manifest).hexdigest()))
        return self.bridge.status(ref)[1]

    def test_only_selected_shot_queued_and_restored_even_on_filename_collision(self):
        for number, replacement in [(2, b'new'), (1, b'updated')]:
            epoch = dict(receipt=self.job['art_receipt'], shots=[number])
            ref, pending = self.bridge.status(self.job['art_request'], epoch)
            self.assertIsNone(pending)
            self.assertEqual(self.bridge.bound_request(ref)['beats'], [self.beats[number-1]])
            self.assertEqual(self.bridge.status(self.job['art_request'], epoch), (ref, None))
            self.job.update(art_request=ref, art_receipt=self.approve(ref,[replacement]))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            beats, ids = self.bridge.materialize(ref, self.job['art_receipt'], out, 'voice', 'time', 'portrait')
            self.assertEqual(beats, self.beats)
            self.assertEqual(len(set(ids)), 2)
            clips = json.loads((out/'clips.json').read_text())['clips']
            self.assertEqual([(out/c['file']).read_bytes() for c in clips], [b'updated', b'new'])
            with self.assertRaises(art.BridgeError):
                self.bridge.materialize(ref, self.job['art_receipt'], out, 'different', 'time', 'portrait')

    def test_manual_replacement_invalidates_previous_approval(self):
        state = dict(current=self.job, worker=None)
        with patch.object(poll, '_authorized', return_value=True), patch.object(poll.tg,'send'), \
             patch.object(poll, 'save_state'), patch.object(common,'persist'):
            for text in ('/shot 0', '/shot 3'):
                poll.on_message({'text':text}, CFG, state)
                self.assertEqual(self.job['status'], 'await_mix')
            poll.on_message({'text':'/shot 2'}, CFG, state)
        self.assertEqual(self.job['status'], 'await_art')
        self.assertEqual(self.job['picture_run'], 17)
        self.assertEqual(self.job['art_epoch']['shots'], [2])
        self.assertNotIn('mix_run', self.job)
        self.assertNotIn('art_receipt', self.job)

    def test_freeze_is_repaired_once_and_never_approved(self):
        self.job.pop('mix_run')
        state = dict(current=self.job, control={})
        with patch.object(common, 'worker_status', return_value=('completed','failure')), \
             patch.object(common, 'download_worker_artifact') as download, patch.object(common,'merge_worker_usage'), \
             patch.object(poll, 'save_state'), patch.object(common,'persist'), patch.object(poll.tg,'send'), \
             patch.object(poll.yt, 'find_upload_by_job', return_value=None):
            for run, status in [(23,'await_art'), (24,'failed')]:
                state['worker'] = dict(job_id='sample', mode='render', run_id=run)
                self.job.update(status='worker_render', art_receipt={'commit':'fake'})
                with tempfile.TemporaryDirectory() as td:
                    download.return_value = (dict(ok=False, job_id='sample', mode='render',
                        failed_stage='verify_object_motion', repair_shots=[1], picture_cached=True), Path(td))
                    poll._worker_finished(state)
                self.assertEqual(self.job['status'], status)
                self.assertEqual(self.job['picture_run'], run)
                self.assertIsNone(state['worker'])
            with patch.object(poll, '_authorized', return_value=True):
                poll.on_message({'text':'/shot'}, CFG, state)
            self.assertEqual(self.job['status'], 'await_art')
            self.assertEqual(self.job['art_epoch']['shots'], [1])

    def test_encrypted_cache_reuses_only_unchanged_shots_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, ART_BRIDGE_TOKEN='fixture'), \
             patch.object(common, 'increment_usage'), patch('build.increment_usage'), \
             patch.object(common, 'gh') as download, patch.object(visual_cache.remotion_visual, 'render') as render:
            folder = Path(td)
            cache = {'binding':['job','revision',11]}
            fingerprints = ['a','b','c','d']
            def render_batch(out, clips, counts, *args, **kwargs):
                color = 'blue' if len(clips) == 4 else 'red'
                subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i',f'color={color}:s=96x160:r=30',
                                '-frames:v',str(sum(counts)), '-c:v','libx264',out/'silent.mp4'], check=True)
            render.side_effect = render_batch
            def assemble():
                return visual_cache.render(folder, {i:str(i) for i in range(4)}, [8,10,9,7], 96,160,30,
                                           [False]*4, [dict(kind='hold')]*4, fingerprints, cache)
            self.assertFalse(assemble())
            saved = (folder/'picture.enc').read_bytes()
            self.assertNotIn(b'ftyp',saved[:60])
            cache['run'] = 17
            download.side_effect = lambda *a, **kw: (Path(a[-1])/'picture.enc').write_bytes(saved)
            self.assertEqual(assemble(), {0,1,2,3})
            self.assertEqual(render.call_count, 1)
            fingerprints[2] = 'new'
            self.assertEqual(assemble(), {0,1,3})
            self.assertEqual(render.call_args.args[2], [9])
            rgb = subprocess.check_output(['ffmpeg','-v','error','-i',folder/'silent.mp4',
                '-vf','scale=1:1','-pix_fmt','rgb24','-f','rawvideo','-'])
            self.assertEqual([i for i in range(len(rgb)//3) if rgb[3*i] > 170], list(range(18,27)))
            self.assertEqual(len(rgb), 34*3)
            saved = saved[:-1] + bytes([saved[-1] ^ 1])
            self.assertFalse(assemble())
            self.assertEqual(render.call_count, 3)


class RoutingTests(unittest.TestCase):
    def test_route_by_task_and_accounting_including_invalid_replies(self):
        big, small = '@cf/openai/gpt-oss-120b', '@cf/openai/gpt-oss-20b'
        provider = dict(name='cloudflare', models=[big,small], key='test', base='https://example.test')
        usage = dict(prompt_tokens=4000, completion_tokens=1000, total_tokens=5000)
        def response(text):
            r = Mock(status_code=200)
            r.json.return_value = dict(choices=[dict(message=dict(content=text))],usage=usage)
            return r
        with tempfile.TemporaryDirectory() as td, patch.object(llm, 'USAGE_FILE', Path(td)/'usage.json'), \
             patch.object(llm,'active_providers',return_value=[provider]), patch.object(common,'ROOT',Path(td)), \
             patch.dict(os.environ, MUZALIN_STAGE='topic_selection'), patch.object(llm._session,'post') as post:
            post.side_effect = [response('{"ok":1}'),response('invalid'),response('{"ok":1}'),response('{"ok":1}')]
            llm.ask_json('topic', {}, lightweight=True)
            os.environ['MUZALIN_STAGE'] = 'script_generation'
            llm.ask_json('script', {})
            llm.ask_edited_json('structure',{}, check=lambda x: True)
            self.assertEqual([call.kwargs['json']['model'] for call in post.call_args_list], [small,big,big,small])
            stats = llm._load_usage()['token_usage_by_stage']
            self.assertEqual(stats['topic_selection']['cloudflare/'+small]['neuron_micros'], 100001000)
            script = stats['script_generation']['cloudflare/'+big]
            self.assertEqual(script['attempts'], 2)
            self.assertEqual(script['neuron_micros'], 390908000)
            self.assertIn('390.91 Neurons', poll._usage_report())
