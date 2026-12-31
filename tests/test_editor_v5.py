from unittest import TestCase
from unittest.mock import Mock, patch

from test_core import pipeline, long_form
import codex_smart as smart
import llm


class EditorEvidence(TestCase):
    def setUp(self):
        self.opening = '100 degrees Celsius is the limit for this test chip.'
        self.item = dict(url='https://example.org/chip', claim=self.opening,
                         excerpt='The test chip is rated for 100°C.')

    def test_quantity_and_units_in_both_source_and_claim(self):
        record = smart._opening_source(self.opening, [self.item], {})
        self.assertEqual(record['quantity'], '100')
        for change in (dict(excerpt='The test chip is rated for 1000°C.'),
                       dict(excerpt='The test chip is rated for 100°F.'),
                       dict(excerpt='Maximum load of 100 percent.'),
                       dict(excerpt='It was heated to −100°C.'),
                       dict(excerpt=''), dict(claim='Thermal throttling is possible.')):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'HOOK_EVIDENCE'):
                smart._opening_source(self.opening, [dict(self.item, **change)], {})

    def test_news_must_quote_the_actual_article(self):
        topic = dict(source_url=self.item['url'])
        text = self.item['excerpt']
        self.assertEqual(smart._opening_source(self.opening, [self.item], topic, text)['excerpt'], text)
        with self.assertRaises(ValueError):
            smart._opening_source(self.opening, [self.item], topic, 'A different claim about 100°C.')
        with self.assertRaises(ValueError):
            smart._opening_source(self.opening, [self.item], dict(source_url='https://example.org/b'), text)

    def test_percentages_and_counted_objects(self):
        for opening, quote in [('Twenty percent faster.', 'The speed increased by 20%.'),
                               ('One device failed.', 'A total of 1 device failed.')]:
            smart._opening_source(opening, [dict(self.item, claim=opening, excerpt=quote)], {})
        with self.assertRaises(ValueError):
            smart._opening_source('One device failed.', [dict(self.item, claim='1 device failed.',
                                                                excerpt='1 turbine failed.')], {})


class DraftRoute(TestCase):
    def setUp(self):
        self.cfg = dict(llm_providers=[])
        self.providers = [dict(name='cloudflare', base='https://example.org', key='fixture',
                               models=['@cf/openai/gpt-oss-120b', '@cf/openai/gpt-oss-20b']),
                          dict(name='openrouter', base='https://example.org', key='fixture',
                               models=list(llm.OPENROUTER_MODELS))]
        for name, value in (('_dead', set()), ('_blocked', {}), ('_unavailable_models', set()),
                            ('_spend', Mock()), ('_record_token_usage', Mock()),
                            ('active_providers', Mock(side_effect=lambda cfg: list(self.providers)))):
            p = patch.object(llm, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_draft_does_not_repeat_timeout_or_empty_completion(self):
        empty, ok = Mock(status_code=200), Mock(status_code=200)
        empty.json.return_value = {'choices': [{'message': {'content': ''}, 'finish_reason':'length'}]}
        ok.json.return_value = {'choices': [{'message': {'content':'{"ok":true}'}}]}

        def attempt(job, cfg):
            draft = llm.ask_json('prompt', cfg)
            if not cfg['_draft_feedback']:
                raise llm.DraftRejected('Fix the hook')
            return dict(job, draft=draft)

        with patch.object(llm._session, 'post', side_effect=[llm.requests.Timeout(), empty, ok, ok]) as post:
            self.assertTrue(pipeline.retry_draft(dict(kind='short'), self.cfg, attempt)['draft']['ok'])
        self.assertEqual([x.kwargs['json']['model'] for x in post.call_args_list],
                         self.providers[0]['models'] + [llm.OPENROUTER_MODELS[0]] * 2)
        self.assertTrue(all(call.kwargs['timeout'] <= 45 for call in post.call_args_list))

    def test_successful_route_first_for_next_chapter(self):
        def attempt(job, cfg):
            for _ in range(2):
                llm.ask_json('test', cfg)
            return job
        with patch.object(llm, '_try_model', side_effect=[llm._Skip('timeout'), {}, {}]) as tried:
            pipeline.retry_draft(dict(kind='long'), self.cfg, attempt)
        self.assertEqual(tried.call_args_list[-1].args[1], self.providers[0]['models'][1])

    def test_no_request_after_deadline_or_budget(self):
        def attempt(job, cfg):
            cfg['_draft_route'][field] = 0
            llm.ask_json('test', cfg)
        for field in ('deadline', 'remaining'):
            with self.subTest(field=field), patch.object(llm._session, 'post') as post:
                job = pipeline.retry_draft(dict(kind='short'), self.cfg, attempt)
                self.assertIn('manual_script', job)
                post.assert_not_called()

    def test_long_reuses_prefix_until_whole_draft_validation(self):
        cfg = dict(long=dict(chapters=6, words_per_chapter=200), channel_name='test', niche='tech')
        job = dict(kind='long', topic=dict(title='test', angle='angle'))
        outline = dict(title='test', description='test', chapters=[dict(title=str(i), goal='show') for i in range(6)])
        chapter = dict(paragraphs=[dict(narration='hello', role='body')])
        progress = []
        replies = [outline, chapter, chapter, llm.DraftRejected('chapter 3'), *[chapter]*4]
        with patch.object(llm, 'ask_json', side_effect=replies) as ask:
            with self.assertRaisesRegex(llm.DraftRejected, 'chapter 3'):
                long_form._create_long(job, cfg, ('',''), progress)
            self.assertEqual(len(progress), 3)
            with self.assertRaisesRegex(llm.DraftRejected, 'структуре'):
                long_form._create_long(job, cfg, ('',''), progress)
            self.assertFalse(progress)
            self.assertEqual(ask.call_count, 8)
