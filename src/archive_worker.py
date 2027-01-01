"""Trusted Actions steps only. No queue writes, no YouTube credentials."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import art_bridge
import common
import final_archive as archive
import private_worker
from drive_api import Drive, DriveError

RESULT = Path('worker-output/result.json')
CACHE = Path('archive-cache')


def dispatch():
    request = os.environ['WORKER_REQUEST_ID']
    if not re.fullmatch('[a-f0-9]{32}', request):
        raise ValueError()
    snapshot = art_bridge.Bridge(common.load_config())._json(
        '/contents/dispatch/' + request + '.json', limit=art_bridge.CONTROL_BYTES, raw=True)
    job = snapshot['job']
    if job['dispatch_request_id'] != request or snapshot['mode'] != os.environ['WORKER_MODE']:
        raise ValueError()
    return job


def seal_backup(folder, dest, run):
    # Hide content hashes and filenames from public artifact listings.
    index = json.loads((folder/'index.json').read_bytes())
    dest.mkdir()
    for i, name in enumerate(['index.json', *sorted(index['hashes'])]):
        if i and not archive.section(name):
            raise ValueError()
        data = (folder/name).read_bytes()
        (dest/f'{i}.sealed').write_bytes(private_worker.cipher(run, 'backup/'+name).encrypt(data))


def unseal(folder, run):
    def read(i, name):
        return private_worker.cipher(run, 'backup/'+name).decrypt((folder/f'{i}.sealed').read_bytes())
    raw = read(0, 'index.json')
    (folder/'index.json').write_bytes(raw)
    for i, name in enumerate(sorted(json.loads(raw)['hashes']), 1):
        if not archive.section(name):
            raise ValueError()
        (folder/name).write_bytes(read(i, name))


def retry(run, drive):
    if not re.fullmatch('[0-9]+', str(run)):
        raise ValueError()
    with tempfile.TemporaryDirectory() as folder:
        common.gh('run', 'download', str(run), '-n', 'archive-backup', '-D', folder, timeout=180)
        unseal(Path(folder), run)
        return archive.sync(drive, Path(folder), run)


def prefetch():
    job = dispatch()
    run = job.get('mix_run') or job.get('voice_artifact_run_id')
    if not run or archive.mode() not in ('RECOVERY', 'ACTIVE'):
        return
    drive = Drive()
    CACHE.mkdir()
    def fetch(source, wanted):
        pin = job.get('storage_pins', {}).get(str(source))
        if not pin and str(source) in job.get('_storage_retry', []):
            pin = retry(source, drive)
        if not pin:
            return 0
        target = CACHE / str(source)
        count = archive.restore_files(drive, pin, job, source, wanted, target)
        (target/'.verified').touch()
        return count

    def wanted(name):
        if job.get('mix_run'):
            return name in ('preview.mp4', 'narration.mp3', 'resume.json')
        return archive.section(name) == 3 or name == 'resume.json'

    count = fetch(run, wanted)
    (CACHE/'ready').write_text(str(count))
    picture = job.get('picture_run')
    if not job.get('mix_run') and picture and picture != run:
        count += fetch(picture, lambda name: name == 'picture.enc' or archive.section(name) in (5,6))
        (CACHE/'ready').write_text(str(count))


def synchronize():
    run = os.environ['GITHUB_RUN_ID']
    status = dict(run=run, backup=bool(os.getenv('BACKUP_ID')), synced={})
    result = json.loads(RESULT.read_bytes())
    if not result.get('ok'):
        return
    def persist():
        result['storage'] = status
        temp = RESULT.with_suffix('.tmp')
        temp.write_bytes(archive.encode(result))
        temp.replace(RESULT)
    status['error'] = 'timeout'
    persist()
    try:
        drive = Drive()
        status.update(archive.sync(drive, archive.STAGING, run))
        status.pop('error')
        persist()
        try:
            retries = dispatch().get('_storage_retry', [])
        except Exception:
            retries = []
        for previous in retries[:3]:
            try:
                status['synced'][previous] = retry(previous, drive)
                persist()
            except Exception:
                continue
    except DriveError as exc:
        status['error'] = exc.code
    except Exception:
        status['error'] = 'checkpoint'
    status['restored'] = int((CACHE/'ready').read_text()) if (CACHE/'ready').exists() else 0
    persist()


if __name__ == '__main__':
    try:
        if archive.mode() != 'OFF':
            if sys.argv[1] == 'restore':
                prefetch()
            elif sys.argv[1] == 'seal':
                seal_backup(archive.STAGING, Path('archive-sealed'), os.environ['GITHUB_RUN_ID'])
            elif sys.argv[1] == 'sync':
                synchronize()
    except Exception:
        print('Archive step unavailable')
        raise SystemExit(1) from None
