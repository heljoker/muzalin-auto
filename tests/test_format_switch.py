from unittest.mock import patch
import unittest

import test_core as core
from test_core import common, poll


class FormatSwitch(unittest.TestCase):
    setUp = core.QueueFlowTests.setUp
    tearDown = core.QueueFlowTests.tearDown
    callback = core.QueueFlowTests.callback

    def test_old_proposal_cannot_queue_wrong_format(self):
        for old, new, button in [('long', 'short', common.BTN_SHORT), ('short', 'long', common.BTN_LONG)]:
            with self.subTest(old=old):
                state = common._default_state()
                topics = [dict(title='A', angle='B')]
                poll.send_topics.apply_proposal(old, state, topics, 'previous')
                state['proposal']['selected'] = [0]
                with patch.object(poll.send_topics, 'send_proposal') as send:
                    poll.on_message({'chat': {'id': 123}, 'text': button}, {}, state)
                    send.assert_not_called()
                poll.on_callback(self.callback('queue:previous'), {}, state)
                self.assertFalse(state['queue'])
                self.assertIsNone(state['proposal'])
                req = state['topic_request']
                self.assertEqual(req['kind'], new)
                poll.send_topics.apply_proposal(new, state, topics, req['id'])
                state.pop('topic_request')
                state['proposal']['selected'] = [0]
                cb = self.callback('queue:' + req['id'])
                cb['id'] = 'next'
                poll.on_callback(cb, {}, state)
                self.assertEqual([x['kind'] for x in state['queue']], [new])

    def test_pending_schedule_can_be_replaced_but_active_job_cannot(self):
        state = common._default_state()
        poll._request_topics('long', state, scheduled=True)
        old = state['topic_request']
        poll._request_topics('short', state)
        self.assertNotEqual(old['id'], state['topic_request']['id'])
        self.assertEqual(state['topic_request']['kind'], 'short')
        state.pop('topic_request')
        state['current'] = {'kind':'long', 'status':'failed'}
        poll._request_topics('short', state)
        self.assertFalse(state.get('topic_request'))
        self.assertEqual(state['current']['kind'], 'long')
