"""Private hand-off. Public Actions receives an opaque request ID and sealed files only."""
import base64
import os
import re
from pathlib import Path
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def snapshot(cfg, mode, request_id, job=None):
    import art_bridge as art
    if not re.fullmatch('[a-f0-9]{32}', request_id):
        raise ValueError('Invalid dispatch ID')
    bridge = art.Bridge(cfg)
    path = '/contents/dispatch/' + request_id + '.json'
    if job is not None:
        body = art.canonical(dict(mode=mode, job=job))
        if len(body) > art.CONTROL_BYTES:
            raise ValueError('Private job exceeds 512 KiB')
        if not bridge._call(path, art.CONTROL_BYTES, method='PUT', payload={
                'message': 'Private worker input', 'content': base64.b64encode(body).decode()}):
            raise art.BridgeError('Duplicate dispatch ID')
    saved = bridge._json(path, limit=art.CONTROL_BYTES, raw=True)
    if (saved.get('mode') != mode or saved['job'].get('dispatch_request_id') != request_id
            or job is not None and saved['job'] != job):
        raise art.BridgeError('Dispatch mismatch')
    if job is None:
        claim = base64.b64encode(art.canonical({'id': request_id})).decode()
        if not bridge._call(path+'.claimed', art.CONTROL_BYTES, method='PUT',
                            payload={'message':'Claim dispatch', 'content':claim}):
            raise art.BridgeError('Dispatch already claimed or unavailable')
    return saved['job']


def cipher(run_id, name):
    if not os.environ.get('ART_BRIDGE_TOKEN','').strip():
        raise ValueError('Missing artifact credential')
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=str(run_id).encode(),
               info=b'muzalin/artifact/v5/' + name.encode()).derive(os.environ['ART_BRIDGE_TOKEN'].encode())
    return Fernet(base64.urlsafe_b64encode(key))


def seal(source, output, run_id):
    output.mkdir()
    for path in source.iterdir():
        if path.is_file() and not path.is_symlink():
            (output / (path.name + '.sealed')).write_bytes(cipher(run_id, path.name).encrypt(path.read_bytes()))


def restore(folder, run_id):
    for path in Path(folder).glob('*.sealed'):
        target = path.with_suffix('')
        target.write_bytes(cipher(run_id, target.name).decrypt(path.read_bytes()))
        path.unlink()


if __name__ == '__main__':
    seal(Path('worker-output'), Path('sealed-output'), os.environ['GITHUB_RUN_ID'])
