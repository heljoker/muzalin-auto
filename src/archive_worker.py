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


def retry(run, drive):
    if not re.fullmatch('[0-9]+', str(run)):
        raise ValueError()
    with tempfile.TemporaryDirectory() as folder:
        common.gh('run', 'download', str(run), '-n', 'archive-backup', '-D', folder, timeout=180)
        private_worker.restore(folder, run)
        return archive.sync(drive, Path(folder), run)


def prefetch():
    job = dispatch()
    run = job.get('mix_run') or job.get('voice_artifact_run_id')
    if not run or archive.mode() not in ('RECOVERY', 'ACTIVE'):
        return
    drive = Drive()
    pin = job.get('storage_pins', {}).get(str(run))
    if not pin and str(run) in job.get('_storage_retry', []):
        pin = retry(run, drive)
    if not pin:
        return
    def wanted(name):
        if job.get('mix_run'):
            return name in ('preview.mp4', 'narration.mp3', 'resume.json')
        return archive.section(name) == 3 or name == 'resume.json'
    target = CACHE / str(run)
    CACHE.mkdir()
    count = archive.restore_files(drive, pin, job, run, wanted, target)
    (CACHE/'ready').write_text(str(count))


def synchronize():
    run = os.environ['GITHUB_RUN_ID']
    status = dict(run=run, backup=bool(os.getenv('BACKUP_ID')), synced={})
    try:
        drive = Drive()
        status.update(archive.sync(drive, archive.STAGING, run))
        for previous in dispatch().get('_storage_retry', [])[:3]:
            try:
                status['synced'][previous] = retry(previous, drive)
            except Exception:
                continue
    except DriveError as exc:
        status['error'] = exc.code
    except Exception:
        status['error'] = 'checkpoint'
    result = json.loads(RESULT.read_bytes())
    status['restored'] = int((CACHE/'ready').read_text()) if (CACHE/'ready').exists() else 0
    result['storage'] = status
    temp = RESULT.with_suffix('.tmp')
    temp.write_bytes(archive.encode(result))
    temp.replace(RESULT)


if __name__ == '__main__':
    try:
        if archive.mode() != 'OFF':
            if sys.argv[1] == 'restore':
                prefetch()
            elif sys.argv[1] == 'seal':
                private_worker.seal(archive.STAGING, Path('archive-sealed'), os.environ['GITHUB_RUN_ID'])
            elif sys.argv[1] == 'sync':
                synchronize()
    except Exception:
        print('Archive step unavailable')
        raise SystemExit(1) from None
