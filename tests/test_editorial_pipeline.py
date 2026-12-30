import json
import unittest
from unittest.mock import patch

from test_core import pipeline, send_topics
import editorial


ARTICLE = ('The 16 inch kitchen display runs Fire OS. '
           'Its remote controls the speaker and the screen. It is not a computer.')
TOPIC = dict(kind='news', title='Display', angle='Why the platform matters',
             source_url='https://example.test/device', source_date='2026-12-29', source_summary=ARTICLE)
CFG = dict(channel_name='Test', niche='tech', video_sources={'brand_anime_only': True},
           short=dict(words_min=155, words_max=195, min_seconds=62, max_seconds=90))
OPTIONS = ['16 inches in the kitchen.', '16 inches for recipes?', '16 inches, no computer.']


def draft(system):
    texts = [OPTIONS[0] + ' word' * 24, 'A remote' + ' word' * 24,
             'A speaker' + ' word' * 24, 'But how?', f'It runs {system}.' + ' word' * 60,
             'What do you use? Tell us in the comments.', 'Like, subscribe and share with friends.']
    roles = ['opening_hook', 'body', 'body', 'mid_hook', 'body', 'audience_question', 'final_cta']
    return dict(title='Display', description='A device', tags=list('abcdefgh'), keywords=list('abcde'),
                opening_options=OPTIONS, fact_notes=['Chromium OS confirmed.', 'display runs Fire OS.'],
                scenes=[dict(role=r, narration=t, visual_query='display') for r, t in zip(roles, texts)])


class EditorialPipeline(unittest.TestCase):
    def generate(self, systems):
        replies = iter(systems)
        prompts = []

        def generate_json(prompt, cfg, *, check):
            prompts.append((prompt, cfg['_draft_feedback']))
            data = draft(next(replies))
            self.assertIs(check(data), True)
            cfg['_draft_capture'](json.dumps(data))
            return data

        with patch.object(pipeline.news, 'article_text', return_value=ARTICLE) as read, \
             patch.object(pipeline.llm, 'ask_json', side_effect=generate_json):
            result = pipeline.create_draft({'topic': TOPIC}, CFG)
        read.assert_called_once()
        return result, prompts

    def test_correct_false_claim_and_remove_invented_source_note(self):
        job, prompts = self.generate(['Chromium OS', 'Fire OS'])
        self.assertIn('opening_options', prompts[0][0])
        self.assertIn('Chromium OS', prompts[1][1])
        self.assertEqual(len(prompts), 2)
        self.assertEqual(job['fact_notes'], ['display runs Fire OS.'])
        self.assertEqual(job['draft']['opening_options'], OPTIONS)
        notes = job['draft']['review_notes']
        self.assertIn(OPTIONS[0], notes)
        self.assertTrue(any('RSS' in line for line in notes))
        self.assertTrue(any('отключён' in line for line in notes))

    def test_failed_checks_preserve_last_script_for_manual_revision(self):
        job, prompts = self.generate(['Chromium OS'] * 3)
        self.assertEqual(len(prompts), 3)
        self.assertNotIn('draft', job)
        self.assertIn('Chromium OS', job['manual_script_error'])
        self.assertEqual(json.loads(job['manual_script'])['opening_options'], OPTIONS)

    def test_invalid_source_stops_before_generation(self):
        with patch.object(pipeline.llm, 'ask_json') as ask, patch.object(pipeline.news, 'article_text') as read:
            with self.assertRaises(RuntimeError):
                pipeline.create_draft({'topic': dict(TOPIC, source_date='no date')}, CFG)
        ask.assert_not_called()
        read.assert_not_called()

    def test_legacy_or_unusable_alternatives_do_not_block_valid_hook(self):
        for options in [None, OPTIONS[:2] + ['50 inches?'], [OPTIONS[0]] * 3, OPTIONS[::-1]]:
            data = dict(draft('Fire OS'), opening_options=options)
            pipeline._review_generated(data, TOPIC, ('SOURCE\n' + json.dumps({'article_text': ARTICLE}), ''), {})
            self.assertNotIn('opening_options', data)
            self.assertIn('Проверьте первый хук', data['review_notes'][-1])

    def test_model_review_reports_failure_or_rejects_contradiction_without_capturing_it(self):
        cfg = {'editorial_free_route_confirmed': True, '_draft_capture': self.fail}
        context = ('SOURCE\n' + json.dumps({'article_text': ARTICLE}), '')
        data = {'scenes': [{'narration': '16 inches of paper.'}]}
        report = {'findings': [dict(line=1, status='unsupported', quote='kitchen display')]}
        with patch.object(editorial.llm, 'active_providers', return_value=[{}]), \
             patch.object(editorial.llm, 'ask_json', side_effect=[RuntimeError(), report]) as ask:
            self.assertIn('не завершена', editorial.review(data, TOPIC, context, cfg)[-1])
            with self.assertRaisesRegex(editorial.llm.DraftRejected, 'сценах 1'):
                editorial.review(data, TOPIC, context, cfg, generated=True)
            self.assertIsNone(ask.call_args.args[1]['_draft_capture'])
            self.assertFalse(ask.call_args.kwargs.get('lightweight'))

    def test_anime_topics_and_format_labels(self):
        with patch.object(send_topics, '_gather_news', return_value=[]), \
             patch.object(send_topics, '_gather_trends', return_value='none'), \
             patch.object(send_topics.llm, 'ask_json', return_value=[]) as ask:
            send_topics.collect_topics('short', CFG, [])
        prompt = ask.call_args.args[0]
        self.assertNotIn('stock footage', prompt)
        self.assertIn('anime', prompt)
        self.assertIn('object, action, result', prompt)
        for kind, label in [('long', 'Длинное видео'), ('short', 'Shorts')]:
            with patch.object(send_topics.tg, 'send') as send:
                send_topics.send_proposal({'id': 'id', 'kind': kind, 'topics': [TOPIC]})
            text, buttons = send.call_args.args
            self.assertEqual(text.splitlines()[0], label)
            self.assertIn(label, buttons[-2][0]['text'])
