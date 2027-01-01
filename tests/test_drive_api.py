import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import drive_api as api

ROOT = dict(name='muzalinAI', id='abc', shared=False, trashed=False,
            ownedByMe=True, mimeType=api.FOLDER)


def reply(status=200, payload=None, headers=None, content=b''):
    return Mock(status_code=status, headers=headers or {}, content=content, json=lambda: payload)


class TestDrive(unittest.TestCase):
    def setUp(self):
        env = {f'GDRIVE_{key}': 'marker' for key in ('CLIENT_ID','CLIENT_SECRET','REFRESH_TOKEN')}
        self.enterContext(patch.dict(os.environ, dict(env, GDRIVE_ROOT_FOLDER_ID='abc')))
        self.http = self.enterContext(patch.object(api.requests, 'request'))
        self.sleep = self.enterContext(patch.object(api.time, 'sleep'))
        self.http.side_effect = [reply(payload={'access_token':'marker'}), reply(payload=ROOT)]
        self.drive = api.Drive()

    def test_config(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(api.DriveError, 'config'):
            api.Drive()

    def test_retries_and_refresh(self):
        self.http.side_effect = [reply(401), reply(payload={'access_token':'next'}),
                                 reply(429, headers={'Retry-After':'4'}), reply(503),
                                 reply(payload={'storageQuota':{'usage':'123'}})]
        self.assertEqual(self.drive.quota(), {'usage':'123'})
        self.assertEqual(self.drive.token, 'next')
        self.assertEqual(self.sleep.call_args_list[0].args, (4,))

    def test_errors(self):
        for responses, code in (([reply(401), reply(400)], 'revoked'), ([reply(403)], 'permission'),
                                ([reply(403, content=b'storageQuotaExceeded')], 'quota'),
                                ([reply(404)], 'missing'), ([reply(500)] * 5, 'transient'),
                                ([reply(payload=dict(ROOT, shared=True))], 'permission')):
            self.drive.token = "marker"
            self.http.side_effect = responses
            with self.assertRaises(api.DriveError) as caught:
                self.drive.metadata('abc')
            self.assertEqual(str(caught.exception), code)

    def test_folder(self):
        existing = reply(payload={'files':[ROOT]})
        self.http.side_effect = [reply(payload={'files':[]}), reply(payload={'ids':['abc']}),
                                 reply(), reply(payload=ROOT), existing, existing]
        for _ in range(2):
            self.assertEqual(self.drive.folder('root', 'muzalinAI'), 'abc')

    def test_duplicate_and_integrity(self):
        item = dict(ROOT, mimeType='video/mp4', sha256Checksum=api.hashlib.sha256(b'a').hexdigest(), size='1')
        self.http.side_effect = [reply(payload={'files':[item]}), reply(payload=item), reply(content=b'b')]
        self.assertEqual(self.drive.put('abc', 'a', b'a'), 'abc')
        with self.assertRaisesRegex(api.DriveError, 'integrity'):
            self.drive.get('abc')

    def test_disconnect(self):
        self.http.side_effect = [reply(headers={'Location':api.UPLOAD+'?upload_id=marker'}),
                                 api.requests.ConnectionError('marker'),
                                 reply(308, headers={'Range':'bytes=0-262143'}), reply()]
        self.drive._upload({}, b'a' * (6 * 1024**2))
        self.assertEqual(self.http.call_args.kwargs['headers']['Content-Range'], 'bytes 262144-6291455/6291456')

    def test_no_session_leak(self):
        self.http.side_effect = [reply(headers={'Location':'https://example.org/marker'})]
        with self.assertRaises(api.DriveError) as caught:
            self.drive._upload({}, b'x')
        self.assertEqual(str(caught.exception), 'permanent')
