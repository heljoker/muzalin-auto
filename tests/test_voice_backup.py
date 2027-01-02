import os
import tempfile
from io import BytesIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, Mock
from zipfile import ZipFile

from test_core import common
import private_worker
import voice_backup
from cryptography.fernet import InvalidToken


class VoiceBackup(TestCase):
    def test_expired_artifact_restores_only_verified_voice_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ART_BRIDGE_TOKEN='fixture'):
            root=Path(tmp)
            data=BytesIO()
            with ZipFile(data,'w') as archive:
                for name in ('narration.mp3','audio_manifest.json','result.json','a00.mp3'):
                    archive.writestr(name+'.sealed',private_worker.cipher(17,name).encrypt(b'fixture'))
                archive.writestr('../outside','no')
            bridge=Mock()
            bridge._call.return_value=data.getvalue()
            with patch.object(common,'gh',side_effect=RuntimeError('expired')), \
                 patch.object(voice_backup.art_bridge,'Bridge',return_value=bridge):
                voice_backup.download({'art_bridge_repo':'fixture'},17,root/'voice',common.gh)
                self.assertEqual((root/'voice'/'narration.mp3').read_bytes(),b'fixture')
                self.assertFalse((root/'outside').exists())
                with self.assertRaises(InvalidToken):
                    voice_backup.download({'art_bridge_repo':'fixture'},18,root/'wrong',common.gh)
                self.assertFalse((root/'wrong').exists())
                bridge._call.return_value=None
                with self.assertRaisesRegex(RuntimeError,'expired'):
                    voice_backup.download({'art_bridge_repo':'fixture'},19,root/'absent',common.gh)

    def test_limit_has_explicit_error_and_accepts_exact_boundary(self):
        bridge=Mock()
        with patch.object(voice_backup, 'MAX_BYTES', 8), patch.object(voice_backup, 'PART_BYTES', 4):
            bridge._call.side_effect=[b'1234',b'5678',None]
            self.assertEqual(voice_backup._read_backup(bridge,1),b'12345678')
            bridge._call.side_effect=[b'1234',b'5678',b'9']
            with self.assertRaisesRegex(ValueError,'VOICE_BACKUP_INVALID_SIZE'):
                voice_backup._read_backup(bridge,1)

    def test_never_replace_existing_voice_or_expose_partial_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'old').write_bytes(b'old voice')
            gh=Mock()
            with self.assertRaises(FileExistsError):
                voice_backup.download({},3,root,gh)
            gh.assert_not_called()
            self.assertEqual((root/'old').read_bytes(),b'old voice')
            def partial(*args,**kwargs):
                path=Path(args[args.index('-D')+1])
                path.mkdir()
                (path/'narration.mp3').write_bytes(b'partial')
                raise RuntimeError('interrupted')
            with self.assertRaisesRegex(RuntimeError,'interrupted'):
                voice_backup.download({},3,root/'new',partial)
            self.assertFalse((root/'new').exists())
