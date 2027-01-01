import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
import final_archive as archive
import archive_worker as worker
from drive_api import DriveError


class Fake:
    root = 'root'

    def __init__(self):
        self.items = {}

    def folder(self, parent, name):
        return parent+'/'+name

    def quota(self):
        return {'usage':'200', 'limit':'1000'}

    def find(self, parent, name):
        key = self.folder(parent, name)
        return key if key in self.items else None

    def put_checked(self, parent, name, data):
        previous = self.find(parent, name)
        return self.put(parent, name, data), bool(previous)

    def put(self, parent, name, data):
        key = self.folder(parent, name)
        if self.items.setdefault(key, data) != data:
            raise DriveError('conflict')
        return key

    def get(self, key):
        return self.items[key]


class Checkpoint(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stage = self.root/'stage'
        self.out = self.root/'out'
        self.out.mkdir()
        self.drive = Fake()
        self.job = dict(id='j', kind='short', draft={'scenes':['A']}, script_revision=1)
        self.enterContext(patch.dict(os.environ, GITHUB_RUN_ID='21', ART_BRIDGE_TOKEN='fixture'))
        self.enterContext(patch.object(archive, 'STAGING', self.stage))
        self.enterContext(patch.object(worker, 'RESULT', self.out/'result.json'))
        (self.out/'narration.mp3').write_bytes(b'voice')
        (self.out/'audio_manifest.json').write_bytes(b'[]')
        (self.out/'result.json').write_bytes(b'{"ok":true}')
        (self.out/'state.enc').write_bytes(b'never')
        archive.capture(self.job, {'mode':'voice'}, self.out)

    def sync(self):
        return archive.sync(self.drive, self.stage, 21)

    def restore(self, pin, name='restored'):
        return archive.restore_files(self.drive, pin, self.job, 21, lambda n:True, self.root/name)

    def test_voice_resume_idempotent(self):
        first = self.sync()
        again = self.sync()
        self.assertEqual(first['sha256'], again['sha256'])
        self.assertEqual(again['count'], again['reused'])
        self.assertNotIn(b'never', self.drive.items.values())
        self.job['captions'] = 'edited'
        self.restore(first)
        self.assertEqual((self.root/'restored/narration.mp3').read_bytes(), b'voice')
        self.job['draft']['scenes'] = ['B']
        with self.assertRaises(ValueError):
            self.restore(first, 'stale')

    def test_manifest_and_blob_corruption(self):
        pin = self.sync()
        raw = self.drive.get(pin['file_id'])
        self.drive.items[pin['file_id']] = b'{}'
        with self.assertRaises(ValueError):
            self.restore(pin)
        self.drive.items[pin['file_id']] = raw
        self.drive.items[json.loads(raw)['files'][0]['file_id']] = b'wrong'
        with self.assertRaises(ValueError):
            self.restore(pin)

    def test_conflict_preserves_first(self):
        pin = self.sync()
        index = self.stage/'index.json'
        index.write_bytes(archive.encode(dict(json.loads(index.read_bytes()), revision=2)))
        with self.assertRaises(DriveError):
            self.sync()
        self.restore(pin)

    def test_incomplete(self):
        (self.stage/'narration.mp3').write_bytes(b'cut')
        with self.assertRaises(ValueError):
            self.sync()
        self.assertFalse(any(k.endswith('manifest.json') for k in self.drive.items))

    def test_backup_retry(self):
        folder = self.root/'backup'
        worker.seal_backup(self.stage, folder, 21)
        self.assertTrue(all(p.stem.isdecimal() for p in folder.iterdir()))
        self.assertFalse(any(b'voice' in p.read_bytes() for p in folder.iterdir()))
        def download(*args, **kwargs):
            import shutil
            shutil.copytree(folder, args[-1], dirs_exist_ok=True)
        with patch.object(worker.common, 'gh', download):
            self.restore(worker.retry(21, self.drive))
        with patch.object(worker.common, 'gh', side_effect=RuntimeError('expired')):
            with self.assertRaises(RuntimeError):
                worker.retry(21, self.drive)

    def test_pending_late_reply_retry(self):
        with patch.object(worker, 'Drive', side_effect=DriveError('quota')):
            worker.synchronize()
        status = json.loads(worker.RESULT.read_bytes())['storage']
        state = {}
        archive.remember(state, self.job, 22, status)
        self.assertFalse(state)
        archive.remember(state, self.job, 21, status)
        self.assertFalse(archive.disposable(state, 21))
        self.assertIn('quota', archive.summary(state))
        archive.remember(state, self.job, 21, self.sync())
        self.assertTrue(archive.disposable(state, 21))

    def test_off_shadow(self):
        for value in ('OFF','SHADOW','invalid'):
            with patch.dict(os.environ, GDRIVE_MODE=value), patch.object(worker.common,'gh') as gh:
                archive.download(21, self.root/'fallback', gh)
                gh.assert_called_once()

    def test_scene_layer(self):
        from PIL import Image
        layer = 'f'*64 + '.png'
        plate = 'a'*64 + '.mp4'
        Image.new('RGB',(16,16)).save(self.out/layer)
        (self.out/plate).write_bytes(b'plate')
        self.job['art_receipt'] = {'catalog_sha256':'abc'}
        archive.capture(self.job, {'mode':'render'}, self.out)
        pin = self.sync()
        self.assertEqual(1, archive.restore_files(self.drive,pin,self.job,21,
                          lambda n:n==layer,self.root/'layer'))
        self.assertEqual((self.root/'layer'/layer).read_bytes(), (self.out/layer).read_bytes())

    def test_interruption_after_render(self):
        data = b'fixture-master'
        video_id = 'abcdefghijk'
        (self.out/'final.mp4').write_bytes(data)
        receipt = dict(job_id='j', video_id=video_id, privacy_status='private',
                       verified_private=True, uploaded_sha256=archive.sha(data))
        (self.out/'upload_receipt.json').write_bytes(archive.encode(receipt))
        archive.capture(self.job, dict(mode='render', meta=dict(video_id=video_id)), self.out)
        backup = self.root/'sealed'
        worker.seal_backup(self.stage, backup, 21)
        with patch.object(self.drive, 'put', side_effect=DriveError('transient')):
            with self.assertRaises(DriveError):
                self.sync()
        worker.unseal(backup, 21)
        pin = archive.sync(self.drive, backup, 21)
        self.restore(pin)
        self.assertEqual((self.root/'restored/final.mp4').read_bytes(), data)

    def test_concurrent_replays(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            pins = list(pool.map(lambda _:self.sync(), [1,2]))
        self.assertEqual(pins[0]['sha256'], pins[1]['sha256'])
        self.assertEqual(sum(name.endswith('/manifest.json') for name in self.drive.items), 1)

    def test_recovery_worker(self):
        pin = self.sync()
        self.job.update(voice_artifact_run_id=21, storage_pins={'21':pin})
        with patch.dict(os.environ, GDRIVE_MODE='RECOVERY'), patch.object(worker,'dispatch',return_value=self.job), \
             patch.object(worker,'Drive',return_value=self.drive), patch.object(worker,'CACHE',self.root/'cache'):
            worker.prefetch()
            self.assertTrue((worker.CACHE/'21/.verified').exists())
            self.assertEqual(json.loads((worker.CACHE/'21/result.json').read_bytes())['job_id'], 'j')

    def test_interrupted_sync_has_durable_warning(self):
        with patch.object(worker, 'Drive', side_effect=KeyboardInterrupt), patch.dict(os.environ, BACKUP_ID='42'):
            with self.assertRaises(KeyboardInterrupt):
                worker.synchronize()
        status = json.loads(worker.RESULT.read_bytes())['storage']
        self.assertEqual(status['error'], 'timeout')
        self.assertTrue(status['backup'])

    def test_unverified_master_is_never_checkpointed(self):
        (self.out/'final.mp4').write_bytes(b'test')
        with self.assertRaises(FileNotFoundError):
            archive.capture(self.job, dict(mode='render',meta=dict(video_id='abcdefghijk')), self.out)
