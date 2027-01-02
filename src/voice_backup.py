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


def download(cfg, run_id, target):
    if type(run_id) is not int or run_id < 1:
        raise ValueError('Invalid voice run')
    try:
        common.gh('run', 'download', str(run_id), '-n', 'worker-output', '-D', str(target), timeout=300)
    except RuntimeError as original:
        if not cfg.get('art_bridge_repo'):
            raise
        bridge = art_bridge.Bridge(cfg)
        # Read a bounded number of 360000-byte parts. A missing branch means no backup.
        data = bytearray()
        for i in range(96):
            piece = bridge._call(f'/contents/voice/{run_id}/part{i:02}', 360000, raw=True, missing=True,
                                 ref=f'backup/sealed-voice-{run_id}')
            if not piece:
                if i == 0:
                    raise original
                break
            data.extend(piece)
            if len(piece) < 360000:
                break
        with TemporaryDirectory(dir=target.parent) as tmp:
            root = Path(tmp)
            unpack(data, root, run_id)
            if target.exists():
                # Never combine an interrupted download with the fallback.
                import shutil
                shutil.rmtree(target)
            root.rename(target)
        common.log('Voice restored from sealed backup', run_id)
