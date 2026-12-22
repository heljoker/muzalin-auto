import json
import os
import sys
import tempfile
import unittest
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import common

# External API/voice SDKs are not used by these pure validation tests.
edge_tts = types.ModuleType('edge_tts')
edge_tts.Communicate = object
sys.modules.setdefault('edge_tts', edge_tts)

google = types.ModuleType('google')
oauth2 = types.ModuleType('google.oauth2')
credentials = types.ModuleType('google.oauth2.credentials')
credentials.Credentials = object
googleapiclient = types.ModuleType('googleapiclient')
discovery = types.ModuleType('googleapiclient.discovery')
discovery.build = lambda *a, **k: None
errors = types.ModuleType('googleapiclient.errors')
errors.HttpError = type('HttpError', (Exception,), {})
http = types.ModuleType('googleapiclient.http')
http.MediaFileUpload = object
sys.modules.setdefault('google', google)
sys.modules.setdefault('google.oauth2', oauth2)
sys.modules.setdefault('google.oauth2.credentials', credentials)
sys.modules.setdefault('googleapiclient', googleapiclient)
sys.modules.setdefault('googleapiclient.discovery', discovery)
sys.modules.setdefault('googleapiclient.errors', errors)
sys.modules.setdefault('googleapiclient.http', http)

import pipeline
import long_form
import poll


class StateTests(unittest.TestCase):
    def test_default_state_has_queue_and_control(self):
        state = common._default_state()
        self.assertEqual(state['queue'], [])
        self.assertFalse(state['control']['stopped'])
        self.assertIsNone(state['proposal'])

    def test_atomic_save_and_load(self):
        old = common.STATE_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                common.STATE_FILE = Path(td) / 'state.json'
                state = common._default_state()
                state['queue'] = [{'id': 'one', 'status': 'queued_draft'}]
                common.save_state(state)
                loaded = common.load_state()
                self.assertEqual(loaded['queue'][0]['id'], 'one')
                self.assertTrue(common.STATE_FILE.exists())
        finally:
            common.STATE_FILE = old


class ScriptValidationTests(unittest.TestCase):
    def test_short_script_validation(self):
        script = {'title': 'Test', 'description': 'Desc',
                  'scenes': [{'narration': 'Line', 'visual_query': 'scene'} for _ in range(5)]}
        self.assertTrue(pipeline._script_ok(script))
        script['scenes'] = script['scenes'][:4]
        self.assertFalse(pipeline._script_ok(script))

    def test_long_outline_validation(self):
        outline = {'title': 'Test', 'description': 'Desc',
                   'chapters': [{'title': 'A', 'goal': 'B'} for _ in range(3)]}
        self.assertTrue(long_form._outline_ok(outline))


class QueueFlowTests(unittest.TestCase):
    def setUp(self):
        self.original = {
            'state_file': common.STATE_FILE,
            'authorized': poll._authorized,
            'env': poll.env,
            'accept_edit': poll._accept_edit,
            'cancel_worker': poll.common.cancel_worker,
            'answer': poll.tg.answer_callback,
            'call': poll.tg.call,
            'send': poll.tg.send,
            'persist': poll.common.persist,
            'start_next': poll._start_next,
        }
        self.tempdir = tempfile.TemporaryDirectory()
        common.STATE_FILE = Path(self.tempdir.name) / 'state.json'
        poll._authorized = lambda update: True
        poll.env = lambda name: '123'
        poll._accept_edit = lambda text, cfg, state, job: job.update({'captured_edit': text})
        poll.common.cancel_worker = lambda run_id: True
        poll.tg.answer_callback = lambda *a, **k: None
        poll.tg.call = lambda *a, **k: None
        poll.tg.send = lambda *a, **k: None
        poll.common.persist = lambda *a, **k: True
        poll._start_next = lambda state: None

    def tearDown(self):
        common.STATE_FILE = self.original['state_file']
        self.tempdir.cleanup()
        poll._authorized = self.original['authorized']
        poll.env = self.original['env']
        poll._accept_edit = self.original['accept_edit']
        poll.common.cancel_worker = self.original['cancel_worker']
        poll.tg.answer_callback = self.original['answer']
        poll.tg.call = self.original['call']
        poll.tg.send = self.original['send']
        poll.common.persist = self.original['persist']
        poll._start_next = self.original['start_next']

    def callback(self, data):
        return {'id': 'callback-1', 'data': data,
                'message': {'chat': {'id': '123'}, 'message_id': 5}}

    def test_multiple_topics_create_distinct_jobs(self):
        state = common._default_state()
        state['proposal'] = {'id': 'proposal1', 'kind': 'short', 'selected': [0, 1],
                             'topics': [{'title': 'A'}, {'title': 'B'}]}
        poll.on_callback(self.callback('queue:proposal1'), {}, state)
        self.assertEqual(len(state['queue']), 2)
        self.assertNotEqual(state['queue'][0]['id'], state['queue'][1]['id'])
        self.assertIsNone(state['proposal'])

    def test_ready_confirmation_is_the_only_queue_transition(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'status': 'await_ready', 'topic': {'title': 'Topic'},
                            'draft': {'title': 'Approved', 'scenes': []}, 'worker_mode': 'render'}
        poll.on_callback(self.callback('ready:job1'), {}, state)
        self.assertIsNone(state['current'])
        self.assertEqual(state['history'], ['Topic'])
        self.assertEqual(state['completed'][0]['draft']['title'], 'Approved')
        self.assertNotIn('worker_mode', state['completed'][0])

    def test_script_edit_can_be_received_in_multiple_messages(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'status': 'await_script_edit', 'edit_parts': [],
                            'topic': {'title': 'Topic'}, 'kind': 'short'}
        poll.on_message({'chat': {'id': '123'}, 'text': 'First part'}, {}, state)
        poll.on_message({'chat': {'id': '123'}, 'text': 'Second part'}, {}, state)
        poll.on_callback(self.callback('finish_edit:job1'), {}, state)
        self.assertEqual(state['current']['captured_edit'], 'First part\nSecond part')

    def test_stop_persists_block_flag(self):
        state = common._default_state()
        poll._stop(state)
        self.assertTrue(state['control']['stopped'])

    def test_worker_usage_is_merged_without_losing_higher_counter(self):
        old_root = common.ROOT
        try:
            with tempfile.TemporaryDirectory() as td:
                common.ROOT = Path(td)
                common.ROOT.mkdir(exist_ok=True)
                import datetime
                today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
                (common.ROOT / 'usage.json').write_text(json.dumps({'date': today, 'n': {'openrouter': 2}}))
                artifact = common.ROOT / 'artifact'
                artifact.mkdir()
                (artifact / 'usage.json').write_text(json.dumps({'date': today, 'n': {'openrouter': 5, 'groq': 1}}))
                self.assertTrue(common.merge_worker_usage(artifact))
                merged = json.loads((common.ROOT / 'usage.json').read_text())
                self.assertEqual(merged['n']['openrouter'], 5)
                self.assertEqual(merged['n']['groq'], 1)
        finally:
            common.ROOT = old_root

    def test_worker_does_not_write_shared_state(self):
        source = (ROOT / 'src' / 'worker.py').read_text(encoding='utf-8')
        self.assertNotIn('common.persist(', source)
        self.assertNotIn('common.save_state(', source)


if __name__ == '__main__':
    unittest.main()
