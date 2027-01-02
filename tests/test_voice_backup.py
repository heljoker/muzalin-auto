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
