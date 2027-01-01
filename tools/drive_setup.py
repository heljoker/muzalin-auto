"""One-time owner bootstrap. Use a dedicated Desktop client outside the checkout."""
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from drive_api import Drive, DriveError
from final_archive import SYSTEM, sha
from storage_policy import report

REPO = 'heljoker/muzalin-auto'
SCOPE = 'https://www.googleapis.com/auth/drive.file'


def smoke(drive):
    from PIL import Image
    parent = drive.folder(drive.folder(drive.root, '08_Experiments'), 'storage-test-v1')
    png = BytesIO()
    Image.new('RGB', (32,32), '#ff715b').save(png, 'PNG')
    files = {'test.png':png.getvalue(), 'test.json':b'{"v":1}', 'test.bin':bytes(9*1024**2)}
    with tempfile.TemporaryDirectory() as work:
        for name, source in [('test.mp3','anullsrc=r=44100:cl=mono'),
                             ('test.mp4','color=c=black:s=64x64:r=10')]:
            path = Path(work)/name
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',source,'-t','1',str(path)],
                           check=True, env={'PATH':os.environ['PATH']})
            files[name] = path.read_bytes()
    for name, data in files.items():
        key = sha(data) + '-' + name
        fid = drive.put(parent, key, data)
        drive.token = None
        if drive.put(parent, key, data) != fid or sha(drive.get(fid)) != sha(data):
            raise DriveError('integrity')
    quota = report(drive.quota(), [])
    print('Drive smoke OK. Free bytes:', quota['free'])


def setup(path):
    from google_auth_oauthlib.flow import InstalledAppFlow
    if path.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise DriveError('keep OAuth JSON outside repository')
    config = json.loads(path.read_bytes())
    client = config['installed']
    if (client['auth_uri'] != 'https://accounts.google.com/o/oauth2/auth'
            or client['token_uri'] != 'https://oauth2.googleapis.com/token'):
        raise DriveError('client config')
    flow = InstalledAppFlow.from_client_config(config, [SCOPE], autogenerate_code_verifier=True)
    creds = flow.run_local_server(host='127.0.0.1', port=0, authorization_prompt_message='',
                                  access_type='offline', prompt='select_account consent', timeout_seconds=180)
    if not creds.refresh_token or set(creds.granted_scopes or creds.scopes) != {SCOPE}:
        raise DriveError('scope')
    values = dict(GDRIVE_CLIENT_ID=client['client_id'], GDRIVE_CLIENT_SECRET=client['client_secret'],
                  GDRIVE_REFRESH_TOKEN=creds.refresh_token)
    os.environ.update(values)
    drive = Drive(bootstrap=True)
    for name in SYSTEM:
        drive.folder(drive.root, name)
    smoke(drive)
    for key in values:
        os.environ.pop(key)
    for key, value in values.items():
        subprocess.run(['gh','secret','set',key,'-R',REPO],input=value.encode(),check=True)
    subprocess.run(['gh','variable','set','GDRIVE_ROOT_FOLDER_ID','-R',REPO],
                   input=drive.root.encode(),check=True)
    print('Drive configuration saved. Mode unchanged.')


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    try:
        if sys.argv[1:] == ['--smoke']:
            smoke(Drive())
        else:
            setup(Path(sys.argv[1]))
    except DriveError as exc:
        sys.exit('Drive: '+exc.code)
    except Exception:
        sys.exit('Setup failed. Check Desktop OAuth, ffmpeg and gh repository permissions.')
