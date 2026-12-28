"""Exercise the production handlers with isolated Telegram, Git and Actions."""
import importlib.util
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch


class AsyncDispatch(unittest.TestCase):
    def setUp(self):
        deps = {k: Mock() for k in 'common llm long_form pipeline send_topics topic_task tg requests yt'.split()}
        deps['common'].env.return_value = '42'
        deps['common'].NL = '\n'
        deps['common'].usage_snapshot.return_value = {}
        spec = importlib.util.spec_from_file_location('offline_poll', Path(__file__).resolve().parents[1] / 'src/poll.py')
        self.p = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, deps):
            spec.loader.exec_module(self.p)
        env = patch.dict(os.environ, TELEGRAM_OWNER_ID='', POLL_MINUTES='0')
        env.start()
        self.addCleanup(env.stop)
        self.job = dict(id='j', status='await_script_approval', script_revision=2, topic={'title': 'demo'})
        self.state = dict(current=self.job, queue=[])
        self.started = threading.Event()
        self.release = threading.Event()
        self.addCleanup(self.p._dispatch_pool.shutdown)
        self.addCleanup(self.release.set)
        self.p.common.dispatch_worker.side_effect = self.blocked
        self.p._clear_inline_buttons = Mock()

    def blocked(self, mode, snapshot):
        self.snapshot = snapshot
        self.started.set()
        if not self.release.wait(5):
            raise TimeoutError()
        return 123

    def update(self, n, text, button=False):
        msg = {'chat': {'id': 42}, 'from': {'id': 42}, 'text': text}
        event = {'callback_query': dict(message=msg, data=text, id=str(n), **{'from': msg['from']})} if button else {'message': msg}
        self.p.consume_update(dict(event, update_id=n), {}, self.state)

    def finish(self):
        self.release.set()
        self.p._dispatch[1].result(timeout=2)
        self.p._tick_dispatch(self.state)

    def test_commands_while_pending(self):
        p = self.p
        times = {}
        p.tg.answer_callback.side_effect = lambda _: times.setdefault('ack', time.monotonic())
        def persist(message):
            if message == 'job: worker queued':
                self.assertFalse(self.started.is_set())
                self.assertTrue(self.job['dispatch_request_id'])
                time.sleep(.05)
        p.common.persist.side_effect = persist
        start = time.monotonic()
        self.update(1, 'approve_script:j:2', True)
        self.assertTrue(self.started.wait(1))
        ready = time.monotonic()
        self.assertLess(times['ack'], ready - .045)
        self.update(1, 'approve_script:j:2', True)
        self.update(2, 'approve_script:j:2', True)
        self.update(3, '/status')
        self.assertIn('ожидаю ID', p.tg.send.call_args.args[0])
        self.update(4, '/restart')
        self.update(5, '/stop')
        self.update(6, '/restart')
        self.update(7, '/confirm_no_worker')
        self.assertTrue(self.state['control']['stop_pending'])
        self.assertFalse(p._dispatch[1].done())
        self.assertLess(time.monotonic() - ready, 1)
        print('mock ms: ACK %.2f ready %.2f pending commands %.2f' %
              ((times['ack']-start)*1000, (ready-start)*1000, (time.monotonic()-ready)*1000))
        p.common.cancel_worker.assert_not_called()
        self.finish()
        p.common.dispatch_worker.assert_called_once()
        p.common.cancel_worker.assert_called_once_with(123)
        self.assertTrue(self.state['control']['stopped'])
        self.assertEqual(self.state['worker']['run_id'], 123)
        p.yt.publish.assert_not_called()

    def test_draft_confirmed_only_after_receipt(self):
        self.state.update(current=None, queue=[self.job])
        self.p._start_next(self.state)
        self.p.send_topics.set_topic_status.assert_not_called()
        self.finish()
        self.p.send_topics.set_topic_status.assert_called_once_with(self.state, self.job['topic'], 'used')
        self.assertTrue(self.job['generation_started'])

    def test_stale_revision_isolated(self):
        self.update(1, 'approve_script:j:2', True)
        self.job['script_revision'] += 1
        self.job['topic']['title'] = 'changed'
        self.finish()
        self.assertEqual(self.snapshot['topic']['title'], 'demo')
        self.assertFalse(self.state.get('worker'))
        self.assertTrue(self.state['control']['dispatch_uncertain'])
        self.p.common.cancel_worker.assert_not_called()

    def test_lost_reply(self):
        self.p.common.dispatch_worker.side_effect = TimeoutError()
        self.update(1, 'approve_script:j:2', True)
        with self.assertRaises(TimeoutError):
            self.p._dispatch[1].result(timeout=2)
        self.p._tick_dispatch(self.state)
        self.update(2, '/restart')
        self.p._resume_current(self.state)
        self.p.common.dispatch_worker.assert_called_once()
        self.assertEqual(self.job['status'], 'dispatch_uncertain')

    def test_crash_after_intent(self):
        self.job.update(status='worker_voice', worker_mode='voice', dispatch_request_id='saved')
        self.state['control'] = dict(stopped=True, stop_pending=True)
        self.p.load_state.return_value = self.state
        self.p.tg.get_updates.return_value = []
        self.p.main()
        self.update(1, '/restart')
        self.assertTrue(self.state['control']['dispatch_uncertain'])
        self.assertTrue(self.state['control']['stop_pending'])
        self.p.common.dispatch_worker.assert_not_called()

    def test_unpersisted_intent(self):
        self.p.common.persist.side_effect = lambda msg: msg != 'job: worker queued'
        self.update(1, 'approve_script:j:2', True)
        self.p.common.dispatch_worker.assert_not_called()
        self.assertIsNone(self.p._dispatch)

    def test_single_poll_loop_services_stop_before_receipt(self):
        p = self.p
        p.load_state.return_value = self.state
        self.job['status'] = 'queued_voice'
        timeouts = []
        def updates(offset, timeout):
            timeouts.append(timeout)
            if len(timeouts) == 1:
                return []
            if len(timeouts) == 2:
                return [dict(update_id=1, message={'text': '/stop', 'from': {'id': 42}, 'chat': {'id': 42}})]
            self.assertTrue(self.state['control']['stop_pending'])
            self.release.set()
            p._dispatch[1].result(timeout=2)
            return []
        p.tg.get_updates.side_effect = updates
        with patch.dict(os.environ, POLL_MINUTES='0.000000001'):
            p.main()
        self.assertEqual(timeouts, [25, 2, 2])
        p.common.cancel_worker.assert_called_once_with(123)
        p.common.dispatch_worker.assert_called_once()
        p.common.worker_status.assert_not_called()
