import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import test_poll_controls

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import send_topics


class TopicCommands(unittest.TestCase):
    setUp = test_poll_controls.Controls.setUp
    event = test_poll_controls.Controls.event

    def test_owner_topic(self):
        self.state['current'] = None
        self.event('/longtopic optics', sender=51)
        self.event('/longtopic optics')
        self.assertEqual(self.state['topic_request']['kind'], 'long')
        self.assertEqual(self.state['topic_request']['query'], 'optics')

    def test_unknown_url_does_not_trigger_article_or_model(self):
        with patch.object(send_topics,'_gather_news',return_value=[]), patch.object(send_topics.tg,'send'), \
             patch.object(send_topics.news,'article_text') as read, patch.object(send_topics.llm,'ask_json') as ask:
            self.assertFalse(send_topics.offer_topics('short',{}, {}, 'https://example.invalid/x'))
            read.assert_not_called()
            ask.assert_not_called()

    def test_progress_edits_one_message_and_survives_failure(self):
        self.p.tg.send.return_value = {'message_id': 5}
        self.p._progress(self.job, 'first')
        self.p._progress(self.job, 'second')
        self.p.tg.call.assert_called_once_with('editMessageText',chat_id='42',message_id=5,text='second')
        self.p.tg.call.side_effect = TimeoutError
        self.p._progress(self.job, 'third')
        self.p.tg.send.assert_called_once()


class TopicSelectionValidation(unittest.TestCase):
    def test_returns_five_after_semantic_filter_with_lightweight_calls(self):
        with patch.object(send_topics, '_gather_news', return_value=[]), \
             patch.object(send_topics, '_gather_trends', return_value='fixture'), \
             patch.object(send_topics.llm, 'ask_json') as ask:
            first = [dict(title=t, angle='How it works', visual_idea='A diagram') for t in
                     ('Optical mouse', 'Steam turbine', 'Fiber laser', 'Solar inverter', 'Vacuum gauge')]
            second = [dict(title=t, angle='How it works', visual_idea='A diagram') for t in
                      ('Touch sensor', 'Servo motor', 'Air compressor', 'SSD storage', 'Cooling fan')]
            ask.side_effect = [first, {'duplicates': [4]}, second, {'duplicates': []}]
            topics = send_topics.collect_topics('short', {'channel_name': 'test', 'niche': 'tech'}, [])
            self.assertEqual([t['title'] for t in topics], [t['title'] for t in first[:4]] + ['Touch sensor'])
            self.assertTrue(all(call.kwargs['lightweight'] for call in ask.call_args_list))
