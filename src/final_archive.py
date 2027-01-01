"""Opt-in copy of the verified master from a private-upload worker artifact."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import uuid


def configured(cfg):
    return cfg.get('final_archive_dir') if isinstance(cfg, dict) else None


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@contextmanager
def _directory(path):
    # Open each component relative to a verified directory without following links.
    path = Path(path)
    if not path.is_absolute() or len(path.parts) < 2 or '..' in path.parts:
        raise ValueError('Archive directories must be absolute and canonical')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _read(directory, name, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError('Unexpected archive file size or type')
        yield stream


def _install(directory, name, writer, verify):
    temp = '.archive-' + uuid.uuid4().hex
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, 'wb') as output:
            writer(output)
            output.flush()
            os.fsync(output.fileno())
        verify(temp)
        try:
            os.link(temp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        except FileExistsError:
            verify(name)
        os.fsync(directory)
    finally:
        os.unlink(temp, dir_fd=directory)


MAX_VIDEO = 2 * 1024**3
MAX_RECEIPT = 16 * 1024


def save_master(root, folder, job_id, video_id, kind):
    if (not isinstance(job_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', job_id)
            or not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id)
            or kind not in ('short', 'long')):
        raise ValueError('Unverified job or video identity')
    basename = f'{kind}-{job_id}-{video_id}'
    filename, receipt_name = basename + '.mp4', basename + '.json'
    with _directory(folder) as source, _directory(root) as dest:
        with _read(source, 'upload_receipt.json', MAX_RECEIPT) as stream:
            receipt = json.load(stream)
        sha = receipt.get('uploaded_sha256')
        if (receipt.get('job_id') != job_id or receipt.get('video_id') != video_id
                or receipt.get('verified_private') is not True or receipt.get('privacy_status') != 'private'
                or not isinstance(sha, str) or not re.fullmatch(r'[a-f0-9]{64}', sha)):
            raise ValueError('Private upload receipt does not match the master')
        metadata = {'job_id': job_id, 'video_id': video_id, 'kind': kind, 'sha256': sha,
                    'title': str(receipt.get('title') or '')[:100]}
        payload = json.dumps(metadata, ensure_ascii=False, sort_keys=True).encode() + b'\n'

        def verify_receipt(name):
            with _read(dest, name, MAX_RECEIPT) as stream:
                if stream.read(MAX_RECEIPT + 1) != payload:
                    raise ValueError('Archive receipt conflict')

        def verify_video(name):
            with _read(dest, name, MAX_VIDEO) as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != sha:
                    raise ValueError('Archive master hash mismatch or conflict')

        def copy_video(output):
            with _read(source, 'final.mp4', MAX_VIDEO) as stream:
                shutil.copyfileobj(stream, output, 1024 * 1024)

        try:
            verify_receipt(receipt_name)
        except FileNotFoundError:
            pass
        try:
            verify_video(filename)
        except FileNotFoundError:
            _install(dest, filename, copy_video, verify_video)
        # Matching video + receipt are an idempotent completed archive.
        try:
            verify_receipt(receipt_name)
        except FileNotFoundError:
            _install(dest, receipt_name, lambda stream: stream.write(payload), verify_receipt)


def archive(root, folder, job):
    # Bound a slow mounted volume without starting another worker or upload.
    if not isinstance(root, str) or not root or any(not isinstance(job.get(k), str) for k in ('id', 'video_id', 'kind')):
        return False
    try:
        result = subprocess.run([sys.executable, __file__, root, str(folder), job['id'],
                                 job['video_id'], job['kind']],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=30)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if __name__ == '__main__':
    if len(sys.argv) != 6:
        raise SystemExit(2)
    save_master(*sys.argv[1:])


# Production checkpoints. The coordinator pins a manifest by ID and SHA in
# encrypted state. There is deliberately no mutable "latest" object on Drive.
SYSTEM = """00_System 01_Production 02_Completed 03_Assets 04_Brand 05_References
06_Analytics 07_Backups 08_Experiments 09_Temporary 10_Gold_Standard""".split()
STAGES = """01_Research 02_Script 03_Voice 04_Storyboard 05_Images 06_Layers
07_Motion 08_Audio 09_Render 10_Quality 11_Metadata 12_Analytics""".split()
FILES = {'research.json': 1, 'script.txt': 2, 'script.json': 2, 'audio_manifest.json': 3,
         'narration.mp3': 3, 'clips.json': 4, 'motion.json': 7, 'picture.enc': 7,
         'subs.ass': 7, 'track.json': 8, 'preview.mp4': 9, 'final.mp4': 9,
         'quality.json': 10, 'asset_manifest.json': 10, 'metadata.json': 11,
         'usage.json': 12, 'resume.json': 11}
STAGING = Path('archive-stage')


def mode():
    value = os.getenv('GDRIVE_MODE', 'OFF')
    return value if value in ('SHADOW', 'RECOVERY', 'ACTIVE') else 'OFF'


def section(name):
    if re.fullmatch(r'track\.(mp3|wav|m4a|ogg|flac)', name):
        return 8
    if re.fullmatch(r'a\d+\.mp3', name):
        return 3
    if re.fullmatch(r'[0-9a-f]{64}\.(mp4|png)', name):
        return 6 if name.endswith('.png') else 5
    return FILES.get(name)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def capture(job, result, out):
    """Stage selected bytes before worker cleanup. Never include a dispatch or full result."""
    import art_bridge
    from datetime import datetime, timezone
    stage = result['mode']
    draft = job.get('draft') or {}
    meta = result.get('meta', {})
    STAGING.mkdir(exist_ok=True)
    source = art_bridge.draft_id(job) if draft else None
    if stage == 'voice' and not all((out/name).is_file() for name in ('narration.mp3','audio_manifest.json')):
        raise ValueError('Voice checkpoint incomplete')
    if meta.get('review_mix') and not all((out/name).is_file() for name in ('narration.mp3','preview.mp4')):
        raise ValueError('Mix checkpoint incomplete')
    extra = {'script.json': {k: draft[k] for k in ('scenes', 'script', 'title', 'chapters') if k in draft},
             'metadata.json': {k: draft[k] for k in ('title','description','keywords','tags') if k in draft},
             'research.json': {k: value for k, value in (
                 ('fact_notes', draft.get('fact_notes') or job.get('fact_notes') or meta.get('fact_notes')),
                 ('source_url', (job.get('topic') or {}).get('source_url') or meta.get('source_url'))
             ) if value},
             'quality.json': (job.get('art_receipt') or {}).get('quality'),
             'track.json': meta.get('track')}
    if meta.get('track'):
        import short_audio
        track = short_audio.cleared(Path('music'), meta['track'])
        if track and section('track' + track.suffix.lower()) == 8:
            shutil.copyfile(track, STAGING/('track' + track.suffix.lower()))
    if stage == 'voice' or meta.get('review_mix'):
        receipt = dict(ok=True, mode=stage, job_id=job['id'], draft_id=source)
        if stage == 'render':
            receipt['meta'] = {k: meta[k] for k in ('draft_id','mix_hash','voice_hash','track','voice_only',
                               'review_mix','mix_level','mix_index','track_count') if k in meta}
        extra['resume.json'] = receipt
    if meta.get('video_id'):
        # Reuse the local master's full receipt, identity and hash checks.
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temp:
            save_master(temp, out.resolve(), job['id'], meta['video_id'], job['kind'])
    for path in out.iterdir():
        if section(path.name) and not path.is_symlink() and path.is_file():
            if path.name == 'final.mp4' and not (meta.get('video_id') and (out/'upload_receipt.json').is_file()):
                continue
            shutil.copyfile(path, STAGING/path.name)
    for name, value in extra.items():
        if value:
            (STAGING/name).write_bytes(encode(value))
    index = dict(schema_version=1, job_id=job['id'], revision=job.get('script_revision', 0),
                 kind=job['kind'], stage=stage, source_digest=source, run=os.environ['GITHUB_RUN_ID'],
                 dependencies=dict(draft=source, catalog=(job.get('art_receipt') or {}).get('catalog_sha256'),
                                   voice_run=job.get('voice_artifact_run_id'), mix_run=job.get('mix_run')),
                 renderer_version=os.getenv('GITHUB_SHA'), config_version=digest(Path('config.yaml')),
                 creation_time=datetime.now(timezone.utc).isoformat(),
                 hashes={p.name: digest(p) for p in STAGING.iterdir() if section(p.name)})
    (STAGING/'index.json').write_bytes(encode(index))


def sync(drive, folder, run):
    import mimetypes
    import storage_policy
    index = json.loads((folder/'index.json').read_bytes())
    if (index.get('schema_version') != 1 or str(run) != index['run'] or not str(run).isdecimal()
            or not re.fullmatch('[a-zA-Z0-9_-]{1,64}', index['job_id'])):
        raise ValueError('Checkpoint identity')
    quota = storage_policy.report(drive.quota(), [])
    if quota['free'] == 0:
        from drive_api import DriveError
        raise DriveError('quota')
    production = drive.folder(drive.root, SYSTEM[1])
    job = drive.folder(production, index['job_id'])
    checkpoint = drive.folder(job, 'run-' + str(run))
    # A retry must reproduce the original selection even across quota thresholds.
    previous = drive.find(checkpoint, 'manifest.json')
    restrict = quota['level'] in ('restrict','critical')
    if previous:
        existing_files = json.loads(drive.get(previous))['files']
        restrict = not any(r['filename'] == 'usage.json' for r in existing_files)
    folders = {key: drive.folder(job, key) for key in STAGES}
    hashes = index.pop('hashes')
    clips = json.loads((folder/'clips.json').read_bytes())['clips'] if 'clips.json' in hashes else []
    by_name = {}
    for clip in clips:
        for part in (clip, clip.get('motion') or {}):
            if part.get('file'):
                by_name.setdefault(part['file'], clip)
    rows = []
    reused = 0
    for name, expected in sorted(hashes.items()):
        group = section(name)
        if restrict and name == 'usage.json':
            continue
        if not group:
            raise ValueError('Unexpected asset')
        data = (folder/name).read_bytes()
        if sha(data) != expected:
            raise ValueError('Backup integrity')
        parent = folders[STAGES[group-1]]
        blob = expected + Path(name).suffix
        fid, hit = drive.put_checked(parent, blob, data)
        reused += int(hit)
        retention = {'preview.mp4':'preview', 'final.mp4':'final'}.get(name,
                     'image' if group in (5,6) else 'protected')
        clip = by_name.get(name, {})
        row = dict(index, filename=name, file_id=fid, asset_id=expected, layer_id=expected if group == 6 else None,
                   scene_id=clip.get('shot'), description=clip.get('tags'), style=clip.get('style'),
                   usage_terms=clip.get('license'), sha256=expected, byte_size=len(data), retention_class=retention,
                   mime_type=mimetypes.guess_type(name)[0] or 'application/octet-stream',
                   verification_status='verified', backup_status='staged', source='worker')
        if group == 6:
            row['perceptual_hash'] = storage_policy.dhash(data)
        rows.append(row)
    manifest = encode(dict(index, folders=folders, files=rows, catalog=storage_policy.catalog(rows)))
    mid = drive.put(checkpoint, 'manifest.json', manifest)
    if drive.get(mid) != manifest:
        raise ValueError('Manifest integrity')
    return dict(run=str(run), file_id=mid, sha256=sha(manifest), quota=quota, stage=index['stage'],
                final_bytes=hashes.get('final.mp4') and (folder/'final.mp4').stat().st_size,
                size=sum(r['byte_size'] for r in rows), reused=reused, count=len(rows))


def restore_files(drive, pin, job, run, wanted, target):
    import art_bridge
    raw = drive.get(pin['file_id'])
    if sha(raw) != pin['sha256']:
        raise ValueError('Manifest integrity')
    doc = json.loads(raw)
    if (doc['schema_version'] != 1 or doc['run'] != str(run) or doc['job_id'] != job['id']
            or doc['revision'] != job.get('script_revision', 0) or doc['kind'] != job['kind']
            or doc['source_digest'] != art_bridge.draft_id(job)):
        raise ValueError('Stale checkpoint')
    if run == job.get('mix_run') and (doc['stage'] != 'render'
            or doc['dependencies']['voice_run'] != job.get('voice_artifact_run_id')
            or doc['dependencies']['catalog'] != (job.get('art_receipt') or {}).get('catalog_sha256')):
        raise ValueError('Wrong preview stage')
    if run == job.get('voice_artifact_run_id') and doc['stage'] != 'voice':
        raise ValueError('Wrong audio stage')
    target.mkdir()
    restored = 0
    for row in doc['files']:
        name = row['filename']
        if not section(name) or not wanted(name):
            continue
        data = drive.get(row['file_id'])
        if (row['verification_status'] != 'verified' or len(data) != row['byte_size']
                or sha(data) != row['sha256']):
            raise ValueError('Asset integrity')
        with (target/('result.json' if name == 'resume.json' else name)).open('xb') as f:
            f.write(data)
        restored += 1
    if run in (job.get('voice_artifact_run_id'), job.get('mix_run')):
        needed = 'preview.mp4' if run == job.get('mix_run') else 'audio_manifest.json'
        if not all((target/name).is_file() for name in (needed, 'narration.mp3', 'result.json')):
            raise ValueError('Incomplete resume data')
    return restored


def download(run, target, gh):
    cache = Path('archive-cache')
    if (mode() in ('RECOVERY','ACTIVE') and str(run).isdecimal()
            and (cache/str(run)/'.verified').is_file()):
        shutil.copytree(cache/str(run), target, ignore=shutil.ignore_patterns('.verified'))
    else:
        gh('run', 'download', str(run), '-n', 'worker-output', '-D', str(target), timeout=300)


def remember(state, job, run, status):
    if not status or status.get('run') != str(run):
        return
    pending = state.setdefault('storage_pending', {})
    state['storage_last'] = status
    if status.get('final_bytes'):
        sizes = state.setdefault('storage_sizes', {})
        sizes[job['id']] = status['final_bytes']
        while len(sizes) > 50:
            sizes.pop(next(iter(sizes)))
    if status.get('error'):
        pending[str(run)] = dict(job_id=job['id'], backup=status['backup'], error=status['error'])
    pins = job.setdefault('storage_pins', {})
    for key, pin in status.get('synced', {}).items():
        if pending.get(key, {}).get('job_id') == job['id']:
            pins[key] = {k:pin[k] for k in ('file_id','sha256')}
        pending.pop(key, None)
    if not status.get('error'):
        pending.pop(str(run), None)
        pins[str(run)] = {k:status[k] for k in ('file_id','sha256')}


def summary(state):
    last = state.get('storage_last') or {}
    quota = last.get('quota', {})
    pending = state.get('storage_pending', {})
    reason = last.get('error') or ('OK' if last else 'нет данных')
    sizes = list(state.get('storage_sizes', {}).values())
    warning = ''
    if quota.get('free') is not None and sizes:
        left = quota['free'] * len(sizes) // sum(sizes)
        warning += f'\nМеста примерно на {left} мастер-файлов без исходников.'
    if quota.get('level') in ('restrict','critical'):
        warning += '\nКвота близка к исчерпанию. Проверьте объём перед следующим рендером.'
    if pending:
        warning += '\nРезерв Actions истекает через 48 ч после запуска. Проверьте доступ и квоту.'
        if any(not item['backup'] for item in pending.values()):
            warning += ' Есть материалы без подтверждённой копии!'
    return (f"Drive при последней синхронизации: {reason}. Ожидают: {len(pending)}.\n"
            f"Занято / свободно (байт): {quota.get('usage','?')} / {quota.get('free','?')} "
            f"({quota.get('level','?')}).\nЭтап: {last.get('stage','—')} #{last.get('run','—')}, "
            f"{last.get('size','?')} байт. Восстановлено: {last.get('restored',0)}, "
            f"повторно использовано: {last.get('reused',0)}." + warning)


def disposable(state, run):
    return str(run) not in state.get('storage_pending', {})
