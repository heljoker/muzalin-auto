import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / 'src'
VIDEO_ID = 'abcdefghijk'


def load(name):
    spec = importlib.util.spec_from_file_location(name, SRC / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    return module


@unittest.skipUnless(shutil.which('ffmpeg'), 'requires FFmpeg')
class FinalArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.archive = self.root / 'private'
        self.archive.mkdir()
        self.master = self.root / 'fixture.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=180x320:r=30',
                        '-t', '0.5', '-threads', '2', '-c:v', 'libx264', str(self.master)], check=True)
        deps = {name: Mock() for name in (
            'common pipeline llm long_form send_topics topic_task tg requests youtube_schedule '
            'google.oauth2.credentials googleapiclient.discovery googleapiclient.errors googleapiclient.http'
        ).split()}
        self.common, self.pipeline, self.tg = [deps[name] for name in ('common', 'pipeline', 'tg')]
        self.common.NL = '\n'
        self.common.ROOT = self.root
        self.common.current_stage.return_value = 'test'
        self.common.worker_status.return_value = 'completed', 'success'
        self.common.persist.return_value = True
        self.common.env.return_value = '42'
        self.common.delete_worker_artifact.return_value = True
        self.cfg = {'final_archive_dir': str(self.archive), 'short': {
            'width': 180, 'height': 320, 'min_seconds': 0, 'max_seconds': 90,
        }}
        self.common.load_config.return_value = self.cfg
        with patch.dict(sys.modules, deps):
            self.storage = load('final_archive')
            self.yt = self.pipeline.yt = load('yt')
            self.review = load('mix_review')
            load('shot_beats')
            load('buffer_report')
            self.poll = load('poll')
            self.worker = load('worker')
        self.addCleanup(self.poll._dispatch_pool.shutdown)
        self.yt.client = Mock()
        self.api = self.yt.client.return_value.videos.return_value
        self.api.insert.return_value.next_chunk.return_value = (
            None, {'id': VIDEO_ID, 'status': {'privacyStatus': 'private'}})
        self.yt.ensure_private = Mock(return_value='private')
        self.yt.publish = Mock()
        self.job = {'id': 'qa', 'kind': 'short', 'topic': {'title': 'Fixture'}, 'voice_only': True,
                    'voice_artifact_run_id': 11, 'draft': {'title': 'Fixture', 'description': 'Offline'}}
        self.pipeline.render_draft.side_effect = self.fake_render
        self.pipeline.verify_video.return_value = .5
        self.common.gh.side_effect = self.restore

    def fake_render(self, job, cfg, out):
        final = out / 'final.mp4'
        shutil.copyfile(self.master, final)
        return {'title': 'Fixture', 'kind': 'short', 'seconds': .5, 'preview_path': str(final)}

    def restore(self, *args, **kwargs):
        destination = Path(args[args.index('-D') + 1])
        if args[2] == '22':
            shutil.copytree(self.root / 'review-output', destination)
        else:
            destination.mkdir()
            (destination / 'narration.mp3').write_bytes(b'saved audio placeholder')
            (destination / 'audio_manifest.json').write_text('{}')
            (destination / 'result.json').write_text(json.dumps({
                'ok': True, 'mode': 'voice', 'job_id': 'qa',
                'draft_id': self.worker._draft_id(self.job),
            }))

    def worker_result(self):
        with patch.dict(sys.modules, {'mix_review': self.review}), \
                patch.dict(os.environ, WORKER_MODE='render', WORKER_REQUEST_ID='a'*32), patch('private_worker.snapshot', return_value=self.job):
            self.worker.main()
        folder = self.root / 'worker-output'
        return json.loads((folder / 'result.json').read_text()), folder

    def finalize(self, *, consume=True):
        preview, folder = self.worker_result()
        self.assertTrue(preview['meta']['review_mix'])
        self.assertNotIn('archive_requested', preview['meta'])
        self.assertFalse((folder / 'final.mp4').exists())
        self.api.insert.assert_not_called()
        if consume:
            state = {'current': self.job, 'worker': dict(job_id='qa', run_id=22, mode='render')}
            downloaded = self.root / 'mix-api-download'
            shutil.copytree(folder, downloaded)
            self.common.download_worker_artifact.return_value = preview, downloaded
            self.poll._worker_finished(state)
            self.assertEqual(self.job['status'], 'await_mix')
            self.assertEqual(list(self.archive.iterdir()), [])
        folder.rename(self.root / 'review-output')
        self.job.update(mix_run=22, mix_hash=preview['meta']['mix_hash'],
                        approve_mix=preview['meta']['mix_hash'])
        return self.worker_result()

    def poll_result(self, result, folder):
        self.common.download_worker_artifact.return_value = result, folder
        state = {'current': self.job, 'worker': dict(job_id='qa', run_id=23, mode='render'), 'queue': []}
        self.poll._worker_finished(state)
        return state

    def test_final_private_master_is_archived_before_delete(self):
        result, folder = self.finalize()
        self.assertEqual(result['meta']['video_id'], VIDEO_ID)
        receipt = json.loads((folder / 'upload_receipt.json').read_text())
        self.assertTrue(receipt['verified_private'])
        self.assertEqual(receipt['uploaded_sha256'], self.storage.digest(self.master))
        # Telegram preview bytes are deliberately different from the uploaded master.
        (folder / 'preview.mp4').write_bytes(b'compressed delivery fixture')
        filename = self.archive / f'short-qa-{VIDEO_ID}.mp4'
        self.common.delete_worker_artifact.side_effect = lambda run_id: (
            self.assertEqual(filename.read_bytes(), self.master.read_bytes()) or True
        )
        state = self.poll_result(result, folder)
        self.assertEqual(state['current']['status'], 'await_ready')
        self.assertNotIn('archive_pending', state['current'])
        saved = json.loads(filename.with_suffix('.json').read_text())
        self.assertEqual(saved['video_id'], VIDEO_ID)
        self.assertEqual(saved['sha256'], self.storage.digest(filename))
        self.common.delete_worker_artifact.assert_any_call(23)
        self.api.insert.assert_called_once()
        self.yt.publish.assert_not_called()

    def test_unavailable_archive_retains_source_even_after_keep_private(self):
        self.cfg['final_archive_dir'] = str(self.root / 'missing')
        result, folder = self.finalize()
        state = self.poll_result(result, folder)
        self.assertTrue(self.job['archive_pending'])
        self.assertEqual(self.job['artifact_run_id'], 23)
        self.assertIn('run 23', self.tg.send_video.call_args.args[1])
        with patch.dict(os.environ, TELEGRAM_OWNER_ID=''):
            sender = {'id': 42}
            self.poll.handle({'callback_query': {'id': 'keep', 'from': sender,
                'message': {'chat': sender}, 'data': 'keep_private:qa'}}, self.cfg, state)
        self.assertEqual(state['completed'][0]['artifact_run_id'], 23)
        self.assertNotIn(23, [call.args[0] for call in self.common.delete_worker_artifact.call_args_list])
        self.api.insert.assert_called_once()
        self.yt.publish.assert_not_called()

    def test_hash_binding_conflict_and_idempotency(self):
        _, folder = self.finalize()
        basename = self.archive / f'short-qa-{VIDEO_ID}.mp4'
        self.storage.save_master(str(self.archive), str(folder), 'qa', VIDEO_ID, 'short')
        inode = basename.stat().st_ino
        self.storage.save_master(str(self.archive), str(folder), 'qa', VIDEO_ID, 'short')
        self.assertEqual(basename.stat().st_ino, inode)
        basename.write_bytes(b'conflicting copy')
        with self.assertRaises(ValueError):
            self.storage.save_master(str(self.archive), str(folder), 'qa', VIDEO_ID, 'short')
        self.assertEqual(basename.read_bytes(), b'conflicting copy')
        with self.assertRaises(ValueError):
            self.storage.save_master(str(self.archive), str(folder), 'other', VIDEO_ID, 'short')
        with self.assertRaises(ValueError):
            self.storage.save_master('relative', str(folder), 'qa', VIDEO_ID, 'short')
        link = self.root / 'link'
        link.symlink_to(self.archive, target_is_directory=True)
        with self.assertRaises(OSError):
            self.storage.save_master(str(link), str(folder), 'qa', VIDEO_ID, 'short')

    def test_disabled_keeps_old_cleanup(self):
        self.cfg.pop('final_archive_dir')
        result, folder = self.finalize()
        self.assertFalse((folder / 'final.mp4').exists())
        self.assertNotIn('archive_requested', result['meta'])
        self.poll_result(result, folder)
        self.common.delete_worker_artifact.assert_any_call(23)
        self.assertEqual(list(self.archive.iterdir()), [])
