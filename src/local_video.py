"""Opt-in adapter for a read-only, owner-curated directory of MP4 clips."""
from contextlib import contextmanager
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from common import log
from video_providers import VideoAsset
from visual_terms import terms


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
        self._verified = {}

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
                and row.get('style') in (None, 'brand_anime')
                and row.get('orientation') in ('portrait', 'landscape'))

    def search(self, query, orientation, used, excluded, blocked_hashes, *,
               subject=None, style=None, motion=None, bound=False):
        # A verified private manifest binds the exact ID, subject and motion. Tags are for discovery.
        if bound and not (motion and motion.get('asset_id')):
            return None
        requested = terms(query)
        if not bound and not requested:
            return None
        minimum = 0 if bound else min(2, len(requested))
        def fits(row):
            spec = row.get('motion')
            return motion is None or (motion.get('asset_id', row['id']) == row['id']
                                      and isinstance(spec,dict) and spec.get('subject') == motion['subject']
                                      and spec.get('kind') == motion['kind'])
        scored = [(len(requested & terms(row['tags'])), row) for row in self.clips
                  if fits(row) and row['orientation'] == orientation and row['id'] not in self.rejected
                  and row.get('style') == style
                  and (self.name, row['id']) not in excluded | used
                  and row['sha256'] not in blocked_hashes
                  and (bound or not subject or subject & terms(row['tags']))]
        for score, row in sorted(scored, key=lambda pair: (-pair[0], pair[1]['id'])):
            if score < minimum:
                break
            try:
                layer = self._motion(row, motion) if motion is not None else None
                path = self._stage(row, required_duration=motion.get("duration") if motion else None)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.rejected.add(row['id'])
                log('Пропущен локальный клип: файл не прошёл проверку')
                continue
            used.add((self.name, row['id']))
            blocked_hashes.add(row['sha256'])
            return VideoAsset('', self.name, row['id'], row['license'].strip(), path, layer)
        return None

    def _motion(self, row, request):
        spec = row.get('motion')
        if (not isinstance(spec, dict) or spec.get('subject') != request['subject']
                or spec.get('kind') != request['kind'] or spec.get('caption_zone') not in ('top','bottom')):
            raise ValueError('Artwork must explicitly cover this subject and action')
        zone = spec['caption_zone']
        result = dict(kind=request['kind'], cue=request['cue'], zone=zone, subject=request['subject'])
        if request.get('director_version') == 6:
            result['director_version'] = 6
        if 'chapter' in request:
            result['chapter'] = request['chapter']
        if request['kind'] == 'mechanism':
            from motion_director import RIGS
            rig = request['rig']
            from short_visual_standard import INSERTS
            if rig['type'] in INSERTS and request.get('director_version') == 6 and zone == 'bottom':
                return dict(result, rig=rig, box=[.06,.08,.88,.62])
            if rig['type'] in RIGS and zone == 'bottom':
                return dict(result, rig=rig, box=[.06, .12, .88, .58])
            if rig['type'] != 'float_switch' or zone != 'bottom':
                raise ValueError('Unknown mechanism or caption zone')
            return dict(result, rig=rig, box=[.08, .23, .84, .48])
        if request['kind'] == 'hold':
            return result

        def unit(values, length):
            return isinstance(values, list) and len(values) == length and all(
                type(v) in (int,float) and 0 <= v <= 1 for v in values)

        box = spec.get('box')
        if not unit(box, 4):
            raise ValueError('Invalid layer bounds')
        x,y,w,h = box
        if (w < .02 or h < .02 or x+w > 1 or y+h > 1
                or (zone == 'top' and y < .25) or (zone == 'bottom' and y+h > .73)):
            raise ValueError('Layer overlaps the approved caption band')
        if request['kind'] == 'transfer':
            points = spec.get('route')
            if (not isinstance(points,list) or not 2 <= len(points) <= 8
                    or not all(unit(pt,2) and .05 <= pt[0] <= .95
                               and (.25 <= pt[1] if zone == 'top' else pt[1] <= .73) for pt in points)
                    or not x <= points[0][0] <= x+w or not y <= points[0][1] <= y+h
                    or points[0] == points[-1]):
                raise ValueError('Route must originate at its moving layer and avoid captions')
            result['points'] = points
        filename = spec.get('file')
        if not isinstance(filename,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}\.png',filename):
            raise ValueError('Invalid sprite name')
        with _regular_file(self.root,filename,4*1024**2) as stream:
            data = stream.read(4*1024**2+1)
        if hashlib.sha256(data).hexdigest() != spec.get('sha256'):
            raise ValueError('Layer hash mismatch')
        from PIL import Image
        with Image.open(BytesIO(data),formats=('PNG',)) as image:
            if (image.mode != 'RGBA' or getattr(image,'n_frames',1) != 1
                    or not 16 <= min(image.size) <= max(image.size) <= 1024):
                raise ValueError('Invalid transparent layer')
            image.load()
        with tempfile.NamedTemporaryFile(dir=self.workdir,prefix='motion-',suffix='.png',delete=False) as sprite:
            sprite.write(data)
        result.update(file=sprite.name, box=box, reverse=spec.get('reverse') is True,
                      spin=request['kind'] == 'spin' or (request['kind'] == 'transfer' and spec.get('spin') is True))
        return result

    def _stage(self, row, *, required_duration=None):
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
            # Shared mechanism plates still require a fresh hash and per-shot checks.
            info = self._verified.get(row['sha256'])
            if info is None:
                probe = subprocess.run(['ffprobe', '-v', 'error', *DEMUX, '-select_streams', 'v:0',
                                        '-show_entries', 'stream=codec_name,width,height,duration:format=duration',
                                        '-of', 'json', str(path)], capture_output=True, check=True, timeout=6)
                info = json.loads(probe.stdout)
            try:
                video = info['streams'][0]
                width, height = video['width'], video['height']
                duration = float(info['format']['duration'])
                video_duration = float(video['duration']) if required_duration is not None else duration
            except (ValueError, TypeError, KeyError, IndexError) as error:
                raise ValueError('Invalid local MP4 metadata') from error
            if (video.get('codec_name') != 'h264' or type(width) is not int or type(height) is not int
                    or not (180 <= min(width, height) <= max(width, height) <= 4096)
                    or not (0.5 <= duration <= 30)
                    or (height > width) != (row['orientation'] == 'portrait')):
                raise ValueError('Unsupported local MP4')
            if required_duration is not None and (
                    abs(width/height - (9/16 if row['orientation']=='portrait' else 16/9)) >= .015
                    or not 0 < video_duration <= 30 or video_duration + .0334 < required_duration):
                raise ValueError('Layered artwork aspect or duration does not match its beat')
            if row['sha256'] not in self._verified:
                subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', *DEMUX,
                                '-threads', '2', '-i', str(path), '-map', '0:v:0', '-f', 'null', '-'],
                               capture_output=True, check=True, timeout=20)
                self._verified[row['sha256']] = info
            accepted = True
            return path
        finally:
            if not accepted:
                path.unlink(missing_ok=True)
