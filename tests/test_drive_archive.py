from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

from test_core import common
import drive_archive


class Archive(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/'result.json.sealed').write_bytes(b'sealed')
        self.files=Mock()
        self.folder=dict(shared=False,trashed=False,mimeType='application/vnd.google-apps.folder',
                         capabilities=dict(canAddChildren=True))
        self.files.get.return_value.execute.return_value=self.folder
        self.files.list.return_value.execute.return_value={'files':[]}

    def upload(self):
        def media(path,**kwargs):
            with ZipFile(path) as archive:
                self.assertEqual(archive.namelist(),['result.json.sealed'])
            data=Path(path).read_bytes()
            self.files.create.return_value.execute.return_value=dict(
                sha256Checksum=sha256(data).hexdigest(),shared=False,size=str(len(data)))
            return 'test'
        drive_archive.archive(self.files,'fixture-folder',self.root,'123',media)

    def test_roundtrip_and_retry_without_duplicate(self):
        self.upload()
        self.files.list.return_value.execute.return_value={'files':[self.files.create.return_value.execute.return_value]}
        self.upload()
        self.files.create.assert_called_once()

    def test_refuse_shared_plaintext_and_mismatch(self):
        self.folder['shared']=True
        with self.assertRaises(ValueError):
            self.upload()
        self.folder['shared']=False
        self.files.list.return_value.execute.return_value={'files':[{'sha256Checksum':'wrong'}]}
        with self.assertRaisesRegex(ValueError,'verification'):
            self.upload()
        (self.root/'plain').write_bytes(b'no')
        with self.assertRaisesRegex(ValueError,'member'):
            self.upload()
        self.files.create.assert_not_called()
