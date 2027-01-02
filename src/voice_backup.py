"""Read-only rescue of encrypted voice artifacts from isolated private backup branches."""
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import art_bridge
import common
import private_worker


def unpack(data, folder, run_id):
    # No extraction of supplied paths. Fernet authenticates each name and run ID.
    required = {'result.json.sealed', 'audio_manifest.json.sealed', 'narration.mp3.sealed'}
    with ZipFile(BytesIO(data)) as archive:
        files = archive.infolist()
        if (len(files) > 160 or len(files) != len(set(archive.namelist()))
                or not required.issubset(archive.namelist())
                or sum(item.file_size for item in files) > 64 * 1024**2):
            raise ValueError('VOICE_BACKUP_INVALID')
        for item in files:
            if item.filename in required or re.fullmatch(r'a[0-9]{2,3}\.mp3\.sealed', item.filename):
                (folder / item.filename).write_bytes(archive.read(item))
        private_worker.restore(folder, run_id)


PART_BYTES = 360000
MAX_BYTES = 64 * 1024**2


def _read_backup(bridge, run_id):
    data = bytearray()
    for i in range(MAX_BYTES // PART_BYTES + 1):
        piece = bridge._call(f'/contents/voice/{run_id}/part{i:02}', PART_BYTES, raw=True, missing=True,
                             ref=f'backup/sealed-voice-{run_id}')
        if piece is None:
            break
        if not piece or len(data) + len(piece) > MAX_BYTES:
            raise ValueError('VOICE_BACKUP_INVALID_SIZE')
        data.extend(piece)
        if len(piece) < PART_BYTES:
            break
    return data


def download(cfg, run_id, target, gh):
    if type(run_id) is not int or run_id < 1:
        raise ValueError('Invalid voice run')
    if target.exists() or target.is_symlink():
        raise FileExistsError('Voice download requires a fresh staging directory')
    # Stage both attempts independently. A failed transfer cannot replace existing audio.
    with TemporaryDirectory(dir=target.parent) as tmp:
        source = Path(tmp) / 'actions'
        try:
            gh('run', 'download', str(run_id), '-n', 'worker-output', '-D', str(source), timeout=300)
        except RuntimeError:
            if not cfg.get('art_bridge_repo'):
                raise
            data = _read_backup(art_bridge.Bridge(cfg), run_id)
            if not data:
                raise
            source = Path(tmp) / 'backup'
            source.mkdir()
            unpack(data, source, run_id)
            common.log('Voice restored from sealed backup', run_id)
        source.rename(target)
