import json
import subprocess
import sys
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from test_core import QueueFlowTests, common, poll


class AsyncTopics(TestCase):
    setUp = QueueFlowTests.setUp
    tearDown = QueueFlowTests.tearDown
    def command(self, text, state):
        poll.handle({'message': {'chat': {'id': 123}, 'text': text}}, {}, state)

    def test_status_and_stop_while_slow_topic_process_runs(self):
        state = common._default_state()
        notices = []
        with patch.object(poll.tg, 'send', side_effect=lambda text, *args: notices.append(text)), patch.object(
                poll.common, 'merge_worker_usage'):
            start = time.monotonic()
            self.command('/short', state)
            ack = time.monotonic() - start
            request = state['topic_request']
            self.command('/short', state)
            self.assertEqual(state['topic_request'], request)
            spawn = subprocess.Popen
            with patch.object(poll.TopicTask.__init__.__globals__['subprocess'], 'Popen',
                              side_effect=lambda *args, **kw: spawn([sys.executable, '-c', 'import time; time.sleep(5)'], **kw)):
                task = poll._tick_topics({}, state, None)
            try:
                start = time.monotonic()
                self.command('/status', state)
                self.assertIn('Подбор тем: идёт', notices[-1])
                self.command('/stop', state)
                controls = time.monotonic() - start
                self.assertIsNone(task.process.poll())
                self.assertIsNone(poll._tick_topics({}, state, task))
                self.assertIsNone(state.get('proposal'))
                self.assertIsNone(state.get('topic_request'))
                self.assertIn('Команда получена', notices[0])
                print(f'ACK {ack:.4f}s, status and Stop {controls:.4f}s, simulated compute 5s cancelled')
            finally:
                task.close()

    def test_scheduled_request_recovers_and_commits_once(self):
        state = common._default_state()
        poll._request_topics('long', state, scheduled=True)
        self.assertEqual(state['scheduled_offers']['formats'], ['long'])
        restored = json.loads(json.dumps(state))
        request = restored['topic_request']
        fake = Mock(request=request)
        fake.process.poll.return_value = 0
        fake.result.return_value = {'id': request['id'], 'topics': [
            {'title': str(i), 'angle': 'test', 'visual_idea': 'test'} for i in range(5)]}
        with patch.object(poll, 'TopicTask', return_value=fake) as launch, patch.object(
                poll.common, 'merge_worker_usage'), patch.object(poll.send_topics, 'send_proposal') as delivery:
            task = poll._tick_topics({}, restored, None)
            launch.assert_called_once()
            self.assertEqual(task.request, request)
            start = time.monotonic()
            self.assertIsNone(poll._tick_topics({}, restored, task))
            print(f'Ready result to delivery {time.monotonic()-start:.4f}s')
            self.assertEqual(restored['proposal']['id'], request['id'])
            self.assertIsNone(poll._tick_topics({}, restored, task))
            delivery.assert_called_once()

    def test_restart_and_new_request_discard_old_result(self):
        state = common._default_state()
        self.command('/short', state)
        fake = Mock(request=state['topic_request'])
        fake.process.poll.return_value = 0
        self.command('/restart', state)
        self.command('/long', state)
        self.assertNotEqual(state['topic_request']['id'], fake.request['id'])
        with patch.object(poll, 'TopicTask'), patch.object(poll.common, 'merge_worker_usage'):
            poll._tick_topics({}, state, fake)
        fake.result.assert_not_called()
        self.assertIsNone(state['proposal'])



    def test_sidecar_and_telegram_report_truncation_without_raw_error(self):
        from pathlib import Path
        import tempfile
        import topic_task

        state = common._default_state()
        with patch.object(poll.tg, 'send') as send, tempfile.TemporaryDirectory() as tmp:
            self.command('/short', state)
            request = state['topic_request']
            folder = Path(tmp)
            (folder / 'input.json').write_text(json.dumps(
                {'request': request, 'cfg': {}, 'baseline': {}}))
            with patch.object(topic_task.send_topics.llm, 'USAGE_FILE'), \
                 patch.object(topic_task.send_topics, 'collect_topics', side_effect=RuntimeError(
                     'ответ обрезан лимитом генерации: private response payload')):
                topic_task.main(folder)
            result = json.loads((folder / 'result.json').read_text())
            self.assertEqual(result, {'id': request['id'], 'topics': [], 'error': 'truncated'})
            task = Mock(request=request, path=folder)
            task.process.poll.return_value = 0
            task.result.return_value = result
            with patch.object(poll.common, 'merge_worker_usage'):
                self.assertIsNone(poll._tick_topics({}, state, task))
            self.assertIn('ИИ не успел вернуть полный список', send.call_args.args[0])
            self.assertNotIn('private response payload', send.call_args.args[0])


del QueueFlowTests
