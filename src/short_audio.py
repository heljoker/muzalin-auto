"""Offline Shorts preview. Never publishes or modifies the input video."""
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile


def _meter(path):
    result = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-xerror', '-i', str(path),
                             '-vn', '-af', 'loudnorm=print_format=json', '-f', 'null', '-'],
                            capture_output=True, text=True, check=True)
    stats = json.loads(result.stderr[result.stderr.rindex('{'):result.stderr.rindex('}') + 1])
    return float(stats['input_i']), float(stats['input_tp'])


def cleared(catalog, entry):
    track = None
    if entry and isinstance(entry.get('platforms'), dict) and all(isinstance(entry.get(k), str) and entry[k].strip() for k in
                     ('title', 'author', 'source', 'rights', 'attribution', 'file', 'sha256')) and all(
            entry.get('platforms', {}).get(k) is True for k in ('youtube', 'instagram', 'tiktok')):
        candidate = (catalog / entry['file']).resolve()
        if candidate.is_relative_to(catalog.resolve()) and candidate.is_file():
            with candidate.open('rb') as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() == entry['sha256']:
                    track = candidate
    return track


def remix(video, narration, catalog, entry, output, offset_db=-21):
    """Use a reviewed local catalog. Missing rights result in a held voice preview."""
    video, narration, catalog, output = map(Path, (video, narration, catalog, output))
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    if not -24 <= offset_db <= -18:
        raise ValueError('Background level out of preview range')
    level, peak = _meter(narration)
    if not math.isfinite(level) or level < -40 or peak >= 0:
        raise ValueError('Check narration level before mixing')
    duration = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
        'format=duration', '-of', 'csv=p=0', str(video)]))
    if not math.isfinite(duration) or duration < 1:
        raise ValueError('Invalid video duration')
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(video), '-i', str(narration)]
    graph = '[1:a]aresample=48000,apad,atrim=duration=%f[voice]' % duration
    track = cleared(catalog, entry)
    if track:
        music_level, _ = _meter(track)
        if not math.isfinite(music_level):
            raise ValueError('Silent background')
        cmd += ['-stream_loop', '-1', '-i', str(track)]
        graph += (';[voice]asplit=2[speech][key];[2:a]aresample=48000,atrim=duration=%f,'
                  'volume=%fdB,afade=in:d=0.4,afade=out:st=%f:d=0.8[bed];'
                  '[bed][key]sidechaincompress=threshold=0.05:ratio=2:release=350[duck];'
                  '[speech][duck]amix=duration=first:normalize=0[mix]' %
                  (duration, level + offset_db - music_level, duration - .8))
        label = 'mix'
    else:
        label = 'voice'
    graph += ';[%s]alimiter=limit=0.79:level=false:latency=true[a]' % label
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        target = Path(tmp) / 'preview.mp4'
        subprocess.run(cmd + ['-filter_complex', graph, '-map', '0:v:0', '-map', '[a]',
                              '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k', str(target)],
                       check=True, capture_output=True)
        measured, tp = _meter(target)
        if not math.isfinite(measured) or not math.isfinite(tp) or tp > -1:
            raise ValueError('Unsafe output level')
        output.hardlink_to(target)
    return {'track': entry if track else None, 'peak_dbtp': tp, 'hold': True,
            'warning': 'Check rights and claims before release' if track else 'No cleared music. Replace or explicitly approve voice only.'}
