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
