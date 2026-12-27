import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_core import Fernet, common


class GitPersistence(unittest.TestCase):
    def test_committed_snapshot_retries_after_push_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            origin, work = root / 'origin.git', root / 'work'
            work.mkdir()

            def git(*args):
                return subprocess.check_output(['git', *args], cwd=work, text=True,
                                               stderr=subprocess.DEVNULL).strip()

            git('init', '--bare', '-b', 'main', str(origin))
            git('init', '-b', 'main')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('commit', '--allow-empty', '-m', 'fixture')
            git('remote', 'add', 'origin', str(origin))
            git('push', '-u', 'origin', 'main')
            initial = git('rev-parse', 'HEAD')
            # Fetch still works. A write to this missing local repository fails.
            git('remote', 'set-url', '--push', 'origin', str(root / 'missing.git'))
            state = work / 'state.json'
            state.write_text('{"topic_request":{"id":"fixture"}}')
            snapshot = work / 'state.enc'
            with patch.multiple(common, ROOT=work, STATE_FILE=state, STATE_ENC_FILE=snapshot), patch.dict(
                    os.environ, {'GITHUB_REF_NAME':'main'}), patch.object(common, 'in_ci', return_value=True), patch.object(
                    common, 'env', return_value=Fernet.generate_key().decode()), patch.object(common.time, 'sleep'):
                with self.assertRaisesRegex(RuntimeError, 'origin'):
                    common.persist('fixture request')
                self.assertEqual(git('rev-parse', 'origin/main'), initial)
                pending = git('rev-parse', 'HEAD')
                self.assertNotEqual(pending, initial)
                git('remote', 'set-url', '--push', 'origin', str(origin))
                self.assertTrue(common.persist('retry fixture'))
                self.assertEqual(git('rev-parse', 'origin/main'), pending)
                self.assertFalse(common.persist('no change'))
                self.assertNotIn('state.json', git('ls-files'))
