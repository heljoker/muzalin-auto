"""Offline Reels derivative from a verified private Shorts archive."""
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from final_archive import MAX_RECEIPT, MAX_VIDEO, _directory, _install, _read, digest


def run(*args):
    return subprocess.run(args, capture_output=True, timeout=240, check=True).stdout


def probe(path):
    return json.loads(run('ffprobe', '-v', 'error', '-protocol_whitelist', 'file', '-f', 'mov',
                          '-enable_drefs', '0', '-show_format', '-show_streams', '-of', 'json', str(path)))


def verify_atoms(path):
    def boxes(stream, start, end):
        while start < end:
            stream.seek(start)
            size, tag = struct.unpack('>I4s', stream.read(8))
            header = 8
            if size == 1:
                size, = struct.unpack('>Q', stream.read(8))
                header = 16
            size = size or end - start
            if size < header or start + size > end:
                raise ValueError('Invalid MP4 boxes')
            if tag == b'elst':
                raise ValueError('MP4 edit list is present')
            if tag in (b'moov', b'trak', b'edts'):
                list(boxes(stream, start + header, start + size))
            yield tag
            start += size
    with path.open('rb') as stream:
        top = list(boxes(stream, 0, path.stat().st_size))
    if b'moov' not in top or b'mdat' not in top or top.index(b'moov') > top.index(b'mdat'):
        raise ValueError('MP4 requires front-loaded moov')


def export(archive, stem, output):
    match = re.fullmatch(r'short-([A-Za-z0-9_-]{1,32})-([A-Za-z0-9_-]{11})', stem)
    if not match:
        raise ValueError('Expected the exact Shorts archive basename')
    name = stem + '-reels.mp4'
    with _directory(archive) as src, _directory(output) as dest, TemporaryDirectory() as scratch:
        try:
            os.stat(name, dir_fd=dest, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError('Reels output already exists')
        with _read(src, stem + '.json', MAX_RECEIPT) as record:
            receipt = json.load(record)
        if (not isinstance(receipt, dict) or receipt.get('kind') != 'short'
                or (receipt.get('job_id'), receipt.get('video_id')) != match.groups()):
            raise ValueError('Receipt identity mismatch')
        master, derivative = Path(scratch)/'master.mp4', Path(scratch)/'reels.mp4'
        with _read(src, stem + '.mp4', MAX_VIDEO) as source, master.open('wb') as copy:
            shutil.copyfileobj(source, copy, 1024*1024)
        if digest(master) != receipt.get('sha256'):
            raise ValueError('Master hash mismatch')
        before = probe(master)
        video = next((s for s in before['streams'] if s['codec_type'] == 'video'), {})
        if (video.get('width'), video.get('height')) != (1080, 1920):
            raise ValueError('Expected a 1080×1920 Shorts master')
        run('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-filter_threads', '2',
            '-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0', '-i', str(master),
            '-map', '0:v:0', '-map', '0:a:0', '-map_metadata', '-1', '-map_chapters', '-1',
            '-vf', 'yadif=deint=interlaced,setsar=1,fps=30', '-threads', '4', '-c:v', 'libx264',
            '-preset', 'fast', '-pix_fmt', 'yuv420p', '-flags', '+cgop', '-g', '60',
            '-x264-params', 'open-gop=0', '-maxrate', '20M', '-bufsize', '20M',
            '-c:a', 'aac', '-b:a', '124k', '-ar', '48000', '-ac', '2',
            '-movflags', '+faststart', '-use_editlist', '0', str(derivative))
        after = probe(derivative)
        video, audio = after['streams']
        duration = float(after['format']['duration'])
        if (not 3 <= duration <= 90.1 or abs(duration - float(before['format']['duration'])) > .12
                or derivative.stat().st_size >= 300_000_000
                or (video['codec_name'], video['pix_fmt'], video['field_order']) != ('h264', 'yuv420p', 'progressive')
                or (video['width'], video['height']) != (1080, 1920)
                or Fraction(video['avg_frame_rate']) != 30 or not 0 < int(video['bit_rate']) < 25_000_000
                or abs(float(video['duration']) - float(audio['duration'])) > .12
                or not 0 < int(audio['bit_rate']) <= 128_000
                or (audio['codec_name'], audio['sample_rate'], audio['channels']) != ('aac', '48000', 2)):
            raise ValueError('Reels stream or size verification failed')
        verify_atoms(derivative)
        run('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(derivative),
            '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-')
        expected = digest(derivative)
        def write(target):
            with derivative.open('rb') as data:
                shutil.copyfileobj(data, target)
        def verify(candidate):
            with _read(dest, candidate, 299_999_999) as data:
                if hashlib.file_digest(data, 'sha256').hexdigest() != expected:
                    raise ValueError('Derivative copy mismatch or conflict')
        _install(dest, name, write, verify)
        return name


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit('Usage: export_reels.py ARCHIVE SHORT_BASENAME OUTPUT_DIRECTORY')
    try:
        print(export(*sys.argv[1:]))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, struct.error) as error:
        raise SystemExit(f'Export failed: {error}') from None
