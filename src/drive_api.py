"""Private My Drive, immutable blobs. Callers serialize writers outside Drive."""
import hashlib
import mimetypes
import os
import random
import re
import time
from email.utils import parsedate_to_datetime

import requests

API = 'https://www.googleapis.com/drive/v3'
UPLOAD = 'https://www.googleapis.com/upload/drive/v3/files'
TOKEN = 'https://oauth2.googleapis.com/token'
FOLDER = 'application/vnd.google-apps.folder'
FIELDS = 'id,name,mimeType,shared,ownedByMe,trashed,size,sha256Checksum'
CHUNK = 8 * 1024**2


class DriveError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _id(value):
    if not isinstance(value, str) or not re.fullmatch('[A-Za-z0-9_-]+', value):
        raise DriveError('config')
    return value


def _json(response):
    try:
        value = response.json()
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    raise DriveError('permanent')


def _delay(response, attempt):
    retry = response.headers.get('Retry-After', '') if response is not None else ''
    try:
        delay = int(retry) if retry.isdecimal() else parsedate_to_datetime(retry).timestamp() - time.time()
    except (ValueError, TypeError, OverflowError):
        delay = 0
    if delay > 60:
        raise DriveError('transient')
    time.sleep(max(delay, 2 ** attempt + random.random()))


def _private(item):
    if (item.get('ownedByMe') is not True or item.get('shared') is not False
            or item.get('trashed') is not False):
        raise DriveError('permission')
    return _id(item.get('id'))


class Drive:
    def __init__(self, *, bootstrap=False):
        self.token = None
        self.credentials = {key: os.getenv('GDRIVE_' + key.upper())
                            for key in ('client_id', 'client_secret', 'refresh_token')}
        root = os.getenv('GDRIVE_ROOT_FOLDER_ID')
        if not all(self.credentials.values()) or not (root or bootstrap) or root == 'root':
            raise DriveError('config')
        self.root = root or self.folder('root', 'muzalinAI')
        meta = self.metadata(self.root)
        if meta.get('name') != 'muzalinAI' or meta.get('mimeType') != FOLDER:
            raise DriveError('config')

    def _refresh(self):
        result = self._request('POST', TOKEN, data=dict(self.credentials, grant_type='refresh_token'))
        self.token = _json(result).get('access_token')
        if not self.token:
            raise DriveError('revoked')

    def _request(self, method, url, *, probe=False, **kwargs):
        refresh = False
        for attempt in range(5):
            headers = dict(kwargs.get('headers', {}))
            if url != TOKEN:
                if not self.token:
                    self._refresh()
                headers['Authorization'] = 'Bearer ' + self.token
            try:
                response = requests.request(method, url, timeout=(5, 45), allow_redirects=False,
                                            **dict(kwargs, headers=headers))
            except requests.RequestException:
                response = None
            if response is not None:
                status = response.status_code
                if status in (200, 201) or status == 308 and method == 'PUT':
                    return response
                if status == 401 and url != TOKEN and not refresh:
                    self.token = None
                    refresh = True
                    continue
                if status == 401 or url == TOKEN and status in (400, 403):
                    raise DriveError('revoked')
                if status == 403:
                    if b'storageQuotaExceeded' in response.content:
                        raise DriveError('quota')
                    if not any(reason in response.content for reason in
                               (b'rateLimitExceeded', b'userRateLimitExceeded')):
                        raise DriveError('permission')
                elif status not in (408, 429) and status < 500:
                    raise DriveError({404: 'missing', 409: 'conflict'}.get(status, 'permanent'))
            if attempt < 4:
                _delay(response, attempt)
            if probe:
                break
        raise DriveError('transient')

    def quota(self):
        return _json(self._request('GET', API + '/about', params={'fields': 'storageQuota'}))['storageQuota']

    def metadata(self, file_id):
        item = _json(self._request('GET', API + '/files/' + _id(file_id), params={'fields': FIELDS}))
        if _private(item) != file_id:
            raise DriveError('integrity')
        return item

    def get(self, file_id):
        item = self.metadata(file_id)
        data = self._request('GET', API + '/files/' + file_id, params={'alt': 'media'}).content
        self._verify(item, data)
        return data

    @staticmethod
    def _verify(item, data):
        if (item.get('size') != str(len(data))
                or item.get('sha256Checksum') != hashlib.sha256(data).hexdigest()):
            raise DriveError('integrity')

    def _lookup(self, parent, name):
        escaped = name.replace('\\', '\\\\').replace("'", "\\'")
        params = dict(q=f"'{_id(parent)}' in parents and name='{escaped}' and trashed=false",
                      fields=f'nextPageToken,incompleteSearch,files({FIELDS})', spaces='drive')
        found = None
        while True:
            result = _json(self._request('GET', API + '/files', params=params))
            if result.get('incompleteSearch'):
                raise DriveError('transient')
            for item in result['files']:
                _private(item)
                if found:
                    raise DriveError('conflict')
                found = item
            if not result.get('nextPageToken'):
                return found
            params['pageToken'] = result['nextPageToken']

    def find(self, parent, name):
        item = self._lookup(parent, name)
        return item['id'] if item else None

    def folder(self, parent, name):
        return self._ensure(parent, name, None)[0]

    def put(self, parent, name, data):
        return self.put_checked(parent, name, data)[0]

    def put_checked(self, parent, name, data):
        return self._ensure(parent, name, data)

    def _ensure(self, parent, name, data):
        item = self._lookup(parent, name)
        reused = item is not None
        if not item:
            ids = _json(self._request('GET', API + '/files/generateIds', params={'count': 1}))
            file_id = _id(ids['ids'][0])
            body = dict(id=file_id, parents=[parent], name=name)
            try:
                if data is None:
                    self._request('POST', API + '/files', json=dict(body, mimeType=FOLDER))
                else:
                    body['mimeType'] = mimetypes.guess_type(name)[0] or 'application/octet-stream'
                    self._upload(body, data)
            except DriveError as exc:
                if exc.code not in ('conflict', 'missing', 'transient'):
                    raise
                # A lost final response is safe to reconcile only by our preallocated ID.
                try:
                    self.metadata(file_id)
                except DriveError:
                    raise exc
            item = self.metadata(file_id)
            if self.find(parent, name) != file_id:
                raise DriveError('conflict')
        if (item.get('mimeType') == FOLDER) != (data is None):
            raise DriveError('conflict')
        if data is not None:
            self._verify(item, data)
        return item['id'], reused

    def _upload(self, body, data):
        total = len(data)
        start = self._request('POST', UPLOAD, params={'uploadType': 'resumable'},
                              headers={'X-Upload-Content-Length': str(total)}, json=body)
        location = start.headers.get('Location', '')
        if not location.startswith(UPLOAD + '?'):
            raise DriveError('permanent')
        offset = stalls = 0
        while stalls < 5:
            end = min(offset + CHUNK, total)
            headers = {'Content-Range': f'bytes {offset}-{end - 1}/{total}'} if total else {}
            try:
                response = self._request('PUT', location, data=data[offset:end], headers=headers, probe=True)
            except DriveError as exc:
                if exc.code != 'transient':
                    raise
                response = self._request('PUT', location, data=b'',
                                         headers={'Content-Range': f'bytes */{total}'})
            if response.status_code != 308:
                return
            match = re.fullmatch(r'bytes=0-(\d+)', response.headers.get('Range', ''))
            saved = int(match[1]) + 1 if match else 0
            if not offset <= saved <= end or saved == total:
                raise DriveError('integrity')
            stalls = stalls + 1 if saved == offset else 0
            offset = saved
        raise DriveError('transient')
