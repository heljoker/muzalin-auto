"""Private on-demand screen test. Only hashes cross workflow_dispatch."""
import base64
import json
import os
import re
from pathlib import Path
import tempfile

import art_bridge as art
import common
import subprocess
import cinetic_review
from remotion_preview import preview, validate_sample_catalog


def pending(bridge, ref):
    """Claim each immutable sample once. One corrected sample needs a new revision."""
    key = ref['key']
    request = bridge._json(bridge._path(key,'sample.json'),limit=art.CONTROL_BYTES,raw=True,missing=True)
    if request is None:
        return
    commit = request.get('commit')
    if not art.sha_ok(commit,art.COMMIT) or request.get('request_digest') != ref['digest']:
        raise art.BridgeError('SAMPLE_VERSION_INVALID')
    marker = bridge._path(key,'samples/'+commit+'/started.json')
    if bridge._json(marker,limit=art.CONTROL_BYTES,raw=True,missing=True) is not None:
        return
    if bridge.cancelled(ref):
        return
    if bridge._call(marker,art.CONTROL_BYTES,method='PUT',payload={
            'message':'Claim sample', 'content':base64.b64encode(art.canonical(request)).decode()}):
        common.gh('workflow','run','studio-sample.yml','--ref','main','-f','key='+key,'-f','revision='+commit)


def retry_unstarted(bridge, ref, sample):
    """One replacement dispatch only after the external wait deadline."""
    key, commit = ref['key'], sample['commit']
    root = bridge._path(key, 'samples/' + commit + '/')
    def read(path):
        return bridge._json(path, limit=art.CONTROL_BYTES, raw=True, missing=True)
    if (read(root + 'started.json') != sample or read(root + 'executing.json') is not None
            or read(root + 'redispatched.json') is not None or bridge.cancelled(ref)
            or read(bridge._path(key, 'sample.json')) != sample
            or read(bridge._path(key, 'receipt.json')) is not None):
        return False
    if not bridge._call(root + 'redispatched.json', art.CONTROL_BYTES, method='PUT', payload={
            'message':'Retry unstarted sample','content':base64.b64encode(art.canonical(sample)).decode()}):
        return False
    common.gh('workflow','run','studio-sample.yml','--ref','main','-f','key='+key,'-f','revision='+commit)
    return True


def render_sample(bridge,key,commit,folder):
    if not art.sha_ok(commit,art.COMMIT) or not art.sha_ok(key):
        raise ValueError('SAMPLE_VERSION_INVALID')
    request = bridge.request(key)
    binding = request['binding']
    if art.digest(binding)!=key or bridge.cancelled(binding):
        return
    expected = dict(commit=commit,request_digest=art.digest(request))
    marker = bridge._path(key,'samples/'+commit+'/')
    def live():
        return (not bridge.cancelled(binding) and
                bridge._json(bridge._path(key,'sample.json'),limit=art.CONTROL_BYTES,raw=True)==expected)
    if not live() or bridge._json(marker+'started.json',limit=art.CONTROL_BYTES,raw=True)!=expected:
        return
    # Both the original and a delayed replacement may arrive. Only one can render.
    if not bridge._call(marker+'executing.json',art.CONTROL_BYTES,method='PUT',payload={
            'message':'Begin sample', 'content':base64.b64encode(art.canonical(expected)).decode()}):
        return
    def read(name,limit):
        return bridge._call(bridge._path(key,'sample/'+name),limit,raw=True,ref=commit)
    catalog = json.loads(read('clips.json',art.CONTROL_BYTES))
    shots = validate_sample_catalog(request, catalog)
    (folder/'clips.json').write_bytes(art.canonical(catalog))
    total = 0
    for row in catalog['clips']:
        for entry,suffix in ((row,'.mp4'),(row['motion'],'.png')):
            if suffix=='.png' and entry.get('kind') in ('hold','mechanism'):
                continue
            name=entry['file']
            if not art.NAME.fullmatch(name) or not name.endswith(suffix):
                raise ValueError('SAMPLE_NAME_INVALID')
            if not (folder/name).exists():
                data=read(name, art.MAX_ASSET_BYTES if suffix=='.mp4' else 4*1024**2)
                total+=len(data)
                if total>art.MAX_TOTAL_BYTES:
                    raise ValueError('SAMPLE_SIZE_INVALID')
                (folder/name).write_bytes(data)
    target=folder/'control.mp4'
    preview(request,folder,target)
    if target.stat().st_size>8*1024**2 or not live():
        raise ValueError('SAMPLE_EXPIRED_OR_LARGE')
    fps = request['beats'][0]['fps']
    frames = sum(request['beats'][i]['frames'] for i in shots)
    pts = cinetic_review.cadence(target, fps, frames)
    # Optional review aids. A missing sheet must never discard a valid movie.
    try:
        for name, data in cinetic_review.first_look(target, pts, fps):
            if not live():
                return
            bridge._call(marker+name, art.CONTROL_BYTES, method='PUT', payload={
                'message': 'Private Cinetic first look', 'content': base64.b64encode(data).decode()})
    except (OSError, subprocess.SubprocessError, art.BridgeError):
        print('CINETIC_SHEETS_UNAVAILABLE')
    if not live():
        return
    if bridge._call(marker+'control.mp4',art.CONTROL_BYTES,method='PUT',payload={
            'message':'Private screen test', 'content':base64.b64encode(target.read_bytes()).decode()}):
        try:
            bridge.notify('layers',key,commit)
        except art.BridgeError:
            # The MP4 is durable. A lost signal is recoverable and is not a failed render.
            print('SAMPLE_NOTIFICATION_DEFERRED')


def diagnostic(error):
    # Allowlisted machine-readable causes only. Never persist URLs, credentials or response bodies.
    detail = {'error': type(error).__name__}
    match = re.fullmatch(r'((?:SAMPLE|CATALOG)_[A-Z_]{1,60})(?:: shot ([0-9]{1,4})(?:; [^\n]+)?)?', str(error))
    if match:
        detail['code'] = match[1]
        if match[2]:
            detail['shot'] = int(match[2])
    if isinstance(error, KeyError) and error.args and error.args[0] in ('file','sha256','motion','subject','clips','shot'):
        detail['field'] = error.args[0]
    return detail


if __name__=='__main__':
    bridge=art.Bridge(common.load_config())
    key,commit=os.environ['SAMPLE_KEY'],os.environ['SAMPLE_REVISION']
    try:
        with tempfile.TemporaryDirectory() as folder:
            render_sample(bridge,key,commit,Path(folder))
    except Exception as error:
        if art.sha_ok(key,art.SHA) and art.sha_ok(commit,art.COMMIT):
            bridge._call(bridge._path(key,'samples/'+commit+'/failed.json'),art.CONTROL_BYTES,
                         method='PUT',payload={'message':'Screen test failed',
                         'content':base64.b64encode(art.canonical(diagnostic(error))).decode()})
            bridge.notify('layers',key,commit)
        raise SystemExit('Screen test failed: '+json.dumps(diagnostic(error))) from None
