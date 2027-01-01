import json
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import types
from pathlib import Path
from cryptography.fernet import Fernet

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
import build
import long_form
import poll
import send_topics
import worker
import yt


class VideoPipelineUsageTests(unittest.TestCase):
    def test_final_video_audio_is_normalized_to_48khz_stereo(self):
        calls = []
        palette = {'background': '#101827', 'surface': '#24344B',
                   'accent': '#38BDF8', 'text': '#F3F6FB'}
        with tempfile.TemporaryDirectory() as td, \
             patch.object(build, 'run', side_effect=lambda cmd, cwd: calls.append(cmd)), \
             patch.object(build, 'get_palette', return_value=palette), \
             patch.object(build, 'set_stage'), \
             patch.object(build, 'increment_usage'):
            build.build_video([{'visual_type': 'infographic', 'narration': 'Test scene'}],
                              [70.0], Path(td), {'width': 1080, 'height': 1920},
                              'portrait', {})
        final_mux = calls[-1]
        self.assertIn('-ar', final_mux)
        self.assertEqual(final_mux[final_mux.index('-ar') + 1], '48000')
        self.assertIn('-ac', final_mux)
        self.assertEqual(final_mux[final_mux.index('-ac') + 1], '2')

    def test_worker_usage_merge_keeps_stage_tokens_and_video_counters(self):
        old_root = common.ROOT
        try:
            with tempfile.TemporaryDirectory() as td:
                common.ROOT = Path(td)
                artifact = Path(td) / 'artifact'
                artifact.mkdir()
                today = __import__('datetime').datetime.now(
                    __import__('datetime').timezone.utc).date().isoformat()
                current = {
                    'date': today, 'n': {'cloudflare': 3},
                    'token_usage_by_stage': {
                        'script_generation': {'cloudflare/model-a': {'total_tokens': 100}}
                    },
                    'video_usage': {'videos_rendered': 1}
                }
                incoming = {
                    'date': today, 'n': {'cloudflare': 5},
                    'token_usage_by_stage': {
                        'video_generation': {'openrouter/model-b': {'total_tokens': 50}}
                    },
                    'video_usage': {'pixabay_api_requests': 8}
                }
                (common.ROOT / 'usage.json').write_text(json.dumps(current), encoding='utf-8')
                (artifact / 'usage.json').write_text(json.dumps(incoming), encoding='utf-8')
                baseline = {'date': today, 'n': {'cloudflare': 3}}
                self.assertTrue(common.merge_worker_usage(artifact, baseline, 42))
                merged = json.loads((common.ROOT / 'usage.json').read_text(encoding='utf-8'))
                self.assertEqual(merged['n']['cloudflare'], 5)
                self.assertEqual(merged['token_usage_by_stage']['script_generation']['cloudflare/model-a']['total_tokens'], 100)
                self.assertEqual(merged['token_usage_by_stage']['video_generation']['openrouter/model-b']['total_tokens'], 50)
                self.assertEqual(merged['video_usage']['videos_rendered'], 1)
                self.assertEqual(merged['video_usage']['pixabay_api_requests'], 8)
                self.assertFalse(common.merge_worker_usage(artifact, baseline, 42))
        finally:
            common.ROOT = old_root

    def test_llm_token_usage_is_attributed_to_worker_stage(self):
        import llm
        old_usage = llm.USAGE_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                llm.USAGE_FILE = Path(td) / 'usage.json'
                response = {
                    'id': 'usage-test', 'usage': {
                        'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15,
                        'completion_tokens_details': {'reasoning_tokens': 2}
                    }
                }
                with patch.dict(os.environ, {'MUZALIN_STAGE': 'video_generation'}):
                    llm._record_token_usage('cloudflare', 'model-a', response)
                usage = json.loads(llm.USAGE_FILE.read_text(encoding='utf-8'))
                stage = usage['token_usage_by_stage']['video_generation']['cloudflare/model-a']
                self.assertEqual(stage['total_tokens'], 15)
                self.assertEqual(stage['requests'], 1)
        finally:
            llm.USAGE_FILE = old_usage


class VoiceTests(unittest.TestCase):
    def test_voice_retries_only_wait_between_attempts(self):
        import asyncio
        import tts
        with patch.object(tts, '_speak', side_effect=TimeoutError) as speak, \
                patch.object(asyncio, 'sleep') as wait, self.assertRaises(RuntimeError):
            asyncio.run(tts._edge_all([{'narration': 'test'}], 'test', {'tts_rate': '+0%'}, Path('.')))
        self.assertEqual(speak.await_count, 5)
        self.assertEqual([call.args[0] for call in wait.await_args_list], [2, 5, 8, 15])

    def test_scene_timestamps_and_concatenation(self):
        import tts
        with tempfile.TemporaryDirectory() as td, patch.object(tts, '_synth_any', return_value=[
                [('one', 0, 0.4)], []]), patch.object(tts, 'duration', side_effect=[1, 2]), \
                patch.object(tts.subprocess, 'run', return_value=Mock(returncode=0)) as run:
            out = Path(td)
            data = tts.synth_scenes([{'narration': 'one'}, {'narration': 'two three'}], {}, out)
            self.assertEqual(data['words'], [('one', 0, 0.4), ('two', 1, 2), ('three', 2, 3)])
            self.assertEqual((out / 'audio_list.txt').read_text().splitlines(), ['file a00.mp3', 'file a01.mp3'])
            run.assert_called_once()


class TelegramTests(unittest.TestCase):
    def test_errors_do_not_expose_url_or_response(self):
        import tg
        response = Mock(status_code=400)
        response.json.return_value = {'ok': False, 'description': 'private-marker'}
        with patch.object(tg, 'env', return_value='private-marker'), patch.object(tg.time, 'sleep') as sleep:
            for error in (tg.requests.ConnectionError('private-marker'), response):
                with patch.object(tg._update_session, 'post', side_effect=[error]*3) as post:
                    with self.assertRaises(RuntimeError) as raised:
                        tg._post('getUpdates', 10)
                    self.assertNotIn('private-marker', str(raised.exception))
                    self.assertEqual(post.call_count, 1 if error is response else 3)
            self.assertEqual(sleep.call_count, 2)

    def test_callback_rate_limit_does_not_sleep_in_state_writer(self):
        import tg
        response = Mock(status_code=429)
        response.json.return_value = {'parameters': {'retry_after': 60}}
        with patch.object(tg, 'env', return_value='fixture'), patch.object(tg.time, 'sleep') as sleep, \
                patch.object(tg._session, 'post', return_value=response) as post:
            tg.answer_callback('fixture')
            post.assert_called_once()
            sleep.assert_not_called()

    def test_rate_limit_and_server_error_retry(self):
        import tg
        responses = []
        for status, data in [(429, {'parameters': {'retry_after': 9}}), (503, {}), (200, {'ok': True, 'result': 42})]:
            response = Mock(status_code=status)
            response.json.return_value = data
            responses.append(response)
        with patch.object(tg, 'env', return_value='fixture'), patch.object(tg.time, 'sleep') as sleep, \
                patch.object(tg._session, 'post', side_effect=responses):
            self.assertEqual(tg.call('getMe'), 42)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [10, 4])

    def test_file_retry_reopens_stream(self):
        import tg
        seen = []
        def post(url, **kwargs):
            seen.append(kwargs['files']['document'].read())
            raise tg.requests.ConnectionError('private-marker')

        with tempfile.TemporaryDirectory() as td, patch.object(tg, 'env', return_value='fixture'), \
                patch.object(tg._session, 'post', side_effect=post):
            path = Path(td) / 'file.txt'
            path.write_bytes(b'data')
            with self.assertRaises(RuntimeError) as raised:
                tg.send_document(path, 'test')
            self.assertNotIn('private-marker', str(raised.exception))
            self.assertEqual(seen, [b'data', b'data'])



class StateTests(unittest.TestCase):
    def test_dispatch_worker_uses_exact_request_id_not_nearest_run(self):
        job = {'id': 'job1', 'dispatch_request_id': 'request-123'}
        runs = {'workflow_runs': [
            {'id': 10, 'name': 'worker-other-request', 'head_branch': 'main', 'run_number': 99},
            {'id': 11, 'name': 'worker', 'display_title': 'worker-request-123', 'head_branch': 'main', 'run_number': 1},
        ]}
        def fake_gh(*args, **kwargs):
            if args[:2] == ('workflow', 'run'):
                return types.SimpleNamespace(returncode=0, stdout='', stderr='')
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(runs), stderr='')
        with (patch.dict(os.environ, {'GITHUB_REF_NAME': 'main'}),
              patch.object(common, 'gh', side_effect=fake_gh),
              patch('private_worker.snapshot'),
              patch.object(common.time, 'time', side_effect=[100, 100]),
              patch.object(common.time, 'sleep')):
            self.assertEqual(common.dispatch_worker('draft', job), 11)

    def test_dispatch_worker_requires_request_id(self):
        with self.assertRaises(ValueError):
            common.dispatch_worker('draft', {'id': 'job1'})

    def test_duplicate_telegram_callback_is_ignored(self):
        state = common._default_state()
        state['processed_callbacks'] = ['callback-1']
        callback = {'id': 'callback-1', 'from': {'id': 123}, 'data': 'toggle:proposal:0',
                    'message': {'chat': {'id': '123'}, 'message_id': 1}}
        with (patch.dict(os.environ, {'TELEGRAM_CHAT_ID': '123', 'TELEGRAM_OWNER_ID': ''}),
              patch.object(poll.tg, 'answer_callback') as answer,
              patch.object(poll, 'save_state') as save,
              patch.object(poll.common, 'persist') as persist):
            poll.on_callback(callback, {}, state)
            poll.on_callback(callback, {}, state)
        self.assertEqual(answer.call_count, 2)
        answer.assert_called_with('callback-1')
        save.assert_not_called()
        persist.assert_not_called()


    def test_default_state_has_queue_and_control(self):
        state = common._default_state()
        self.assertEqual(state['queue'], [])
        self.assertFalse(state['control']['stopped'])
        self.assertIsNone(state['proposal'])
        self.assertEqual(state['topic_registry'], [])


    def test_invalid_version_is_private_in_backup_and_errors(self):
        import traceback
        with tempfile.TemporaryDirectory() as td, patch.object(common, 'log') as log, \
                patch.object(common, 'STATE_FILE', Path(td) / 'state.json'), \
                patch.object(common, 'STATE_ENC_FILE', Path(td) / 'state.enc'):
            payload = b'{"version":"private-marker"}'
            common.STATE_FILE.write_bytes(payload)
            try:
                common.load_state()
            except RuntimeError:
                self.assertNotIn('private-marker', traceback.format_exc() + str(log.call_args))
            else:
                self.fail('Некорректная версия принята')
            backup, = Path(td).glob('state.corrupt.*.json')
            self.assertEqual(backup.read_bytes(), payload)
            self.assertEqual(backup.stat().st_mode & 0o077, 0)

    def test_corrupt_state_fails_closed_without_silent_reset(self):
        old, old_enc = common.STATE_FILE, common.STATE_ENC_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                common.STATE_FILE = Path(td) / 'state.json'
                common.STATE_ENC_FILE = Path(td) / 'state.enc'
                common.STATE_FILE.write_text('{broken json', encoding='utf-8')
                with self.assertRaises(RuntimeError):
                    common.load_state()
                self.assertTrue(any(Path(td).glob('state.corrupt.*.json')))
                self.assertTrue(common.STATE_FILE.exists())
        finally:
            common.STATE_FILE, common.STATE_ENC_FILE = old, old_enc


    def test_previous_state_version_migrates_forward(self):
        old_state, old_enc = common.STATE_FILE, common.STATE_ENC_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                common.STATE_FILE = Path(td) / 'state.json'
                common.STATE_ENC_FILE = Path(td) / 'state.enc'
                common.STATE_FILE.write_text(json.dumps({'version': 3, 'tg_offset': 3}), encoding='utf-8')
                loaded = common.load_state()
                self.assertEqual(loaded['version'], common.STATE_VERSION)
                self.assertEqual(loaded['tg_offset'], 3)
        finally:
            common.STATE_FILE, common.STATE_ENC_FILE = old_state, old_enc

    def test_future_state_version_fails_closed(self):
        with tempfile.TemporaryDirectory() as td, patch.object(common, 'STATE_FILE', Path(td) / 'state.json'), \
                patch.object(common, 'STATE_ENC_FILE', Path(td) / 'state.enc'):
            common.STATE_FILE.write_text(json.dumps({'version': common.STATE_VERSION + 1}), encoding='utf-8')
            with self.assertRaises(RuntimeError):
                common.load_state()


    def test_encrypted_state_file_loads_with_secret_key(self):
        old_state, old_enc = common.STATE_FILE, common.STATE_ENC_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                common.STATE_FILE = Path(td) / 'state.json'
                common.STATE_ENC_FILE = Path(td) / 'state.enc'
                key = Fernet.generate_key()
                payload = json.dumps({'version': common.STATE_VERSION, 'tg_offset': 7,
                                      'queue': [{'id': 'encrypted-job'}]}).encode('utf-8')
                common.STATE_ENC_FILE.write_bytes(Fernet(key).encrypt(payload))
                with patch.object(common, 'env', return_value=key.decode('utf-8')):
                    loaded = common.load_state()
                self.assertEqual(loaded['tg_offset'], 7)
                self.assertEqual(loaded['queue'][0]['id'], 'encrypted-job')
                self.assertEqual(json.loads(common.STATE_FILE.read_text(encoding='utf-8'))['tg_offset'], 7)
        finally:
            common.STATE_FILE, common.STATE_ENC_FILE = old_state, old_enc

    def test_wrong_encryption_key_fails_closed(self):
        old_state, old_enc = common.STATE_FILE, common.STATE_ENC_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                common.STATE_FILE = Path(td) / 'state.json'
                common.STATE_ENC_FILE = Path(td) / 'state.enc'
                common.STATE_ENC_FILE.write_bytes(Fernet(Fernet.generate_key()).encrypt(b'{}'))
                wrong_key = Fernet.generate_key().decode('utf-8')
                with patch.object(common, 'env', return_value=wrong_key):
                    with self.assertRaises(RuntimeError):
                        common.load_state()
                self.assertTrue(common.STATE_ENC_FILE.exists())
        finally:
            common.STATE_FILE, common.STATE_ENC_FILE = old_state, old_enc

    def test_persist_commits_ciphertext_and_removes_plaintext_from_index(self):
        old_state, old_enc, old_root = common.STATE_FILE, common.STATE_ENC_FILE, common.ROOT
        try:
            with tempfile.TemporaryDirectory() as td:
                common.ROOT = Path(td)
                common.STATE_FILE = common.ROOT / 'state.json'
                common.STATE_ENC_FILE = common.ROOT / 'state.enc'
                key = Fernet.generate_key()
                plaintext = json.dumps(common._default_state()).encode('utf-8')
                common.STATE_FILE.write_bytes(plaintext)
                calls = []
                def fake_git(*args):
                    calls.append(args)
                    code = 1 if args == ('diff', '--cached', '--quiet') else 0
                    return types.SimpleNamespace(returncode=code, stderr='', stdout='')
                with patch.object(common, 'in_ci', return_value=True), \
                     patch.object(common, 'env', return_value=key.decode('utf-8')), \
                     patch.object(common, '_git', side_effect=fake_git):
                    self.assertTrue(common.persist('encrypted test'))
                self.assertEqual(Fernet(key).decrypt(common.STATE_ENC_FILE.read_bytes()), plaintext)
                self.assertIn(('add', 'state.enc'), calls)
                self.assertIn(('rm', '--cached', '--ignore-unmatch', 'state.json'), calls)
                self.assertFalse(any(call == ('add', 'state.json') for call in calls))
        finally:
            common.STATE_FILE, common.STATE_ENC_FILE, common.ROOT = old_state, old_enc, old_root

    def test_atomic_save_and_load(self):
        old, old_enc = common.STATE_FILE, common.STATE_ENC_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                common.STATE_FILE = Path(td) / 'state.json'
                common.STATE_ENC_FILE = Path(td) / 'state.enc'
                state = common._default_state()
                state['queue'] = [{'id': 'one', 'status': 'queued_draft'}]
                common.save_state(state)
                loaded = common.load_state()
                self.assertEqual(loaded['queue'][0]['id'], 'one')
                self.assertTrue(common.STATE_FILE.exists())
        finally:
            common.STATE_FILE, common.STATE_ENC_FILE = old, old_enc


class ScriptValidationTests(unittest.TestCase):
    def test_short_script_validation(self):
        script = {'title': 'Test', 'description': 'Desc',
                  'keywords': ['one', 'two', 'three', 'four', 'five'],
                  'tags': ['tag%d' % i for i in range(8)],
                  'scenes': ([{'role': 'opening_hook', 'narration': 'Ten ways this works.', 'visual_query': 'scene'},
                              {'role': 'body', 'narration': 'Line', 'visual_query': 'scene'},
                              {'role': 'mid_hook', 'narration': 'But there is a twist.', 'visual_query': 'scene'}] +
                             [{'role': 'body', 'narration': 'Line', 'visual_query': 'scene'} for _ in range(3)] +
                             [{'role': 'audience_question', 'narration': 'What do you use? Tell us in the comments.', 'visual_query': 'people'},
                              {'role': 'final_cta', 'narration': 'Like, subscribe and share with friends.', 'visual_query': 'social media'}])}
        self.assertTrue(pipeline._script_ok(script))
        script['scenes'] = script['scenes'][:6]
        self.assertFalse(pipeline._script_ok(script))

    def test_short_script_validator_reports_specific_failures(self):
        script = {'title': 'Test', 'description': 'Desc',
                  'keywords': ['one', 'two', 'three', 'four', 'five'],
                  'tags': ['tag%d' % i for i in range(8)],
                  'scenes': ([{'role': 'opening_hook', 'narration': 'Ten ways this works.', 'visual_query': 'scene'},
                              {'role': 'body', 'narration': 'Line', 'visual_query': 'scene'},
                              {'role': 'mid_hook', 'narration': 'But there is a twist.', 'visual_query': 'scene'}] +
                             [{'role': 'body', 'narration': 'Line', 'visual_query': 'scene'} for _ in range(3)] +
                             [{'role': 'audience_question', 'narration': 'What do you use? Tell us in the comments.', 'visual_query': 'people'},
                              {'role': 'final_cta', 'narration': 'Like, subscribe and share with friends.', 'visual_query': 'social media'}])}
        script['keywords'] = ['one']
        errors = pipeline._script_validation_errors(script)
        self.assertTrue(any('keywords' in error and 'ровно 5' in error for error in errors))
        self.assertFalse(pipeline._script_ok(script))

    def test_edited_script_validator_reports_word_count(self):
        script = {'title': 'Test', 'description': 'Desc',
                  'keywords': ['one', 'two', 'three', 'four', 'five'],
                  'tags': ['tag%d' % i for i in range(8)],
                  'scenes': ([{'role': 'opening_hook', 'narration': 'Ten ways this works.', 'visual_query': 'scene'}] +
                             [{'role': 'body', 'narration': 'Short line.', 'visual_query': 'scene'} for _ in range(4)] +
                             [{'role': 'mid_hook', 'narration': 'But there is a twist.', 'visual_query': 'scene'},
                              {'role': 'audience_question', 'narration': 'What do you use? Tell us in the comments.', 'visual_query': 'people'},
                              {'role': 'final_cta', 'narration': 'Like, subscribe and share with friends.', 'visual_query': 'social media'}])}
        errors = pipeline._edited_script_validation_errors(
            script, {'words_min': 155, 'words_max': 195})
        self.assertTrue(any('narration:' in error and 'получено' in error for error in errors))

    def test_edited_script_validator_reports_structure_and_word_count(self):
        script = {'title': 'Test', 'description': 'Desc', 'keywords': ['one'],
                  'tags': [], 'scenes': []}
        errors = pipeline._edited_script_validation_errors(
            script, {'words_min': 155, 'words_max': 195})
        self.assertTrue(any('keywords:' in error for error in errors))
        self.assertTrue(any('scenes:' in error for error in errors))
        self.assertTrue(any('narration:' in error and 'получено 0' in error for error in errors))

    def test_generated_and_edited_short_reject_clearly_late_hook(self):
        cfg = {'short': {'words_min': 155, 'words_max': 195, 'min_seconds': 62, 'max_seconds': 90},
               'channel_name': 'Test', 'niche': 'tech', 'tts_rate': '+0%'}
        scene = lambda role, text: dict(role=role, narration=text, visual_query='device')
        for late in (True, False):
            script = dict(title='Test', description='Description', keywords=list('abcde'),
                          tags=[f'tag{i}' for i in range(8)], scenes=[
                scene('opening_hook', '3 devices ' + 'word ' * 22),
                *[scene('body', 'word ' * (24 if late else 12)) for _ in range(5)],
                scene('mid_hook', 'But why?'),
                *([] if late else [scene('body', 'word ' * 61)]),
                scene('audience_question', 'What would you choose? Tell us in the comments.'),
                scene('final_cta', 'Like, subscribe and share with your friends.'),
            ])
            def ask(prompt, config, *, check):
                result = check(script)
                self.assertEqual(result is True, not late)
                if late:
                    self.assertTrue(any('mid_hook:' in error and '28–32' in error for error in result))
                return script
            with self.subTest(late=late), patch.object(pipeline.llm, 'ask_json', side_effect=ask):
                pipeline.write_short({'title': 'Test', 'angle': 'Device'}, cfg, ('', ''))
                errors = pipeline._edited_script_validation_errors(script, cfg['short'], cfg['tts_rate'])
                self.assertEqual(any('mid_hook:' in error for error in errors), late)

    def test_long_outline_validation(self):
        outline = {'title': 'Test', 'description': 'Desc',
                   'keywords': ['one', 'two', 'three', 'four', 'five'],
                   'tags': ['tag%d' % i for i in range(8)],
                   'chapters': [{'title': 'A', 'goal': 'B'} for _ in range(6)]}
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
            'publish': poll.yt.publish,
            'ensure_private': poll.yt.ensure_private,
            'delete': poll.yt.delete,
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
        poll.yt.publish = lambda video_id: 'public'
        poll.yt.ensure_private = lambda video_id: 'private'
        poll.yt.delete = lambda video_id: (_ for _ in ()).throw(AssertionError('delete must not be called'))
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
        poll.yt.publish = self.original['publish']
        poll.yt.ensure_private = self.original['ensure_private']
        poll.yt.delete = self.original['delete']
        poll.tg.call = self.original['call']
        poll.tg.send = self.original['send']
        poll.common.persist = self.original['persist']
        poll._start_next = self.original['start_next']

    def callback(self, data):
        return {'id': 'callback-1', 'data': data,
                'message': {'chat': {'id': '123'}, 'message_id': 5}}

    def test_topic_commands_and_buttons_respect_stop(self):
        state = common._default_state()
        with patch.object(poll, '_request_topics') as offer:
            for text, kind in [('/short', 'short'), (common.BTN_SHORT, 'short'),
                               ('/long', 'long'), (common.BTN_LONG, 'long')]:
                poll.on_message({'chat': {'id': 123}, 'text': text}, {}, state)
                offer.assert_called_with(kind, state)
            state['control']['stopped'] = True
            poll.on_message({'chat': {'id': 123}, 'text': '/long'}, {}, state)
            self.assertEqual(offer.call_count, 4)

    def test_health_check_hides_pixabay_url(self):
        with patch.object(common, 'gh'), patch.object(poll.llm, 'active_providers', return_value=[]), \
                patch.object(yt, 'client'), patch.object(poll.requests, 'get', side_effect=TimeoutError('private-marker')):
            checks = poll._health_check({})
        self.assertIn(('Pixabay', False, 'TimeoutError'), checks)
        self.assertNotIn('private-marker', str(checks))

    def test_worker_failure_hides_credentials_and_preserves_stage(self):
        env = {'WORKER_MODE': 'draft', 'WORKER_REQUEST_ID': 'a'*32,
               'PIXABAY_API_KEY': 'private-marker'}
        with tempfile.TemporaryDirectory() as td, patch.object(common, 'ROOT', Path(td)), \
                patch.dict(os.environ, env), patch('private_worker.snapshot', return_value={'id':'job','topic':{'title':'Topic'}}), patch.object(common, 'load_config', return_value={}), \
                patch.object(common, '_CURRENT_STAGE', 'fixture'), \
                patch.object(pipeline, 'create_draft', side_effect=ValueError('failure private-marker')):
            with self.assertRaises(RuntimeError) as raised:
                worker.main()
            result = (Path(td) / 'worker-output' / 'result.json').read_text()
            self.assertNotIn('private-marker', result + str(raised.exception))
            self.assertEqual(json.loads(result)['failed_stage'], 'script_generation')
            self.assertIn('ValueError', result)

    def test_multiple_topics_create_distinct_jobs(self):
        state = common._default_state()
        state['proposal'] = {'id': 'proposal1', 'kind': 'short', 'selected': [0, 1],
                             'topics': [{'title': 'A'}, {'title': 'B'}]}
        poll.on_callback(self.callback('queue:proposal1'), {}, state)
        self.assertEqual(len(state['queue']), 2)
        self.assertNotEqual(state['queue'][0]['id'], state['queue'][1]['id'])
        self.assertIsNone(state['proposal'])

    def test_publish_callback_confirms_public_and_completes_job(self):
        state = common._default_state()
        state['control']['queue_active'] = True
        state['current'] = {'id': 'job1', 'kind': 'long', 'status': 'await_ready', 'video_id': 'video1',
                            'topic': {'title': 'Topic'}, 'draft': {'title': 'Approved', 'scenes': []},
                            'worker_mode': 'render'}
        poll.on_callback(self.callback('publish:job1'), {}, state)
        self.assertIsNone(state['current'])
        self.assertEqual(state['history'], ['Topic'])
        self.assertEqual(state['completed'][0]['publication_decision'], 'published')
        self.assertNotIn('worker_mode', state['completed'][0])

    def test_keep_private_completes_without_publish_or_delete(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'status': 'await_ready', 'video_id': 'video1',
                            'topic': {'title': 'Topic'}, 'draft': {'title': 'Approved'}}
        poll.on_callback(self.callback('keep_private:job1'), {}, state)
        self.assertIsNone(state['current'])
        self.assertEqual(state['completed'][0]['publication_decision'], 'kept_private')
        self.assertEqual(poll.yt.ensure_private('video1'), 'private')

    def test_stop_archives_and_clears_active_work_without_deleting_video(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'video_id': 'video1', 'topic': {'title': 'Topic'}, 'status': 'await_ready'}
        state['queue'] = [{'id': 'job2', 'topic': {'title': 'Next'}}]
        state['proposal'] = {'id': 'p1', 'topics': []}
        poll._stop(state)
        self.assertIsNone(state['current'])
        self.assertEqual(state['queue'], [])
        self.assertIsNone(state['proposal'])
        self.assertFalse(state['control']['stopped'])
        self.assertTrue(state['legacy_jobs'][0]['private_video_preserved'])

    def test_script_edit_can_be_received_in_multiple_messages(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'status': 'await_script_edit', 'edit_parts': [],
                            'topic': {'title': 'Topic'}, 'kind': 'short'}
        poll.on_message({'chat': {'id': '123'}, 'text': 'First part'}, {}, state)
        with patch.object(poll.tg, 'send') as send:
            poll.on_message({'chat': {'id': '123'}, 'text': 'Second part'}, {}, state)
        button = send.call_args.args[1][0][0]['callback_data']
        poll.on_callback(self.callback(button), {}, state)
        self.assertEqual(state['current']['captured_edit'], 'First part\nSecond part')

    def test_stop_keeps_worker_reference_until_actions_completion(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'status': 'worker_render', 'topic': {'title': 'Topic'}}
        state['worker'] = {'run_id': 77, 'job_id': 'job1', 'mode': 'render'}
        poll._stop(state)
        self.assertTrue(state['control']['stopped'])
        self.assertTrue(state['control']['stop_pending'])
        self.assertEqual(state['worker']['run_id'], 77)
        self.assertEqual(state['current']['id'], 'job1')

    def test_restart_with_worker_does_not_cancel_or_clear_active_work(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'status': 'worker_render', 'topic': {'title': 'Topic'}}
        state['worker'] = {'run_id': 78, 'job_id': 'job1', 'mode': 'render'}
        with patch.object(poll.common, 'cancel_worker') as cancel:
            poll._restart(state, {})
        self.assertFalse(state['control']['stopped'])
        self.assertNotIn('restart_pending', state['control'])
        self.assertEqual(state['worker']['run_id'], 78)
        self.assertEqual(state['current']['id'], 'job1')
        cancel.assert_not_called()

    def test_restart_requeues_same_failed_stage_and_preserves_queue(self):
        state = common._default_state()
        state['current'] = {'id': 'job1', 'status': 'failed', 'worker_mode': 'draft',
                            'last_worker_conclusion': 'failure', 'error': 'model error',
                            'topic': {'title': 'Microwave turntables'}, 'kind': 'short'}
        state['queue'] = [{'id': 'job2', 'status': 'queued_draft', 'topic': {'title': 'Next'}}]
        with patch.object(poll, '_resume_current') as resume, patch.object(poll.tg, 'send') as send:
            poll._restart(state, {})
        self.assertEqual(state['current']['id'], 'job1')
        self.assertEqual(state['current']['status'], 'queued_draft')
        self.assertEqual(state['queue'][0]['id'], 'job2')
        self.assertFalse(state['control']['stopped'])
        resume.assert_called_once_with(state)
        self.assertEqual(send.call_args.args[0], 'Рестарт выполнен. Продолжаю сохранённое задание; очередь и данные задания сохранены.')
        self.assertNotIn('Microwave turntables', send.call_args.args[0])

    def test_restart_after_late_short_hook_requires_edit_without_dispatch(self):
        for kind, reason, return_to_edit in (
            ('short', 'Второй хук начинается на 53.2 сек., а должен начинаться на 24–36 сек.', True),
            ('short', 'Озвучка Shorts длиннее 90 секунд', False),
            ('long', 'Второй хук начинается на 53.2 сек., а должен начинаться на 24–36 сек.', False),
        ):
            with self.subTest(kind=kind, reason=reason):
                state = common._default_state()
                draft = {'title': 'Saved script'}
                job = dict(id='job1', status='failed', worker_mode='voice', kind=kind, draft=draft,
                           failed_stage='validate_voice_duration', error=repr(RuntimeError(reason)),
                           voice_artifact_run_id=11, script_revision=2)
                state.update(current=job, queue=[{'id': 'job2'}])
                with patch.object(poll, '_resume_current') as resume, \
                     patch.object(poll, '_send_script') as send_script, patch.object(poll.tg, 'send'):
                    poll._restart(state, {})
                self.assertIs(job['draft'], draft)
                self.assertEqual(state['queue'], [{'id': 'job2'}])
                if return_to_edit:
                    self.assertEqual(job['status'], 'await_script_approval')
                    self.assertEqual(job['hook_edit_revision'], 3)
                    self.assertNotIn('voice_artifact_run_id', job)
                    send_script.assert_called_once_with(job)
                    resume.assert_not_called()
                else:
                    self.assertEqual(job['status'], 'queued_voice')
                    resume.assert_called_once_with(state)

    def test_restart_preserves_legacy_archive_without_replaying_work(self):
        state = common._default_state()
        state['legacy_jobs'] = [{
            'id': 'job-archived', 'status': 'archived_on_restart', 'archived_at': 10,
            'worker_mode': 'draft', 'last_worker_conclusion': 'failure',
            'topic': {'title': 'Microwave turntables'}, 'kind': 'short'
        }]
        with patch.object(poll, '_resume_current') as resume:
            poll._restart(state, {})
        self.assertIsNone(state['current'])
        self.assertEqual(len(state['legacy_jobs']), 1)
        self.assertEqual(state['legacy_jobs'][0]['id'], 'job-archived')
        self.assertEqual(state['legacy_jobs'][0]['status'], 'archived_on_restart')
        resume.assert_not_called()

    def test_restart_does_not_clear_uncertain_dispatch(self):
        state = common._default_state()
        state['control']['dispatch_uncertain'] = True
        state['current'] = {'id': 'job1', 'status': 'dispatch_uncertain',
                            'worker_mode': 'draft', 'topic': {'title': 'Uncertain'}}
        poll._restart(state, {})
        self.assertTrue(state['control']['dispatch_uncertain'])
        self.assertEqual(state['current']['id'], 'job1')


    def test_worker_render_failure_recovers_video_from_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            (folder / 'upload_receipt.json').write_text(json.dumps({
                'video_id': 'private-video-42', 'title': 'Recovered video',
                'seconds': 67.5, 'privacy_status': 'private'
            }), encoding='utf-8')
            (folder / 'preview.mp4').write_bytes(b'preview')
            state = common._default_state()
            state['current'] = {'id': 'job42', 'kind': 'short', 'topic': {'title': 'Topic'},
                                'status': 'worker_render', 'worker_mode': 'render'}
            state['worker'] = {'run_id': 4242, 'job_id': 'job42', 'mode': 'render'}
            with patch.object(poll.common, 'worker_status', return_value=('completed', 'failure')), \
                 patch.object(poll.common, 'download_worker_artifact', return_value=({'ok': False}, folder)), \
                 patch.object(poll.common, 'merge_worker_usage', return_value=True), \
                 patch.object(poll.tg, 'send_video') as send_video:
                poll._worker_finished(state)
            self.assertEqual(state['current']['status'], 'await_ready')
            self.assertEqual(state['current']['video_id'], 'private-video-42')
            self.assertIsNone(state['worker'])
            send_video.assert_called_once()

    def test_stop_waits_through_missing_run_and_restart(self):
        for mode in ('voice', 'render'):
            state = common._default_state()
            state['current'] = {'id': 'job', 'worker_mode': mode, 'status': 'worker_' + mode}
            state['worker'] = {'run_id': 88, 'job_id': 'job', 'mode': mode}
            with self.subTest(mode=mode), patch.object(common, 'cancel_worker', return_value=False), \
                    patch.object(common, 'gh', return_value=Mock(returncode=1, stderr='gh: Not Found (HTTP 404)')), \
                    patch.object(common, 'dispatch_worker') as dispatch, \
                    patch.object(yt, 'find_upload_by_job', return_value=None) as lookup:
                poll._stop(state)
                poll._worker_finished(state)
                poll._restart(state, {})
                dispatch.assert_not_called()
                lookup.assert_not_called()
                self.assertEqual(state['worker']['run_id'], 88)
                with patch.object(common, 'worker_status', return_value=('completed', 'cancelled')), \
                        patch.object(common, 'download_worker_artifact', side_effect=RuntimeError):
                    poll._worker_finished(state)
                self.assertIsNone(state['worker'])
                self.assertIsNone(state['current'])
                self.assertFalse(state['control']['stopped'])

    def test_only_http_404_means_missing_run(self):
        for message, missing in [('timeout', False), ('gh: Not Found (HTTP 404)', True)]:
            state = common._default_state()
            state['current'] = {'id': 'job', 'status': 'worker_voice'}
            state['worker'] = {'run_id': 14041, 'job_id': 'job', 'mode': 'voice'}
            with self.subTest(message=message), patch.object(
                    common, 'gh', return_value=Mock(returncode=1, stderr=message)):
                poll._worker_finished(state)
                self.assertEqual(state['worker'] is None, missing)
                self.assertEqual(state['current']['status'], 'failed' if missing else 'worker_voice')

    def test_stop_pending_keeps_worker_until_actions_reports_completed(self):
        state = common._default_state()
        state['current'] = {'id': 'job-stop', 'topic': {'title': 'Topic'}, 'status': 'worker_render'}
        state['worker'] = {'run_id': 88, 'job_id': 'job-stop', 'mode': 'render'}
        state['control']['stop_pending'] = True
        with patch.object(poll.common, 'worker_status', return_value=('in_progress', None)):
            poll._worker_finished(state)
        self.assertEqual(state['worker']['run_id'], 88)
        self.assertEqual(state['current']['id'], 'job-stop')

    def test_stop_completion_archives_recovered_private_video(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            (folder / 'upload_receipt.json').write_text(json.dumps({
                'video_id': 'private-video-88', 'title': 'Private title', 'seconds': 70
            }), encoding='utf-8')
            state = common._default_state()
            state['current'] = {'id': 'job-stop', 'topic': {'title': 'Topic'}, 'status': 'worker_render'}
            state['worker'] = {'run_id': 88, 'job_id': 'job-stop', 'mode': 'render'}
            state['control']['stop_pending'] = True
            with patch.object(poll.common, 'worker_status', return_value=('completed', 'cancelled')), \
                 patch.object(poll.common, 'download_worker_artifact', return_value=({'ok': False}, folder)), \
                 patch.object(poll.common, 'merge_worker_usage', return_value=True):
                poll._worker_finished(state)
            archived = state['legacy_jobs'][0]
            self.assertEqual(archived['video_id'], 'private-video-88')
            self.assertTrue(archived['private_video_preserved'])
            self.assertIsNone(state['current'])
            self.assertIsNone(state['worker'])
            self.assertFalse(state['control']['stopped'])

    def test_stop_without_worker_resets_and_allows_immediate_new_topic(self):
        state = common._default_state()
        state['current'] = {'id': 'job-old', 'topic': {'title': 'Old'}, 'status': 'await_script_approval'}
        poll._stop(state)
        self.assertFalse(state['control']['stopped'])
        self.assertIsNone(state['current'])
        with patch.object(poll, '_request_topics') as offer:
            poll.on_message({'chat': {'id': '123'}, 'text': poll.BTN_SHORT}, {}, state)
        offer.assert_called_once_with('short', state)

    def test_stopped_worker_completion_cannot_restore_or_requeue_job(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            state = common._default_state()
            state['current'] = {'id': 'job-stop-race', 'kind': 'short',
                                'topic': {'title': 'Topic'}, 'status': 'worker_render'}
            state['queue'] = [{'id': 'queued-next', 'status': 'queued_draft'}]
            state['worker'] = {'run_id': 990, 'job_id': 'job-stop-race', 'mode': 'render'}
            state['control']['stopped'] = True
            # Simulate a poll restart where stop_pending was not persisted, but the
            # durable stopped flag survived and Actions reports the worker cancelled.
            with patch.object(poll.common, 'worker_status', return_value=('completed', 'cancelled')), \
                 patch.object(poll.common, 'download_worker_artifact', return_value=({'ok': False}, folder)), \
                 patch.object(poll.common, 'merge_worker_usage', return_value=True), \
                 patch.object(poll.yt, 'find_upload_by_job', return_value=None), \
                 patch.object(poll, '_recover_upload_from_youtube', return_value=False):
                poll._worker_finished(state)
            self.assertIsNone(state['current'])
            self.assertEqual(state['queue'], [])
            self.assertIsNone(state['worker'])
            self.assertFalse(state['control']['stopped'])
            self.assertEqual(state['legacy_jobs'][0]['status'], 'stopped_by_user')

    def test_worker_usage_merges_only_delta_and_is_idempotent(self):
        old_root = common.ROOT
        try:
            with tempfile.TemporaryDirectory() as td:
                common.ROOT = Path(td)
                common.ROOT.mkdir(exist_ok=True)
                import datetime
                today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
                baseline = {'date': today, 'n': {'openrouter': 2, 'cerebras': 3}}
                (common.ROOT / 'usage.json').write_text(json.dumps({'date': today, 'n': {'openrouter': 4, 'cerebras': 3}, 'token_usage': {'cloudflare/model-a': {'requests': 1, 'total_tokens': 100}}}))
                artifact = common.ROOT / 'artifact'
                artifact.mkdir()
                (artifact / 'usage.json').write_text(json.dumps({'date': today, 'n': {'openrouter': 5, 'cerebras': 4, 'mistral': 1}, 'token_usage': {'cloudflare/model-a': {'requests': 2, 'total_tokens': 250}, 'requesty/model-b': {'requests': 1, 'total_tokens': 80}}}))
                self.assertTrue(common.merge_worker_usage(artifact, baseline, 123))
                merged = json.loads((common.ROOT / 'usage.json').read_text())
                self.assertEqual(merged['n']['openrouter'], 7)
                self.assertEqual(merged['n']['cerebras'], 4)
                self.assertEqual(merged['n']['mistral'], 1)
                self.assertEqual(merged['token_usage']['cloudflare/model-a']['requests'], 3)
                self.assertEqual(merged['token_usage']['cloudflare/model-a']['total_tokens'], 350)
                self.assertEqual(merged['token_usage']['requesty/model-b']['total_tokens'], 80)
                self.assertFalse(common.merge_worker_usage(artifact, baseline, 123))
                merged_again = json.loads((common.ROOT / 'usage.json').read_text())
                self.assertEqual(merged_again['n'], merged['n'])
                self.assertEqual(merged_again['token_usage'], merged['token_usage'])
        finally:
            common.ROOT = old_root

    def test_usage_baseline_is_installed_for_worker(self):
        old_root = common.ROOT
        try:
            with tempfile.TemporaryDirectory() as td:
                common.ROOT = Path(td)
                common.ROOT.mkdir(exist_ok=True)
                import datetime
                today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
                baseline = {'date': today, 'n': {'openrouter': 6}}
                (common.ROOT / 'usage.json').write_text(json.dumps({'date': today, 'n': {'openrouter': 99}}))
                self.assertTrue(common.apply_usage_baseline(baseline))
                self.assertEqual(json.loads((common.ROOT / 'usage.json').read_text())['n']['openrouter'], 6)
        finally:
            common.ROOT = old_root


    def test_worker_voice_artifact_keeps_only_audio_and_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            for name in ('a00.mp3', 'narration.mp3', 'audio_manifest.json', 'result.json', 'usage.json', 'clip.mp4', 'subs.ass'):
                (out / name).write_text('x')
            worker._remove_heavy_files(out, 'voice')
            self.assertTrue((out / 'a00.mp3').exists())
            self.assertTrue((out / 'narration.mp3').exists())
            self.assertTrue((out / 'audio_manifest.json').exists())
            self.assertTrue((out / 'result.json').exists())
            self.assertFalse((out / 'clip.mp4').exists())
            self.assertFalse((out / 'subs.ass').exists())

    def test_worker_render_artifact_keeps_preview_not_source_audio(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            for name in ('preview.mp4', 'final.mp4', 'a00.mp3', 'narration.mp3', 'result.json', 'usage.json'):
                (out / name).write_text('x')
            worker._remove_heavy_files(out, 'render')
            self.assertTrue((out / 'preview.mp4').exists())
            self.assertTrue((out / 'result.json').exists())
            self.assertFalse((out / 'final.mp4').exists())
            self.assertFalse((out / 'a00.mp3').exists())
            self.assertFalse((out / 'narration.mp3').exists())


    def test_short_video_duration_enforces_minimum_and_maximum(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'video.mp4'
            path.write_bytes(b'x' * 100001)
            good = types.SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({
                'format': {'duration': '74.9'},
                'streams': [{'codec_type': 'video', 'width': 1080, 'height': 1920, 'r_frame_rate': '30/1'}, {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2}],
            }))
            with patch('pipeline.subprocess.run', return_value=good):
                self.assertAlmostEqual(pipeline.verify_video(path, 62, 75), 74.9)
            too_short = types.SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({
                'format': {'duration': '61.9'},
                'streams': [{'codec_type': 'video', 'width': 1080, 'height': 1920, 'r_frame_rate': '30/1'}, {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2}],
            }))
            with patch('pipeline.subprocess.run', return_value=too_short):
                with self.assertRaises(RuntimeError):
                    pipeline.verify_video(path, 62, 75)
            too_long = types.SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({
                'format': {'duration': '75.1'},
                'streams': [{'codec_type': 'video'}, {'codec_type': 'audio'}],
            }))
            with patch('pipeline.subprocess.run', return_value=too_long):
                with self.assertRaises(RuntimeError):
                    pipeline.verify_video(path, 62, 75)



    def test_ensure_private_restores_video_after_ambiguous_publish(self):
        class FakeResponse:
            def __init__(self, data):
                self.data = data

            def execute(self):
                return self.data

        class FakeVideos:
            def __init__(self):
                self.status = {'privacyStatus': 'public', 'embeddable': True}
                self.updated = None

            def list(self, **kwargs):
                return FakeResponse({'items': [{'status': dict(self.status)}]})

            def update(self, **kwargs):
                self.updated = kwargs['body']['status']
                self.status = dict(self.updated)
                return FakeResponse({})

        class FakeYoutube:
            def __init__(self):
                self.api = FakeVideos()

            def videos(self):
                return self.api

        fake = FakeYoutube()
        with patch.object(yt, 'ensure_private', self.original['ensure_private']), \
             patch.object(yt, 'client', return_value=fake):
            result = yt.ensure_private('video-public-after-timeout')
        self.assertEqual(result, 'private')
        self.assertEqual(fake.api.updated['privacyStatus'], 'private')
        self.assertTrue(fake.api.updated['embeddable'])

    def test_youtube_upload_writes_private_receipt_and_job_marker(self):
        class FakeRequest:
            def next_chunk(self):
                return None, {'id': 'youtube-video-123'}

        class FakeVideos:
            def __init__(self):
                self.body = None

            def insert(self, **kwargs):
                self.body = kwargs['body']
                return FakeRequest()

        class FakeYoutube:
            def __init__(self):
                self.video_api = FakeVideos()

            def videos(self):
                return self.video_api

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'final.mp4'
            path.write_bytes(b'video')
            receipt = Path(td) / 'upload_receipt.json'
            fake = FakeYoutube()
            with patch.object(yt, 'client', return_value=fake), patch.object(yt, 'MediaFileUpload', return_value=object()):
                video_id = yt.upload(path, {'title': 'Test title', 'description': 'Description', 'tags': ['tech']},
                                     {'synthetic_disclosure': True}, job_id='abc123',
                                     receipt_path=receipt, duration_seconds=68.25)
            self.assertEqual(video_id, 'youtube-video-123')
            data = json.loads(receipt.read_text(encoding='utf-8'))
            self.assertEqual(data['video_id'], video_id)
            self.assertEqual(data['job_id'], 'abc123')
            self.assertEqual(data['privacy_status'], 'private')
            self.assertEqual(data['seconds'], 68.25)
            self.assertIn('mza_job_abc123', fake.video_api.body['snippet']['tags'])
            self.assertEqual(fake.video_api.body['status']['privacyStatus'], 'private')


    def test_video_quality_rejects_wrong_resolution_and_low_fps(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'video.mp4'
            path.write_bytes(b'x' * 100001)
            wrong = types.SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({
                'format': {'duration': '68'},
                'streams': [{'codec_type': 'video', 'width': 720, 'height': 1280, 'r_frame_rate': '24/1'},
                            {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2}],
            }))
            with patch('pipeline.subprocess.run', return_value=wrong):
                with self.assertRaises(RuntimeError):
                    pipeline.verify_video(path, 62, 75, 1080, 1920, 29.5)


    def test_video_quality_rejects_low_fps_when_resolution_is_correct(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'video.mp4'
            path.write_bytes(b'x' * 100001)
            low_fps = types.SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({
                'format': {'duration': '68'},
                'streams': [{'codec_type': 'video', 'width': 1080, 'height': 1920, 'r_frame_rate': '24/1'},
                            {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2}],
            }))
            with patch('pipeline.subprocess.run', return_value=low_fps):
                with self.assertRaises(RuntimeError):
                    pipeline.verify_video(path, 62, 75, 1080, 1920, 29.5)

    def test_failed_worker_cleanup_preserves_upload_receipt_and_preview(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            for name in ('upload_receipt.json', 'preview.mp4', 'result.json', 'usage.json', 'final.mp4'):
                (out / name).write_text('x')
            worker._remove_heavy_files(out, 'failed')
            self.assertTrue((out / 'upload_receipt.json').exists())
            self.assertTrue((out / 'preview.mp4').exists())
            self.assertFalse((out / 'final.mp4').exists())

    def test_worker_does_not_write_shared_state(self):
        source = (ROOT / 'src' / 'worker.py').read_text(encoding='utf-8')
        self.assertNotIn('common.persist(', source)
        self.assertNotIn('common.save_state(', source)


class TopicRegistryTests(unittest.TestCase):
    def test_registry_preserves_first_match_and_indexes_new_titles(self):
        first, second = {'title': 'A'}, {'title': 'a', 'status': 'deferred'}
        state = {'topic_registry': [first, second],
                 'history': ['A', 'B', {'title': 'b', 'angle': 'new'}]}
        with patch.object(send_topics, '_normalise', wraps=send_topics._normalise) as normalize:
            registry = send_topics._registry(state)
            self.assertLessEqual(normalize.call_count, 5)
        self.assertEqual(first['status'], 'used')
        self.assertEqual(second['status'], 'deferred')
        self.assertEqual(len(registry), 3)
        self.assertEqual(registry[2]['angle'], 'new')

    def test_failed_topic_selection_reuses_trends(self):
        cfg = {'channel_name': 'channel', 'niche': 'tech'}
        with patch.object(send_topics, '_gather_news', return_value=[]), \
                patch.object(send_topics, '_gather_trends', return_value='trend') as trends, \
                patch.object(send_topics.llm, 'ask_json', return_value=[{'source_id': 1}]*5) as ask, \
                patch.object(poll.tg, 'send'):
            self.assertFalse(send_topics.offer_topics('short', cfg, {}))
        self.assertEqual(ask.call_count, 3)
        trends.assert_called_once_with(cfg)

    def test_topic_statuses_are_persistent_and_deferred_is_not_blocked(self):
        state = common._default_state()
        topic = {'title': 'Wi-Fi 7 Explained', 'angle': 'How multi-link operation works'}
        send_topics.set_topic_status(state, topic, 'deferred')
        self.assertEqual(state['topic_registry'][0]['status'], 'deferred')
        send_topics.set_topic_status(state, topic, 'used')
        self.assertEqual(state['topic_registry'][0]['status'], 'used')
        send_topics.set_topic_status(state, topic, 'rejected')
        self.assertEqual(state['topic_registry'][0]['status'], 'rejected')

    def test_fuzzy_duplicate_detects_rephrased_title(self):
        blocked = [{'title': 'Wi-Fi 7 Explained: What Changes in Your Home Network'}]
        candidate = {'title': 'What WiFi 7 Changes for Home Networks'}
        self.assertTrue(send_topics._is_fuzzy_duplicate(candidate, blocked))


    def test_unstarted_current_intent_is_not_marked_used(self):
        state = common._default_state()
        state['current'] = {'id': 'job-unstarted', 'topic': {'title': 'Not Dispatched Yet'},
                            'generation_started': False, 'status': 'queued_draft'}
        registry = send_topics._registry(state)
        self.assertFalse(any(x['title'] == 'Not Dispatched Yet' for x in registry))

    def test_current_topic_with_confirmed_worker_is_marked_used(self):
        state = common._default_state()
        state['current'] = {'id': 'job-running', 'topic': {'title': 'Actually Running'},
                            'generation_started': False, 'status': 'worker_draft'}
        state['worker'] = {'job_id': 'job-running', 'run_id': 123, 'mode': 'draft'}
        registry = send_topics._registry(state)
        self.assertTrue(any(x['title'] == 'Actually Running' and x['status'] == 'used' for x in registry))

    def test_unstarted_queued_topic_is_not_marked_used(self):
        state = common._default_state()
        state['queue'] = [{'id': 'q1', 'topic': {'title': 'Not Started Yet'}, 'generation_started': False}]
        registry = send_topics._registry(state)
        self.assertFalse(any(x['title'] == 'Not Started Yet' for x in registry))

    def test_topic_registry_migrates_failed_current_job_to_used(self):
        state = common._default_state()
        state['current'] = {'status': 'failed', 'topic': {'title': 'Previously Started Topic', 'angle': 'Angle'}}
        registry = send_topics._registry(state)
        self.assertEqual(registry[0]['status'], 'used')



class ApprovedContentRuleTests(unittest.TestCase):
    def test_topic_proposal_requires_exactly_five_visualized_topics(self):
        topics = [{'title': 'Topic %d' % i, 'angle': 'Angle', 'visual_idea': 'microchip closeup',
                   'visual_type': 'realistic'} for i in range(5)]
        self.assertTrue(send_topics._topics_ok({'topics': topics}))
        self.assertFalse(send_topics._topics_ok({'topics': topics[:4]}))

    def test_invalid_news_source_id_is_rejected_not_converted_to_evergreen(self):
        self.assertIsNone(send_topics._attach_source({'title': 'Bad source', 'source_id': 99}, []))
        evergreen = send_topics._attach_source({'title': 'Evergreen', 'source_id': None}, [])
        self.assertEqual(evergreen['kind'], 'evergreen')

    def test_short_script_requires_five_seo_phrases_and_eight_to_twelve_tags(self):
        import pipeline
        scenes = ([{'role': 'opening_hook', 'narration': 'Ten surprising facts.', 'visual_query': 'computer circuit', 'visual_type': 'infographic'}] +
                  [{'role': 'body', 'narration': 'A short line.', 'visual_query': 'computer circuit', 'visual_type': 'infographic'}] +
                  [{'role': 'mid_hook', 'narration': 'But there is a twist.', 'visual_query': 'circuit board', 'visual_type': 'animated'}] +
                  [{'role': 'body', 'narration': 'A short line.', 'visual_query': 'computer circuit', 'visual_type': 'infographic'} for _ in range(2)] +
                  [{'role': 'audience_question', 'narration': 'What do you think? Tell us in the comments.', 'visual_query': 'person thinking', 'visual_type': 'realistic'},
                   {'role': 'final_cta', 'narration': 'Like, subscribe and share with friends.', 'visual_query': 'social media', 'visual_type': 'animated'}])
        valid = {'title': 'Test', 'description': 'Description', 'keywords': ['one', 'two', 'three', 'four', 'five'],
                 'tags': ['t%d' % i for i in range(8)], 'scenes': scenes}
        self.assertTrue(pipeline._script_ok(valid))
        valid['keywords'] = ['one']
        self.assertFalse(pipeline._script_ok(valid))

    def test_long_outline_requires_exactly_six_chapters(self):
        import long_form
        outline = {'title': 'Test', 'description': 'Description',
                   'keywords': ['one', 'two', 'three', 'four', 'five'],
                   'tags': ['t%d' % i for i in range(8)],
                   'chapters': [{'title': 'Chapter %d' % i, 'goal': 'Explain'} for i in range(6)]}
        self.assertTrue(long_form._outline_ok(outline))
        outline['chapters'].pop()
        self.assertFalse(long_form._outline_ok(outline))

    def test_video_provider_registry_rejects_unverified_paid_provider(self):
        from video_providers import ProviderRegistry
        class PaidProvider:
            name = 'paid'
            free_only = False
        with self.assertRaises(ValueError):
            ProviderRegistry().register(PaidProvider())

    def test_brand_palette_has_valid_ass_colour(self):
        from visual_style import PALETTE, ass_colour
        self.assertEqual(ass_colour(PALETTE['accent']), '&H00F8BD38')


    def test_narration_word_counter_handles_scene_list_and_bounds(self):
        import pipeline
        data = {'scenes': [{'narration': 'One two three.'}, {'narration': 'Four five.'}]}
        self.assertEqual(pipeline._narration_words(data), 5)

    def test_llm_provider_uses_only_hardcoded_free_model_allowlist(self):
        import pipeline
        cfg = {'llm_providers': [{'name': 'openrouter', 'free_tier_only': True,
                                  'key_env': 'OPENROUTER_API_KEY', 'base_url': 'https://openrouter.ai/api/v1',
                                  'models': ['openrouter/free', 'not-approved-model']}]}
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'test-key'}):
            providers = pipeline.llm.active_providers(cfg)
        self.assertEqual(providers, [])

    def test_palette_can_be_overridden_without_code_changes(self):
        from visual_style import get_palette
        palette = get_palette({'visual_style': {'accent': '#FF00AA'}})
        self.assertEqual(palette['accent'], '#FF00AA')


    def test_numbered_opening_and_mid_hook_timing_are_validated(self):
        scenes = [
            {'role': 'opening_hook', 'narration': 'Ten seconds can change everything.'},
            {'role': 'body', 'narration': 'The explanation continues.'},
            {'role': 'mid_hook', 'narration': 'But here is the surprising part.'},
            {'role': 'body', 'narration': 'More detail.'},
            {'role': 'audience_question', 'narration': 'What would you choose? Tell us in the comments.'},
            {'role': 'final_cta', 'narration': 'Like, subscribe and share with friends.'},
        ]
        self.assertTrue(pipeline._script_roles_ok(scenes))
        scenes[-1]['narration'] = 'Please like and subscribe.'
        self.assertFalse(pipeline._script_roles_ok(scenes))
        scenes[-1]['narration'] = 'Like, subscribe and share with friends.'
        self.assertTrue(pipeline._starts_with_number('10 hours changed the result.'))
        self.assertFalse(pipeline._starts_with_number('Imagine ten hours changed the result.'))
        self.assertEqual(pipeline._mid_hook_start(scenes, [12, 18, 10, 10, 8, 5]), 30.0)
        scenes[0]['narration'] = 'Imagine ten seconds.'
        self.assertFalse(pipeline._script_roles_ok(scenes))

    def test_long_chapters_enforce_opening_and_ending_roles(self):
        import long_form
        first = {'paragraphs': [
            {'role': 'opening_hook', 'narration': 'Five devices changed this.', 'visual_query': 'device closeup'},
            {'role': 'body', 'narration': 'The explanation continues.', 'visual_query': 'device circuit'},
            {'role': 'body', 'narration': 'More detail.', 'visual_query': 'technology lab'},
        ]}
        last = {'paragraphs': [
            {'role': 'body', 'narration': 'The result matters.', 'visual_query': 'screen closeup'},
            {'role': 'audience_question', 'narration': 'Would you use it? Share your answer in the comments.', 'visual_query': 'person using device'},
            {'role': 'final_cta', 'narration': 'Like, subscribe and share with friends.', 'visual_query': 'social media'},
        ]}
        self.assertTrue(long_form._chapter_ok(first, 0))
        self.assertTrue(long_form._chapter_ok(last, 5))
        first['paragraphs'][0]['narration'] = 'Here are five devices.'
        self.assertFalse(long_form._chapter_ok(first, 0))

    def test_coral_colour_is_applied_to_closing_caption_segment(self):
        import subs
        from visual_style import get_palette, ass_colour
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'captions.ass'
            palette = get_palette({})
            self.assertEqual(ass_colour(palette['accent_secondary']), '&H00658AFF')
            subs.build_ass([('Question', 0.0, 0.4), ('CTA', 1.0, 1.4)], path,
                           1080, 1920, 72, 500, palette=palette, coral_ranges=[(0.8, 2.0)])
            self.assertIn('&H00658AFF', path.read_text(encoding='utf-8'))


    def test_long_mid_hook_is_in_fourth_chapter_and_at_actual_video_midpoint(self):
        import long_form
        opening = {'paragraphs': [
            {'role': 'opening_hook', 'narration': 'Five devices changed this.', 'visual_query': 'device closeup'},
            {'role': 'body', 'narration': 'The explanation continues.', 'visual_query': 'device circuit'},
            {'role': 'body', 'narration': 'More detail follows.', 'visual_query': 'technology lab'},
        ]}
        midpoint = {'paragraphs': [
            {'role': 'mid_hook', 'narration': 'But the biggest surprise comes next.', 'visual_query': 'device reveal'},
            {'role': 'body', 'narration': 'Here is why it matters.', 'visual_query': 'computer network'},
            {'role': 'body', 'narration': 'One more mechanism.', 'visual_query': 'circuit board'},
        ]}
        regular = {'paragraphs': [
            {'role': 'body', 'narration': 'A new detail.', 'visual_query': 'technology closeup'},
            {'role': 'body', 'narration': 'Another detail.', 'visual_query': 'computer screen'},
            {'role': 'body', 'narration': 'The final explanation.', 'visual_query': 'digital system'},
        ]}
        ending = {'paragraphs': [
            {'role': 'body', 'narration': 'The result matters.', 'visual_query': 'screen closeup'},
            {'role': 'audience_question', 'narration': 'Would you use it? Share your answer in the comments.', 'visual_query': 'person using device'},
            {'role': 'final_cta', 'narration': 'Like, subscribe and share with friends.', 'visual_query': 'social media'},
        ]}
        self.assertTrue(long_form._chapter_ok(opening, 0))
        self.assertTrue(long_form._chapter_ok(midpoint, 3))
        self.assertTrue(long_form._chapter_ok(regular, 1))
        self.assertTrue(long_form._chapter_ok(ending, 5))
        self.assertFalse(long_form._chapter_ok(midpoint, 0))
        scenes = (opening['paragraphs'] + regular['paragraphs'] * 2 +
                  midpoint['paragraphs'] + regular['paragraphs'] + ending['paragraphs'])
        self.assertTrue(pipeline._script_roles_ok(scenes))
        durs = [30, 30, 30] + [30] * 6 + [30, 30, 30] + [30] * 3 + [30, 30, 30]
        total = sum(durs)
        start = pipeline._mid_hook_start(scenes, durs)
        self.assertEqual(start, 270.0)
        self.assertAlmostEqual(start / total, 0.5)
        self.assertTrue(0.45 <= start / total <= 0.55)
        off_center = [30] * len(durs)
        off_center[0] = 150
        bad_start = pipeline._mid_hook_start(scenes, off_center)
        self.assertFalse(0.45 <= bad_start / sum(off_center) <= 0.55)


class LLMFallbackTests(unittest.TestCase):
    def test_opaque_router_is_disabled(self):
        import llm
        cfg = {'llm_providers': [
            {'name': 'cerebras', 'free_tier_only': True, 'key_env': 'CEREBRAS_API_KEY',
             'base_url': 'https://api.cerebras.ai/v1', 'models': ['gpt-oss-120b']},
            {'name': 'openrouter', 'free_tier_only': True, 'key_env': 'OPENROUTER_API_KEY',
             'base_url': 'https://openrouter.ai/api/v1', 'models': ['openrouter/free']},
        ]}
        with patch.dict(os.environ, {'CEREBRAS_API_KEY': 'c-key', 'OPENROUTER_API_KEY': 'or-key'}):
            providers = llm.active_providers(cfg)
        self.assertEqual(providers, [])

    def test_router_retries_invalid_completion_and_accepts_valid_json(self):
        import llm
        provider = {'name': 'openrouter', 'models': ['openrouter/free']}
        expected = {'ok': True}
        with patch.object(llm, '_try_model',
                          side_effect=[llm._Skip("ответ не подошёл: ValueError('пустой ответ')"), expected]) as attempt:
            result = llm._ask_provider(provider, 'prompt', 0.2, 100, lambda data: data.get('ok'))
        self.assertEqual(result, expected)
        self.assertEqual(attempt.call_count, 2)

    def test_router_requests_no_reasoning_and_reports_token_exhaustion(self):
        import llm
        response = type('Response', (), {
            'status_code': 200,
            'json': lambda self: {
                'id': 'gen-test-123',
                'model': 'example/free',
                'provider': 'example-provider',
                'choices': [{'finish_reason': 'length', 'message': {'content': None}}],
                'usage': {'completion_tokens_details': {'reasoning_tokens': 6000}},
            },
        })()
        with patch.object(llm, '_spend'), patch.object(llm, '_record_token_usage'), \
                patch.object(llm._session, 'post', return_value=response) as post:
            with self.assertRaises(llm._Skip) as raised:
                llm._try_model({'name': 'openrouter', 'key': 'test', 'base': 'https://example.test'},
                               'openrouter/free', 'prompt', 0.2, 6000, None)
        self.assertIn('лимит токенов', str(raised.exception))
        self.assertIn('reasoning_tokens=6000', str(raised.exception))
        self.assertIn('generation_id=gen-test-123', str(raised.exception))
        self.assertEqual(post.call_args_list[0].kwargs['json']['reasoning'], {'effort': 'none'})
        self.assertEqual(post.call_args_list[-1].kwargs['json']['reasoning'], {'effort': 'none'})
        self.assertEqual(post.call_count, 1)

    def test_router_retries_empty_warmup_only_once(self):
        import llm
        provider = {'name': 'openrouter', 'models': ['openrouter/free']}
        with patch.object(llm, '_try_model',
                          side_effect=[llm._Skip("ответ не подошёл: пустой ответ"), llm._Skip("ответ не подошёл: пустой ответ")]) as attempt:
            with self.assertRaises(RuntimeError):
                llm._ask_provider(provider, 'prompt', 0.2, 100, None)
        self.assertEqual(attempt.call_count, 2)

    def test_router_does_not_retry_rate_limit_as_invalid_json(self):
        import llm
        provider = {'name': 'openrouter', 'models': ['openrouter/free']}
        with patch.object(llm, '_try_model', side_effect=llm._Skip('повторные лимиты 429')) as attempt:
            with self.assertRaises(RuntimeError):
                llm._ask_provider(provider, 'prompt', 0.2, 100, None)
        self.assertEqual(attempt.call_count, 1)


if __name__ == '__main__':
    unittest.main()
