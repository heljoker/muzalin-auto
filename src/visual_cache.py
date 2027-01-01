"""Authenticated pre-caption picture in the existing two-day worker artifact."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import art_bridge
import common
import remotion_visual

NAME = 'picture.enc'
MAX_BYTES = 256 * 1024**2


def _cipher(context):
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=context,
               info=b'muzalin/silent-picture/v1').derive(os.environ['ART_BRIDGE_TOKEN'].encode())
    return AESGCM(key)


def _read(run_id, cipher, context):
    if type(run_id) is not int or run_id <= 0:
        return [], b''
    try:
        with TemporaryDirectory() as temp:
            import final_archive
            path = Path('archive-cache') / str(run_id) / NAME
            if (final_archive.mode() not in ('RECOVERY','ACTIVE') or not path.is_file()
                    or not (path.parent/'.verified').exists()):
                common.gh('run', 'download', str(run_id), '-n', 'worker-output', '-D', temp, timeout=300)
                path = Path(temp) / NAME
            if not 28 < path.stat().st_size <= MAX_BYTES:
                return [], b''
            data = path.read_bytes()
            header, picture = cipher.decrypt(data[:12], data[12:], context).split(b'\n', 1)
            return json.loads(header), picture
    except (OSError, InvalidTag, RuntimeError, ValueError):
        common.log('Кэш изображения недоступен. Повторный рендер из утверждённых слоёв.')
        return [], b''


def _save(folder, cipher, context, metadata, data):
    nonce = os.urandom(12)
    plain = art_bridge.canonical(metadata) + b'\n' + data
    (folder / NAME).write_bytes(nonce + cipher.encrypt(nonce, plain, context))


def render(folder, clips, counts, width, height, fps, technical, motions, fingerprints, cache):
    from build import run
    # Invalidate the picture on renderer changes. Captions and sound do not affect it.
    version = [art_bridge.file_digest(path) for path in (Path(remotion_visual.__file__),
               remotion_visual.PROJECT / 'index.jsx', remotion_visual.PROJECT / 'FloatSwitch.jsx',
               remotion_visual.PROJECT / 'Mechanisms.jsx', remotion_visual.PROJECT / 'package-lock.json')]
    context = art_bridge.canonical([cache['binding'], version, counts, width, height, fps])
    cipher = _cipher(context)
    keys = []
    for i, layer in enumerate(motions):
        meta = dict(layer)
        if 'file' in meta:
            meta['file'] = art_bridge.file_digest(Path(meta['file']))
        keys.append(art_bridge.digest([fingerprints[i], technical[i], meta]))
    if any('chapter' in m for m in motions):
        context += b'/chapters'
        cipher = _cipher(context)
        entries, picture = _read(cache.get('run'), cipher, context)
        parts, offset, hits = {}, 0, set()
        for key, size in entries:
            parts[key] = picture[offset:offset+size]
            offset += size
        del picture
        pending = {}
        try:
            remotion_visual.render(folder, clips, counts, width, height, fps, technical,
                                   motions=motions, checkpoint=(keys, parts, pending, hits, MAX_BYTES-65536))
        finally:
            # Keep completed chapters even when Chromium fails on a later one.
            if pending:
                _save(folder, cipher, context, [(k,len(v)) for k,v in pending.items()],
                      b''.join(pending.values()))
        common.increment_usage('remotion_shots_reused', len(hits))
        common.increment_usage('remotion_shots_rendered', len(keys)-len(hits))
        return hits
    previous, picture = _read(cache.get('run'), cipher, context)
    hits = {i for i,key in enumerate(keys) if len(previous)==len(keys) and previous[i]==key}
    if hits:
        (folder / 'silent.mp4').write_bytes(picture)
    del picture
    changed = [i for i in range(len(counts)) if i not in hits]
    silent = folder / 'silent.mp4'
    if changed:
        if hits:
            silent.replace(folder / 'previous.mp4')
        remotion_visual.render(folder, {n: clips[i] for n, i in enumerate(changed)},
                               [counts[i] for i in changed], width, height, fps,
                               [technical[i] for i in changed], motions=[motions[i] for i in changed])
        if hits:
            # Patch only the changed ranges. Remotion renders them in one batch.
            silent.replace(folder / 'changes.mp4')
            filters, inputs = [], []
            start = offset = stop = 0
            for i in range(len(counts)):
                stop += counts[i]
                if i+1 == len(counts) or (i in hits) != (i+1 in hits):
                    source = 0 if i in hits else 1
                    first = start if not source else offset
                    end = first + stop - start
                    name = f'[s{len(inputs)}]'
                    filters.append(f'[{source}:v]trim=start_frame={first}:end_frame={end},setpts=PTS-STARTPTS{name}')
                    inputs.append(name)
                    if source:
                        offset = end
                    start = stop
            filters.append(''.join(inputs) + f'concat=n={len(inputs)}:v=1:a=0,setpts=N/({fps}*TB)[v]')
            run(['ffmpeg', '-y', '-i', 'previous.mp4', '-i', 'changes.mp4',
                 '-filter_complex', ';'.join(filters), '-map', '[v]', '-r', str(fps), '-an', '-c:v', 'libx264',
                 '-crf', '15', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', 'silent.mp4'], folder)
    if silent.stat().st_size + 65536 <= MAX_BYTES:
        _save(folder, cipher, context, keys, silent.read_bytes())
    common.increment_usage('remotion_shots_reused', len(hits))
    common.increment_usage('remotion_shots_rendered', len(changed))
    return hits
