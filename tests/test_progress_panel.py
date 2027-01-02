"""Only outbound bot notices are eligible for cleanup. No Telegram traffic."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from test_core import poll
import progress_panel as panel
import tg


def notice(mid, chat=42):
    return {'chat': {'id': chat}, 'from': {'is_bot': True}, 'message_id': mid}


class ProgressPanel(TestCase):
    def setUp(self):
        self.state = {'current': {'status': 'worker_voice', 'topic': {'title': 'Motor'}}}
        self.client = Mock()
        self.client.send.side_effect = [notice(10), notice(11), notice(12)]
        self.log = Mock()

    def update(self, text, **kwargs):
        return panel.update(self.state, text, self.client, '42', self.log, **kwargs)

    def test_edit_once_after_restart_then_clear(self):
        self.update('first')
        self.state = json.loads(json.dumps(self.state))
        self.update('second')
        self.update('second')
        self.client.send.assert_called_once_with('first')
        self.client.call.assert_called_once_with('editMessageText', chat_id='42', message_id=10, text='second')
        self.update('')
        self.update('')
        self.client.delete_notice.assert_called_once_with(10)

    def test_status_moves_to_bottom_only_after_success(self):
        self.update('first')
        self.client.send.side_effect = [TimeoutError(), notice(20)]
        self.update('new', replace=True)
        self.client.delete_notice.assert_not_called()
        self.assertEqual(self.state['bot_status']['id'], 10)
        self.update('new', replace=True)
        self.client.delete_notice.assert_called_once_with(10)
        self.assertEqual(self.state['bot_status']['id'], 20)

    def test_menu_not_resent_on_every_poll(self):
        self.client.send_menu.side_effect = [notice(20), notice(21)]
        self.update('menu', menu=True)
        self.update('menu', menu=True)
        self.update('status')
        self.client.send_menu.assert_called_once()
        self.update('other', menu=True, replace=True)
        self.client.delete_notice.assert_called_once_with(20)
        self.assertEqual(self.state['bot_status']['id'], 10)

    def test_no_cleanup_for_unbound_ids_or_keyboard(self):
        self.state['progress_message_id'] = 1
        self.client.send.side_effect = [notice(2, 43), dict(notice(3), reply_markup={'inline_keyboard': [[]]}),
                                        dict(notice(4), **{'from': {'is_bot': False}}), {'message_id': 5}]
        for _ in range(4):
            self.update('test', replace=True)
            self.update('')
        self.client.delete_notice.assert_not_called()

    def test_chat_change_does_not_edit_or_delete(self):
        self.update('first')
        self.client.send.side_effect = [notice(12, -123)]
        panel.update(self.state, 'changed', self.client, '-123', self.log)
        self.client.call.assert_not_called()
        self.client.delete_notice.assert_not_called()

    def test_timeout_backoff_and_definitive_missing_message(self):
        self.update('first')
        self.client.call.side_effect = [TimeoutError(), panel.MissingMessage()]
        self.update('new')
        self.update('new')
        self.client.call.assert_called_once()
        self.client.send.assert_called_once()
        self.state['notice_retry_at'] = 0
        self.update('new')
        self.assertEqual(self.state['bot_status']['id'], 11)

    def test_edit_error_classification_and_cleanup_failure(self):
        response = Mock(status_code=400)
        with patch.object(tg, 'env', return_value='42'), patch.object(tg._session, 'post', return_value=response):
            response.json.return_value = {'description': 'Bad Request: message is not modified'}
            self.assertTrue(tg.call('editMessageText'))
            response.json.return_value = {'description': 'Bad Request: message to edit not found'}
            with self.assertRaises(panel.MissingMessage):
                tg.call('editMessageText')
            with patch.object(tg, 'log') as log:
                tg.delete_notice(10)
                log.assert_called_once()

    def test_recovery_and_sanitized_failure(self):
        job = self.state['current']
        job.update(status='await_art', kind='short', art_retry_paused=True)
        self.assertIn('/recovery', panel.describe(self.state))
        job.update(status='failed', visual_recovery=True, error='SECRET', failed_stage='restore_mix')
        text = panel.describe(self.state)
        self.assertIn('Резервная графика', text)
        self.assertIn('restore_mix', text)
        self.assertNotIn('SECRET', text)

    def test_automatic_transitions_and_explicit_command(self):
        with patch.object(poll, 'tg', self.client), patch.object(poll, 'env', return_value='42'), \
             patch.object(poll, 'save_state'), patch.object(poll.common, 'persist'):
            poll._refresh_progress(self.state, {})
            self.assertIn('Озвучка', self.client.send.call_args.args[0])
            self.state['current'].update(status='await_art', art_request={'motion_review': True})
            poll._refresh_progress(self.state, {})
            self.assertIn('режиссур', self.client.call.call_args.kwargs['text'])
            poll._refresh_progress(self.state, {}, requested=True)
            self.client.delete_notice.assert_called_once_with(10)
            self.state['current'] = None
            poll._refresh_progress(self.state, {})
            self.client.delete_notice.assert_called_with(11)
            self.assertNotIn('bot_status', self.state)

    def test_recovery_keyboard_expires_on_transition_only(self):
        job = self.state['current']
        job.update(id='one', status='await_art',art_request={'key':'a'*64})
        panel.remember_prompt(self.state, notice(17), '42', job)
        self.assertFalse(panel.clear_prompt(self.state,self.client,'42'))
        job['status']='queued_render'
        self.assertTrue(panel.clear_prompt(self.state,self.client,'42'))
        self.assertFalse(panel.clear_prompt(self.state,self.client,'42'))
        self.client.delete_notice.assert_called_once_with(17)

    def test_received_keyboard_is_tracked_but_never_deleted(self):
        self.client.send.side_effect=[dict(notice(3),reply_markup={'inline_keyboard': [[]]})]
        self.update('first')
        self.update('first')
        self.client.send.assert_called_once()
        self.update('')
        self.client.delete_notice.assert_not_called()

    def test_rate_limit_deferred_once_without_sleep_or_wrong_chat(self):
        response = Mock(status_code=429)
        response.json.return_value = {'parameters': {'retry_after': 10}}
        with patch.object(tg,'_deferred_deletes',{}), patch.object(tg,'env',return_value='42') as env, \
                patch.object(tg._session,'post',return_value=response) as post, \
                patch.object(tg.time,'monotonic',return_value=1) as now, patch.object(tg.time,'sleep') as sleep:
            tg.delete_notice(30)
            tg.retry_notice_cleanup()
            post.assert_called_once()
            now.return_value=12
            tg.retry_notice_cleanup()
            now.return_value=30
            tg.retry_notice_cleanup()
            self.assertEqual(post.call_count,2)
            tg.delete_notice(31)
            env.return_value='43'
            now.return_value=45
            tg.retry_notice_cleanup()
            self.assertEqual(post.call_count,3)
            sleep.assert_not_called()
