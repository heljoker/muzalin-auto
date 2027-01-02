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

    def test_push_protection_stops_without_retrying_or_printing_secret(self):
        from types import SimpleNamespace
        from test_core import common
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state.json'
            state.write_text('{}')
            snapshot = root / 'state.enc'
            key = Fernet.generate_key().decode()
            calls = []
            def git(*args):
                calls.append(args)
                if args[0] == 'push':
                    return SimpleNamespace(returncode=1, stdout='', stderr=(
                        'remote: error: GH013: Repository rule violations found\n'
                        'remote: - path: state.enc:1\n'
                        'remote: secret value: DO_NOT_LOG\n'
                        ' ! [remote rejected] HEAD -> main (push declined due to repository rule violations)\n'))
                if args == ('diff', '--cached', '--name-only', '-z'):
                    return SimpleNamespace(returncode=0, stdout='state.enc\0', stderr='')
                return SimpleNamespace(returncode=int(args == ('diff', '--cached', '--quiet')), stdout='', stderr='')
            with patch.multiple(common, ROOT=root, STATE_FILE=state, STATE_ENC_FILE=snapshot), patch.object(common, 'in_ci', return_value=True), patch.object(common, 'env', return_value=key), patch.object(common, '_git', side_effect=git), patch.object(common.time, 'sleep'), patch.object(common, 'log') as logger:
                with self.assertRaises(SystemExit):
                    common.persist('fixture')
                self.assertEqual(sum(call[0] == 'push' for call in calls), 1)
                self.assertIn('state.enc', str(logger.call_args_list))
                self.assertNotIn('DO_NOT_LOG', str(logger.call_args_list))
                with self.assertRaises(SystemExit):
                    common.persist('final')
                self.assertEqual(sum(call[0] == 'push' for call in calls), 1)
                self.assertEqual(Fernet(key.encode()).decrypt(snapshot.read_bytes()), b'{}')

    def test_persist_rejects_unexpected_staged_file(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state.json'
            state.write_text('{}')
            calls = []
            def git(*args):
                calls.append(args)
                return SimpleNamespace(returncode=int(args == ('diff', '--cached', '--quiet')), stderr='', stdout='state.enc\0untrusted.txt\0' if args == ('diff', '--cached', '--name-only', '-z') else '')
            with patch.multiple(common, ROOT=root, STATE_FILE=state, STATE_ENC_FILE=root/'state.enc'), patch.object(common, 'in_ci', return_value=True), patch.object(common, 'env', return_value=Fernet.generate_key().decode()), patch.object(common, '_git', side_effect=git):
                with self.assertRaises(SystemExit):
                    common.persist('fixture')
                self.assertFalse(any(call[0] in ('commit', 'push') for call in calls))
