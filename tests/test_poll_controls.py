"""Offline Telegram coordinator regression tests. Run with python3 tests/test_poll_controls.py."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


class Controls(unittest.TestCase):
    def setUp(self):
        names = 'common llm long_form pipeline send_topics topic_task tg requests yt'.split()
        deps = {name: Mock() for name in names}
        deps['common'].env.return_value = '42'
        deps['common'].NL = '\n'
        spec = importlib.util.spec_from_file_location('offline_poll', Path(__file__).resolve().parents[1] / 'src/poll.py')
        self.p = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, deps):
            spec.loader.exec_module(self.p)
        env = patch.dict(os.environ, {'TELEGRAM_OWNER_ID': ''})
        env.start()
        self.addCleanup(env.stop)
        self.p._start_worker = Mock()
        self.p._send_script = Mock()
        self.p._clear_inline_buttons = Mock()
        self.job = {'id': 'j', 'status': 'await_script_approval', 'script_revision': 2}
        self.state = {'current': self.job, 'history': ['used'], 'queue': []}

    def event(self, text, sender=42, chat=42, button=False, cid='a'):
        msg = {'chat': {'id': chat}, 'from': {'id': sender}, 'text': text}
        if button:
            update = {'callback_query': {'message': {'chat': msg['chat'], 'from': {'id': 42}},
                                         'from': msg['from'], 'id': cid, 'data': text}}
        else:
            update = {'message': msg}
        self.p.handle(update, {}, self.state)
        self.p.log.assert_not_called()

    def test_denied(self):
        self.event('/stop', sender=41)
        self.event('/stop', chat=41)
        self.event('/stop', sender=None)
        self.event('/stopplease')
        self.event('approve_script:j:2', sender=41, button=True)
        self.p.save_state.assert_not_called()
        self.p._start_worker.assert_not_called()

    def test_group_requires_owner(self):
        self.p.env.return_value = '-123'
        self.event('/stop', chat=-123)
        self.assertIsNotNone(self.state['current'])
        os.environ['TELEGRAM_OWNER_ID'] = '42'
        self.event('/stop', chat=-123)
        self.assertIsNone(self.state['current'])

    def test_stop_restart_with_archive(self):
        self.state['legacy_jobs'] = [{'id': 'old', 'status': 'archived_on_restart'}]
        self.event('/stop')
        self.event('/restart')
        self.event('approve_script:j:2', button=True)
        self.assertIsNone(self.state['current'])
        self.assertEqual(self.state['history'], ['used'])
        self.p._start_worker.assert_not_called()

    def test_lost_cancel_response(self):
        self.state['worker'] = {'run_id': 3}
        self.p.common.cancel_worker.side_effect = TimeoutError
        self.event('/stop')
        self.p.save_state.assert_called()
        self.event('/restart')
        self.assertTrue(self.state['control']['stop_pending'])
        self.assertEqual(self.state['worker']['run_id'], 3)
        self.p._start_worker.assert_not_called()

    def test_restart_waits(self):
        self.event('/restart')
        self.p._send_script.assert_called_once_with(self.job)
        self.p._start_worker.assert_not_called()

    def test_revision(self):
        self.event('approve_script:j', button=True)
        self.event('approve_script:j:1', button=True, cid='b')
        self.p._start_worker.assert_not_called()
        self.event('approve_script:j:2', button=True, cid='c')
        self.p._start_worker.assert_called_once_with(self.state, self.job, 'voice')

    def test_edit(self):
        self.event('edit_script:j:2', button=True)
        self.event('first')
        old_button = self.p.tg.send.call_args.args[1][0][0]['callback_data']
        self.event('last')
        notice = self.p.tg.send.call_args.args[0]
        self.assertIn('10 символов', notice)
        self.assertIn('«last»', notice)
        self.event(old_button, button=True, cid='stale')
        self.assertEqual(self.job['status'], 'await_script_edit')
        self.event('/done')
        self.assertEqual(self.job['script_revision'], 3)
        self.assertEqual(self.job['status'], 'await_script_approval')
        self.p._start_worker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
