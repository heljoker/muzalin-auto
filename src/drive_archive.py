"""Optional encrypted checkpoint copy. Runs after the regular Actions artifact upload."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

SCOPE = 'https://www.googleapis.com/auth/drive.file'


def package(source, target):
    entries = sorted(source.iterdir())
    if not any(path.name == 'result.json.sealed' for path in entries):
        raise ValueError('Missing sealed receipt')
    with ZipFile(target, 'x', compression=ZIP_DEFLATED) as archive:
        for path in entries:
            if (not path.is_file() or path.is_symlink() or not path.name.endswith('.sealed')
                    or not path.stat().st_size):
                raise ValueError('Unexpected archive member')
            archive.write(path, path.name)
    with target.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def archive(files, directory, source, run_id, media):
    if not re.fullmatch('[a-zA-Z0-9_-]{10,150}', directory) or not re.fullmatch('[0-9]{1,24}',run_id):
        raise ValueError('Invalid destination')
    folder = files.get(fileId=directory, fields='mimeType,shared,trashed,capabilities(canAddChildren)').execute()
    if (folder.get('mimeType') != 'application/vnd.google-apps.folder' or folder.get('shared') is not False
            or folder.get('trashed') is not False or not folder.get('capabilities',{}).get('canAddChildren')):
        raise ValueError('Private writable folder required')
    with TemporaryDirectory() as tmp:
        name = f'muzalin-{run_id}.sealed.zip'
        target = Path(tmp)/name
        digest = package(source, target)
        fields = 'id,sha256Checksum,size,shared'
        existing = files.list(q=f"'{directory}' in parents and name='{name}' and trashed=false",
                              fields='files(' + fields + '),nextPageToken',pageSize=2).execute()
        rows = existing.get('files',[])
        if len(rows) > 1 or existing.get('nextPageToken'):
            raise ValueError('Duplicate checkpoint')
        result = rows[0] if rows else files.create(
            body=dict(name=name,parents=[directory]),fields=fields,
            media_body=media(str(target),mimetype='application/zip',resumable=True)).execute()
        if (result.get('sha256Checksum') != digest or result.get('shared') is not False
                or str(result.get('size')) != str(target.stat().st_size)):
            raise ValueError('Archive verification failed')


def main():
    raw = os.getenv('DRIVE_ARCHIVE_OAUTH')
    folder = os.getenv('DRIVE_ARCHIVE_FOLDER')
    if not raw and not folder:
        print('DRIVE_ARCHIVE_DISABLED')
        return
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    credentials = Credentials.from_authorized_user_info(json.loads(raw), scopes=[SCOPE])
    drive = build('drive','v3',credentials=credentials,cache_discovery=False)
    archive(drive.files(), folder, Path('sealed-output'), os.environ['GITHUB_RUN_ID'], MediaFileUpload)
    print('DRIVE_ARCHIVE_VERIFIED')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Never log OAuth details, folder IDs, file names or API response bodies.
        raise SystemExit('Drive archive failed: ' + type(error).__name__) from None
