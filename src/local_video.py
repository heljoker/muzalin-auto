"""Opt-in adapter for a read-only, owner-curated directory of MP4 clips."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from common import log
from video_providers import VideoAsset
from visual_terms import matches_subject_phrase, terms


MAX_CLIP_BYTES = 32 * 1024**2
MAX_CATALOG_BYTES = 512 * 1024
DEMUX = ('-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0')


@contextmanager
def _regular_file(root, name, limit):
    """Open one basename relative to the configured directory, without following links."""
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
                raise ValueError('Invalid local media size or type')
            yield stream
    finally:
        os.close(directory)


class LocalVideoLibrary:
    name = 'local_library'

    @classmethod
    def from_config(cls, cfg, workdir):
        sources = cfg.get('video_sources')
        root = sources.get('local_library_root') if isinstance(sources, dict) else None
        if root in (None, ''):
            return None
        if not isinstance(root, str) or not Path(root).is_absolute():
            log('Локальная библиотека недоступна: нужен абсолютный путь')
            return None
        try:
            return cls(Path(root), workdir)
        except (OSError, ValueError, AttributeError):
            log('Локальная библиотека недоступна: каталог отсутствует или повреждён')
            return None

    def __init__(self, root, workdir):
        self.root = root
        self.workdir = workdir
        with _regular_file(root, 'clips.json', MAX_CATALOG_BYTES) as stream:
            catalog = json.loads(stream.read(MAX_CATALOG_BYTES + 1))
        if not isinstance(catalog, dict) or catalog.get('version') != 1 or not isinstance(catalog.get('clips'), list):
            raise ValueError('Invalid local media catalog')
        self.clips = [row for row in catalog['clips'] if self._valid(row)]
        counts = {}
        for row in self.clips:
            counts[row['id']] = counts.get(row['id'], 0) + 1
        self.clips = [row for row in self.clips if counts[row['id']] == 1]
        self.rejected = set()

    @staticmethod
    def _valid(row):
        return (isinstance(row, dict) and row.get('approved') is True
                and row.get('rights') in ('original', 'permission_no_attribution')
                and isinstance(row.get('creator'), str) and 0 < len(row['creator'].strip()) <= 120
                and isinstance(row.get('license'), str) and 0 < len(row['license'].strip()) <= 120
                and isinstance(row.get('id'), str) and re.fullmatch(r'[A-Za-z0-9._-]{1,64}', row['id'])
                and isinstance(row.get('file'), str) and re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}\.mp4', row['file'])
                and isinstance(row.get('sha256'), str) and re.fullmatch(r'[a-f0-9]{64}', row['sha256'])
                and isinstance(row.get('tags'), str) and 0 < len(row['tags']) <= 300 and terms(row['tags'])
                and row.get('orientation') in ('portrait', 'landscape'))

    def search(self, query, orientation, used, excluded, blocked_hashes, *, subject=None, subject_phrase=None):
        requested = terms(query)
        if not requested:
            return None
        minimum = min(2, len(requested))
        scored = [(len(requested & terms(row['tags'])), row) for row in self.clips
                  if row['orientation'] == orientation and row['id'] not in self.rejected
                  and (self.name, row['id']) not in excluded | used
                  and row['sha256'] not in blocked_hashes
                  and (not subject or subject & terms(row['tags']))
                  and (not subject_phrase or matches_subject_phrase(subject_phrase, row['tags']))]
        for score, row in sorted(scored, key=lambda pair: (-pair[0], pair[1]['id'])):
            if not subject_phrase and score < minimum:
                break
            try:
                path = self._stage(row)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.rejected.add(row['id'])
                log('Пропущен локальный клип: файл не прошёл проверку')
                continue
            used.add((self.name, row['id']))
            blocked_hashes.add(row['sha256'])
            return VideoAsset('', self.name, row['id'], row['license'].strip(), path)
        return None

    def _stage(self, row):
        with tempfile.NamedTemporaryFile(dir=self.workdir, prefix='local-clip-', suffix='.mp4', delete=False) as output:
            path = Path(output.name)
        accepted = False
        try:
            with _regular_file(self.root, row['file'], MAX_CLIP_BYTES) as source, path.open('wb') as output:
                remaining = MAX_CLIP_BYTES + 1
                digest = hashlib.sha256()
                while remaining:
                    block = source.read(min(1024 * 1024, remaining))
                    if not block:
                        break
                    remaining -= len(block)
                    digest.update(block)
                    output.write(block)
                if not remaining or digest.hexdigest() != row['sha256']:
                    raise ValueError('Local clip hash mismatch')
            probe = subprocess.run(['ffprobe', '-v', 'error', *DEMUX, '-select_streams', 'v:0',
                                    '-show_entries', 'stream=codec_name,width,height:format=duration',
                                    '-of', 'json', str(path)], capture_output=True, check=True, timeout=6)
            info = json.loads(probe.stdout)
            try:
                video = info['streams'][0]
                width, height = video['width'], video['height']
                duration = float(info['format']['duration'])
            except (ValueError, TypeError, KeyError, IndexError) as error:
                raise ValueError('Invalid local MP4 metadata') from error
            if (video.get('codec_name') != 'h264' or type(width) is not int or type(height) is not int
                    or not (180 <= min(width, height) <= max(width, height) <= 4096)
                    or not (0.5 <= duration <= 30)
                    or (height > width) != (row['orientation'] == 'portrait')):
                raise ValueError('Unsupported local MP4')
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', *DEMUX,
                            '-threads', '2', '-i', str(path), '-map', '0:v:0', '-f', 'null', '-'],
                           capture_output=True, check=True, timeout=20)
            accepted = True
            return path
        finally:
            if not accepted:
                path.unlink(missing_ok=True)
